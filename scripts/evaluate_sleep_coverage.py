"""Compare synthetic review prompts offline without editing saved clinical records."""
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.three_sections import provenance_errors
from scripts.evaluate_medication_reconcile import snapshot
from scripts.evaluate_sleep_course import replay_series

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-coverage-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-coverage-2026-12-23"


def pair(raw, source):
    if not source["synthetic"] or provenance_errors(raw, source):
        raise ValueError("Invalid input")
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, source, sleep_course=True)
    after = prepare_clinical_draft(raw, source, sleep_course=True, skip_covered_sleep=True)
    stored = deepcopy(before["clinical_record"])
    upgraded = prepare_clinical_draft(raw, source, record=stored, sleep_course=True, skip_covered_sleep=True)
    repeat = prepare_clinical_draft(raw, source, record=upgraded["clinical_record"],
                                    sleep_course=True, skip_covered_sleep=True)
    for result in (before, after, upgraded, repeat):
        if (result["extraction_result"] != frozen or result["clinical_record"] != stored
                or result["clinical_view"] != before["clinical_view"]
                or result["draft_provenance_errors"] or result["export_ready"]
                or not result["requires_clinician_review"]):
            raise ValueError("Changed evidence, clinical state, history or safety gate")
    if raw != frozen or any(result[k] != after[k] for result in (upgraded, repeat)
                            for k in ("draft_result", "normalization_actions", "draft_row_reviews")):
        raise ValueError("Unstable draft")
    return dict(baseline=snapshot(before), candidate=snapshot(after), record_sha=digest(stored),
                replayed_sha=digest(repeat), baseline_reviews=before["draft_row_reviews"],
                candidate_reviews=after["draft_row_reviews"])


def review_counts(corpus, evidence):
    counts = Counter()
    changes = {}
    for case in read(corpus / "manifest.json")["cases"]:
        if case["split"] != "validation":
            continue
        cid = case["id"]
        raw = read(evidence / (cid + ".response.json"))["parsed"]
        views = pair(raw, read(corpus / case["source"]))
        counts["cases"] += 1
        counts["changed_drafts"] += int(views["baseline"]["draft"] != views["candidate"]["draft"])
        for version in ("baseline", "candidate"):
            counts[version] += sum(r["code"] == "sleep_scope_requires_review"
                                   for r in views[version + "_reviews"])
        if views["baseline_reviews"] != views["candidate_reviews"]:
            changes[cid] = [views["baseline_reviews"], views["candidate_reviews"]]
    return dict(counts=counts, changes=changes)


def replay():
    metrics = replay_series(INPUT, EVIDENCE, pair)
    metrics["fresh_reviews"] = review_counts(INPUT, EVIDENCE)
    metrics["morning_reviews"] = review_counts(
        ROOT / "examples/sleep-course-v1", ROOT / "reports/evidence/sleep-course-2026-12-23")
    metrics["voice_reviews"] = review_counts(
        ROOT / "examples/voice-order-v1", ROOT / "reports/evidence/voice-order-2026-12-21")
    return metrics


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
