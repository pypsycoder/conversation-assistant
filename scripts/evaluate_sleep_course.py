"""Reproduce the two draft projections from frozen replies without calling Ultra."""
import json
from collections import Counter
from copy import deepcopy
from itertools import product
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.research_preflight import REVISION, verified_usage
from backend.three_sections import SCHEMA, SYSTEM_V2, provenance_errors
from scripts.evaluate_medication_reconcile import snapshot
from scripts.evaluate_ub_ultra import add_clinical, add_groups
from scripts.evaluate_unresolved_ultra import A, B, checked

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-course-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-course-2026-12-23"


def pair(raw, source):
    if provenance_errors(raw, source):
        raise ValueError("Invalid source, do not process")
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, source)
    after = prepare_clinical_draft(raw, source, sleep_course=True)
    record = deepcopy(before["clinical_record"])
    upgraded = prepare_clinical_draft(raw, source, record=record, sleep_course=True)
    repeat = prepare_clinical_draft(raw, source, record=upgraded["clinical_record"], sleep_course=True)
    for result in (before, after, upgraded, repeat):
        if (result["extraction_result"] != frozen or result["clinical_record"] != record
                or result["clinical_view"] != before["clinical_view"]
                or result["draft_provenance_errors"] or result["export_ready"]
                or not result["requires_clinician_review"]):
            raise ValueError("Changed evidence, clinical state, history or safety gate")
    if raw != frozen or any(result[k] != after[k] for result in (upgraded, repeat)
                            for k in ("draft_result", "normalization_actions", "draft_row_reviews")):
        raise ValueError("Unstable draft")
    return dict(baseline=snapshot(before), candidate=snapshot(after), record_sha=digest(record),
                replayed_sha=digest(repeat), actions=after["normalization_actions"],
                row_reviews=after["draft_row_reviews"])


def offline_controls():
    """Simulated mixed rows. These are not observations of model behaviour."""
    from tests.test_sleep_course import source, model, row

    totals = {key: Counter() for key in ("baseline", "candidate")}
    for turns, sentences, evidence, known in product(
            (False, True), (False, True), (False, True), ((), ("a0",), ("a1",), ("a0", "a1"))):
        src = source(reverse=turns)
        raw = model(src, sentences, known)
        if evidence:
            raw["sections"]["complaints"][0]["evidence"].reverse()
        views = pair(raw, src)
        for key, counts in totals.items():
            sections = views[key]["draft"]["sections"]

            def occurrences(section, sid):
                fact = row(src, sid)
                return sum(fact["text"] in r["text"] and fact["evidence"][0] in r["evidence"]
                           for r in sections[section])

            counts["cases"] += 1
            counts["denial_in_complaints"] += occurrences("complaints", "a0")
            counts["denial_in_history_once"] += int(occurrences("illness_history", "a0") == 1)
            counts["sleep_in_complaints_once"] += int(occurrences("complaints", "a1") == 1)
            counts["sleep_in_history_once"] += int(occurrences("illness_history", "a1") == 1)
            counts["duplicates"] += sum(max(0, occurrences(section, sid) - 1)
                                        for section in sections for sid in ("a0", "a1"))
    return totals


def archived_controls():
    """Only secondary analyses. Skip final, and quarantine rejected mdr03."""
    counts = Counter()
    changes = {}
    for group, archive in (("unresolved-ultra-v1", "unresolved-ultra-2026-12-17"),
                           ("unresolved-followup-v1", "ultra-ub-2026-12-18"),
                           ("medication-recall-v1", "medication-recall-2026-12-19"),
                           ("medication-reconcile-v1", "medication-reconcile-2026-12-20"),
                           ("voice-order-v1", "voice-order-2026-12-21")):
        folder = ROOT / "examples" / group
        for case in read(folder / "manifest.json")["cases"]:
            cid = case["id"]
            if case["split"] != "validation" or cid == "mdr03":
                continue
            selected = ("medication-continuation-2026-12-21"
                        if cid in {"mdr04", "mdr05", "mdr06"} else archive)
            path = ROOT / "reports" / "evidence" / selected
            source = read(folder / case["source"])
            if source["synthetic"] is not True:
                raise ValueError("Non-synthetic control")
            raw = read(path / (cid + ".response.json"))["parsed"]
            outputs = pair(raw, source)
            counts["cases"] += 1
            old, new = outputs["baseline"], outputs["candidate"]
            if old["draft"] != new["draft"]:
                counts["changed_drafts"] += 1
                changes[cid] = [a for a in outputs["actions"]
                                if a["code"] in {"preserve_nightly_course", "split_sleep_complaint"}]
            counts["scope_reviews"] += sum(
                r["code"] == "sleep_scope_requires_review" for r in outputs["row_reviews"])
    return dict(counts=counts, changes=changes)


def replay_series(corpus, evidence, project):
    """Check frozen receipts and judgments before measuring a pair of projections."""
    audit = read(evidence / "audit.json")
    cases = read(corpus / "manifest.json")["cases"]
    if ([c["id"] for c in cases] != list(audit["cases"]) or len(cases) != 6
            or audit["model"] != REVISION or not audit["tls"] or audit["calls"] != len(cases)
            or audit["status"] != "awaiting_independent_review"):
        raise ValueError("Unexpected validation set or incomplete series")
    totals = {k: Counter() for k in ("raw", "baseline", "candidate")}
    usage = Counter()
    seconds = 0
    for case in cases:
        cid = case["id"]
        hashes = audit["cases"][cid]
        source = checked(corpus / case["source"], hashes["source_sha256"])
        gold = checked(corpus / case["gold"], hashes["gold_sha256"])
        review = checked(evidence / f"{cid}.review.json", hashes["review_sha256"])
        receipt = checked(evidence / f"{cid}.response.json", hashes["receipt_lf_sha256"])
        response, raw = receipt["response"], receipt["parsed"]
        choice, = response["choices"]
        system, user = receipt["request"]["messages"]
        if (source["synthetic"] is not True or gold["synthetic"] is not True or gold["id"] != cid
                or case["split"] != "validation" or system["content"] != SYSTEM_V2
                or receipt["request"]["response_format"]["schema"] != SCHEMA
                or json.loads(user["content"]) != {"segments": source["segments"]}
                or response["model"] != REVISION or choice["finish_reason"] != "stop"
                or json.loads(choice["message"]["content"]) != raw or receipt["validation_errors"]
                or provenance_errors(raw, source)):
            raise ValueError(f"Invalid Ultra receipt for {cid}")
        verified_usage(response["usage"])
        usage.update(response["usage"])
        seconds += receipt["seconds"]
        outputs = project(raw, source)
        if outputs != review["outputs"]:
            raise ValueError(f"Changed projection for {cid}")
        for key, counts in totals.items():
            if key == "raw":
                result = raw
                groups = {k: [g for g in raw["gaps"] if g["status"] == k] for k in (A, B)}
            else:
                result = outputs[key]["draft"]
                groups = outputs[key]["groups"]
            add_clinical(counts, result, review["judgments"][key], gold, hashes)
            add_groups(counts, groups, gold)
    if usage["total_tokens"] != audit["tokens"]:
        raise ValueError("Inconsistent original usage")
    return dict(totals=totals, original_usage=usage,
                original_generation_seconds=round(seconds, 3), replay_calls=0)


def replay():
    audit = read(EVIDENCE / "audit.json")
    metrics = replay_series(INPUT, EVIDENCE, pair)
    probes = offline_controls()
    if probes != audit["offline"]:
        raise ValueError("Changed mixed-row experiment")
    return dict(metrics, offline=probes, archives=archived_controls())


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
