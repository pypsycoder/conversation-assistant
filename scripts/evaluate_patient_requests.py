"""Paired offline review of requests in group A on synthetic Ultra outputs."""
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.three_sections import provenance_errors
from scripts.evaluate_answered_turns import draft_groups
from scripts.evaluate_medication_reconcile import snapshot
from scripts.evaluate_sleep_paraphrase import replay_reviewed_pairs
from scripts.evaluate_sleep_partial import archive_inputs
from scripts.evaluate_ub_ultra import add_groups
from scripts.evaluate_unresolved_ultra import A

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/patient-requests-v1"
EVIDENCE = ROOT / "reports/evidence/patient-requests-2026-12-31"
FLAG = dict(review_patient_requests=True)


def pair(raw, source):
    if source.get("synthetic") is not True or provenance_errors(raw, source):
        raise ValueError("Unverified input")
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, source)
    record = deepcopy(before["clinical_record"])
    after = prepare_clinical_draft(raw, source, **FLAG)
    replayed = prepare_clinical_draft(raw, source, record=record, **FLAG)
    for result in (before, after, replayed):
        snapshot(result)
        if (result["clinical_record"] != record or result["clinical_view"] != before["clinical_view"]
                or result["extraction_result"] != frozen or result["draft_row_reviews"] != before["draft_row_reviews"]):
            raise ValueError("Clinical state, history, reviews or original changed")
    if raw != frozen or any(replayed[k] != after[k] for k in (
            "draft_result", "draft_gap_reviews", "normalization_actions")):
        raise ValueError("Unstable replay")
    expected = deepcopy(before["draft_result"])
    index = {t["id"]: t for t in source["segments"]}
    moved = []
    preserved = []
    for review in after["draft_gap_reviews"]:
        if review["code"] != "patient_request_requires_review":
            preserved.append(review)
            continue
        gap = review["original_gap"]
        doctor, patient = review["evidence"]
        if (gap["status"] != A or gap["evidence"] != [patient]
                or index[doctor["segment_id"]]["role"] != "doctor"
                or index[patient["segment_id"]]["role"] != "patient"
                or any(index[e["segment_id"]]["text"] != e["quote"] for e in (doctor, patient))
                or frozen["gaps"][int(review["row_id"].split(":")[1])] != gap):
            raise ValueError("Unexpected change of speaker or quote")
        expected["gaps"].remove(gap)
        moved.append(review)
    if expected != after["draft_result"] or preserved != before["draft_gap_reviews"]:
        raise ValueError("Lost a section, question, uncertainty or review")
    return dict(baseline=snapshot(before), candidate=snapshot(after), record_sha=digest(record),
                moved=moved, actions=after["normalization_actions"])


def archived_changes():
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),
             ("sleep-time-review-v1", "sleep-time-review-2026-12-27"),
             ("sleep-improvement-v1", "sleep-improvement-2026-12-28"),
             ("sleep-past-label-v1", "sleep-past-label-2026-12-29"),
             ("answered-turns-v1", "answered-turns-2026-12-30"))
    count = 0
    changes = {}
    for cid, raw, src in archive_inputs(extra):
        count += 1
        if prepare_clinical_draft(raw, src) != prepare_clinical_draft(raw, src, **FLAG):
            outputs = pair(raw, src)
            changes[cid] = [r["original_gap"]["topic"] for r in outputs["moved"]]
    return dict(cases=count, changed=changes)


def replay():
    result = replay_reviewed_pairs(INPUT, EVIDENCE, pair)
    drafts = {k: Counter() for k in ("baseline", "candidate")}
    for case in read(INPUT / "manifest.json")["cases"]:
        review = read(EVIDENCE / (case["id"] + ".review.json"))
        gold = read(INPUT / case["gold"])
        if review["judgments"]["baseline"] != review["judgments"]["candidate"]:
            raise ValueError("Unchanged sections require identical judgments")
        for key in drafts:
            add_groups(drafts[key], draft_groups(review["outputs"][key]["draft"]), gold)
    return dict(result, draft_groups=drafts)


if __name__ == "__main__":
    print(json.dumps(dict(replay(), archives=archived_changes()), ensure_ascii=False, indent=2))
