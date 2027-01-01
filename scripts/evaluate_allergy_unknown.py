"""Paired offline audit of draft uncertainty. No requests to the model."""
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
from scripts.evaluate_unresolved_ultra import B

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/allergy-unknown-v1"
EVIDENCE = ROOT / "reports/evidence/allergy-unknown-2027-01-01"
FLAG = dict(restore_allergy_unknown=True)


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
                or result["extraction_result"] != frozen or result["draft_row_reviews"] != before["draft_row_reviews"]
                or result["draft_gap_reviews"] != before["draft_gap_reviews"]):
            raise ValueError("Clinical state, history, reviews or original changed")
    if raw != frozen or any(replayed[k] != after[k] for k in ("draft_result", "normalization_actions")):
        raise ValueError("Unstable replay")
    expected = deepcopy(before["draft_result"])
    actions = after["normalization_actions"]
    additions = [a for a in actions if a["code"] == "restore_allergy_unknown"]
    if actions != before["normalization_actions"] + additions or len(additions) > 1:
        raise ValueError("Changed prior actions or duplicate additions")
    if additions:
        gap = additions[0]["after"]
        answer, question = gap["evidence"]
        q, a = source["segments"][-2:]
        if (q["role"] != "doctor" or a["role"] != "patient" or gap["status"] != B
                or any(ref != dict(segment_id=t["id"], quote=t["text"])
                       for ref, t in ((answer, a), (question, q)))):
            raise ValueError("Invalid added evidence")
        expected["gaps"].append(gap)
        twice = prepare_clinical_draft(expected, source, record=record, **FLAG)
        if twice["draft_result"] != expected or twice["clinical_record"] != record:
            raise ValueError("Not idempotent")
    if expected != after["draft_result"]:
        raise ValueError("Unexplained gap or section change")
    return dict(baseline=snapshot(before), candidate=snapshot(after), record_sha=digest(record),
                additions=additions, actions=actions)


def archived_changes():
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),
             ("sleep-time-review-v1", "sleep-time-review-2026-12-27"),
             ("sleep-improvement-v1", "sleep-improvement-2026-12-28"),
             ("sleep-past-label-v1", "sleep-past-label-2026-12-29"),
             ("answered-turns-v1", "answered-turns-2026-12-30"),
             ("patient-requests-v1", "patient-requests-2026-12-31"))
    count = 0
    changes = {}
    for cid, raw, src in archive_inputs(extra):
        count += 1
        if prepare_clinical_draft(raw, src) != prepare_clinical_draft(raw, src, **FLAG):
            outputs = pair(raw, src)
            added, = outputs["additions"]
            changes[cid] = added["after"]["evidence"][0]["segment_id"]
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
