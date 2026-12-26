"""Reproduce the opt-in sleep routing comparison on identical synthetic replies."""
import json
from copy import deepcopy
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.three_sections import provenance_errors
from scripts.evaluate_medication_reconcile import snapshot
from scripts.evaluate_sleep_course import replay_series

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-routing-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-routing-2026-12-24"


def pair(raw, source):
    return compare_drafts(raw, source, {}, dict(route_sleep_duplicates=True))


def compare_drafts(raw, source, control, candidate):
    if source.get("synthetic") is not True or provenance_errors(raw, source):
        raise ValueError("Invalid source or citations")
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, source, **control)
    record = deepcopy(before["clinical_record"])
    after = prepare_clinical_draft(raw, source, **candidate)
    again = prepare_clinical_draft(raw, source, record=record, **candidate)
    draft = after["draft_result"]
    twice = prepare_clinical_draft(draft, source, record=record, **candidate)
    if (frozen != raw or record != before["clinical_record"] or twice["draft_result"] != draft
            or again["normalization_actions"] != after["normalization_actions"]
            or before["draft_result"]["gaps"] != draft["gaps"]):
        raise ValueError("Unstable draft, evidence or record")
    for result in (after, again, twice):
        if (result["clinical_record"] != record or result["clinical_view"] != before["clinical_view"]
                or result["draft_result"] != draft or result["draft_provenance_errors"]
                or result["export_ready"] or not result["requires_clinician_review"]):
            raise ValueError("State, history or safety gate changed")
    for name in ("illness_history", "life_history"):
        if before["draft_result"]["sections"][name] != draft["sections"][name]:
            raise ValueError("History changed")
    for key in ("draft_gap_reviews", "draft_row_reviews", "extraction_result"):
        if before[key] != after[key]:
            raise ValueError("Review or original extraction changed")
    return dict(baseline=snapshot(before), candidate=snapshot(after), record_sha=digest(record),
                replayed_sha=digest(again), actions=after["normalization_actions"])


def replay():
    metrics = replay_series(INPUT, EVIDENCE, pair)
    removed = {}
    for case in read(INPUT / "manifest.json")["cases"]:
        cid = case["id"]
        review = read(EVIDENCE / f"{cid}.review.json")
        removed[cid] = [a["row_id"] for a in review["outputs"]["actions"]
                        if a["code"] == "retain_sleep_in_history_only"]
    return dict(metrics, removed=removed)


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
