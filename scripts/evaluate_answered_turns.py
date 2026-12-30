"""Offline comparison of unanswered labels in model output, draft and record view."""
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.three_sections import provenance_errors
from scripts.evaluate_medication_reconcile import snapshot
from scripts.evaluate_sleep_paraphrase import replay_reviewed_pairs
from scripts.evaluate_sleep_partial import archive_inputs
from scripts.evaluate_ub_ultra import add_groups
from scripts.evaluate_unresolved_ultra import A, B

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/answered-turns-v1"
EVIDENCE = ROOT / "reports/evidence/answered-turns-2026-12-30"
CANDIDATE = dict(review_answered_turns=True, distinguish_sleep_duration=True)


def draft_groups(result):
    return {key: [g for g in result["gaps"] if g["status"] == key] for key in (A, B)}


def pair(raw, src):
    if src.get("synthetic") is not True or provenance_errors(raw, src):
        raise ValueError("Unverified input")
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, src)
    after = prepare_clinical_draft(raw, src, **CANDIDATE)
    # Isolate each switch, including the read model on an existing record.
    draft_only = prepare_clinical_draft(raw, src, review_answered_turns=True)
    view_only = prepare_clinical_draft(raw, src, distinguish_sleep_duration=True)
    record = deepcopy(before["clinical_record"])
    again = prepare_clinical_draft(raw, src, record=record, **CANDIDATE)
    twice = prepare_clinical_draft(after["draft_result"], src, record=record, **CANDIDATE)
    for result in (draft_only, before, view_only, after, again, twice):
        snapshot(result)
        if (result["clinical_record"] != record or result["draft_result"]["sections"]
                != before["draft_result"]["sections"] or result["draft_row_reviews"] != before["draft_row_reviews"]):
            raise ValueError("Changed record, section or row review")
    for result in (after, again, twice):
        if result["clinical_view"] != view_only["clinical_view"] or result["draft_result"] != draft_only["draft_result"]:
            raise ValueError("Interactions or unstable replay")
    if (before["draft_result"] != view_only["draft_result"] or before["clinical_view"] != draft_only["clinical_view"]
            or before["extraction_result"] != frozen or after["extraction_result"] != frozen or raw != frozen
            or after["draft_gap_reviews"] != again["draft_gap_reviews"]
            or after["normalization_actions"] != again["normalization_actions"]):
        raise ValueError("Review or source changed")
    old, new = snapshot(before), snapshot(after)
    if dict(after["clinical_view"], unresolved_information=old["groups"]) != before["clinical_view"]:
        raise ValueError("Changed history, clarification or clinical projection")
    if old["groups"][B] != new["groups"][B] or any(g not in new["groups"][A] for g in old["groups"][A]):
        raise ValueError("Prior unanswered questions or explicit uncertainty lost")
    expected = deepcopy(old["draft"]["gaps"])
    moved = [r for r in after["draft_gap_reviews"] if r["code"] == "answered_turn_requires_review"]
    for review in moved:
        gap = review["original_gap"]
        if gap["status"] != A or gap["evidence"] != review["evidence"][:1]:
            raise ValueError("Unexpected quarantine")
        expected.remove(gap)
    if expected != new["draft"]["gaps"]:
        raise ValueError("Unexplained gap change")
    return dict(baseline=old, candidate=new, record_sha=digest(record), actions=after["normalization_actions"],
                baseline_reviews=before["draft_gap_reviews"], candidate_reviews=after["draft_gap_reviews"])


def archived_changes():
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),
             ("sleep-time-review-v1", "sleep-time-review-2026-12-27"),
             ("sleep-improvement-v1", "sleep-improvement-2026-12-28"),
             ("sleep-past-label-v1", "sleep-past-label-2026-12-29"))
    changes = {}
    count = 0
    for cid, raw, src in archive_inputs(extra):
        before = prepare_clinical_draft(raw, src)
        after = prepare_clinical_draft(raw, src, **CANDIDATE)
        count += 1
        if before != after:
            outputs = pair(raw, src)
            changes[cid] = {k: len(draft_groups(outputs[k]["draft"])[A]) for k in ("baseline", "candidate")}
    return dict(cases=count, changed=changes)


def replay():
    result = replay_reviewed_pairs(INPUT, EVIDENCE, pair)
    drafts = {k: Counter() for k in ("baseline", "candidate")}
    view_changes = []
    for case in read(INPUT / "manifest.json")["cases"]:
        cid = case["id"]
        review = read(EVIDENCE / f"{cid}.review.json")
        gold = read(INPUT / case["gold"])
        outputs = review["outputs"]
        if outputs["baseline"]["groups"] != outputs["candidate"]["groups"]:
            view_changes.append(cid)
        if review["judgments"]["baseline"] != review["judgments"]["candidate"]:
            raise ValueError("Same narrative requires the same judgments")
        for key in drafts:
            add_groups(drafts[key], draft_groups(outputs[key]["draft"]), gold)
    return dict(result, draft_groups=drafts, view_changes=view_changes)


if __name__ == "__main__":
    print(json.dumps(dict(replay(), archives=archived_changes()), ensure_ascii=False, indent=2))
