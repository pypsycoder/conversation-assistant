"""Evaluate a past-only explanation separately from medical text and general warnings."""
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

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-time-review-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-time-review-2026-12-27"
CONTROL = dict(route_sleep_duplicates=True, match_sleep_paraphrases=True,
               allow_partial_sleep_complaint=True)


def projections(raw, source):
    if source.get("synthetic") is not True or provenance_errors(raw, source):
        raise ValueError("Invalid source or citations")
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, source, **CONTROL)
    after = prepare_clinical_draft(raw, source, review_sleep_time=True, **CONTROL)
    restored = deepcopy(after)
    for warning in restored["draft_semantic_warnings"]:
        detail = warning.pop("time_review", None)
        if detail is not None and (warning["code"] != "unverified_complaint_semantics"
                                   or detail["code"] != "past_only_sleep_evidence"):
            raise ValueError("Unexpected alert")
    if restored != before or raw != frozen:
        raise ValueError("Changed text, state, history, review or original warning")
    return before, after


def pair(raw, source):
    before, after = projections(raw, source)
    record = deepcopy(before["clinical_record"])
    for value in (raw, after["draft_result"]):
        again = prepare_clinical_draft(value, source, review_sleep_time=True, record=record, **CONTROL)
        if (again["clinical_record"] != before["clinical_record"]
                or again["clinical_view"] != before["clinical_view"]
                or again["draft_result"] != after["draft_result"]
                or again["draft_semantic_warnings"] != after["draft_semantic_warnings"]
                or again["draft_provenance_errors"] or again["export_ready"]
                or not again["requires_clinician_review"]):
            raise ValueError("Unstable replay")
    return dict(baseline=snapshot(before), candidate=snapshot(after), record_sha=digest(record),
                baseline_warnings=before["draft_semantic_warnings"],
                candidate_warnings=after["draft_semantic_warnings"])


def archived_changes():
    changes = []
    count = 0
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),)
    for cid, raw, src in archive_inputs(extra):
        before, after = projections(raw, src)
        count += 1
        if before != after:
            pair(raw, src)
            changes.append(cid)
    return dict(cases=count, annotated=changes)


def replay():
    result = replay_reviewed_pairs(INPUT, EVIDENCE, pair)
    counts = {key: Counter() for key in ("baseline", "candidate")}
    marked = []
    for case in read(INPUT / "manifest.json")["cases"]:
        cid = case["id"]
        review = read(EVIDENCE / f"{cid}.review.json")
        if review["judgments"]["baseline"] != review["judgments"]["candidate"]:
            raise ValueError("Same draft must use the same judgments")
        expected = {r["row_id"] for r in review["judgments"]["baseline"]["rows"]
                    if r["row_id"].startswith("complaints:") and r["temporal_errors"]}
        for version, totals in counts.items():
            warnings = review["outputs"][version + "_warnings"]
            general = {w["row_id"] for w in warnings if w["code"] == "unverified_complaint_semantics"}
            actual = {w["row_id"] for w in warnings if "time_review" in w}
            totals.update(tp=len(expected & actual), fp=len(actual - expected),
                          fn=len(expected - actual), general=len(general),
                          general_without_time_error=len(general - expected))
            if version == "candidate" and actual:
                marked.append(cid)
    return dict(result, time_review=counts, annotated=marked)


if __name__ == "__main__":
    print(json.dumps(dict(replay(), archives=archived_changes()), ensure_ascii=False, indent=2))
