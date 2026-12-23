"""Audit only. Never resolve or hide a clarification in the application."""
import argparse
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates, record_view, register_source
from backend.clinical_semantics import cite, digest, normalize_source, source_ref
from backend.nightly_research import read, save

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-course-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-course-2026-12-23"


def candidates(record, src):
    """Count only machine prompts matching an active, verified, whole denial."""
    from backend.clinical_recall_view import _automatic_batch
    from backend.clinical_semantic_extraction import semantic_check

    request_id, events = _automatic_batch(record, src)
    if not events:
        return set()
    view = record_view(record)
    found = set()
    for fact in view["active"]:
        if (fact["source"] != source_ref(src) or fact["subject"] != "patient"
                or fact["concept"] != "voices" or fact["state"] != "NEGATED"
                or fact["temporal"]["scope"] != "CURRENT" or fact["review_status"] != "PROPOSED"
                or semantic_check(fact, src) != "recognized"):
            continue
        support, = [e for e in fact["evidence"] if e["kind"] == "support"]
        turn = next(s for s in src["segments"] if s["id"] == support["segment_id"])
        if turn["text"] != support["quote"] or turn["role"] != "patient" or not turn["role_confirmed"]:
            continue
        evidence = [cite(src, turn["id"], turn["text"], kind="context", start=0)]
        reason = "ambiguous_or_unsupported_statement"
        operation = dict(operation="REQUEST_CLARIFICATION", reason=reason, evidence=evidence)
        if not any(e["outcome"] == "CLARIFICATION" and e["request"] == operation for e in events):
            continue
        for item in view["clarifications"]:
            if (item.get("id", "").rpartition(":clarification:")[0] == request_id
                    and item["code"] == "requested" and not item["fact_ids"] and not item.get("proposal")
                    and item.get("message") == reason and item.get("evidence") == evidence):
                found.add(item["id"])
    return found


def controls(record, src, ids):
    from tests.test_clinical_record_updates import CLINICIAN, request

    old, = [c for c in record["clarifications"] if c["id"] in ids]
    manual = request(record, "REQUEST_CLARIFICATION", reason=old["message"], evidence=old["evidence"])
    with_manual = apply_updates(record, manual, source=src, authority=CLINICIAN)
    manual_id = with_manual["clarifications"][-1]["id"]
    if (candidates(with_manual, src) != ids
            or manual_id not in {c.get("id") for c in record_view(with_manual)["clarifications"]}):
        raise ValueError("Manual request was not preserved")
    target, = [f for f in record_view(record)["active"] if f["concept"] == "voices"]
    removal = request(record, "REMOVE", target_id=target["id"], reason="Synthetic decision")
    removed = apply_updates(record, removal, authority=CLINICIAN)
    if candidates(removed, src):
        raise ValueError("Removed assertion still used")
    revised = deepcopy(src)
    revised["revision"] += 1
    reply = next(t for t in revised["segments"] if t["id"] == old["evidence"][0]["segment_id"])
    reply.update(role_confirmed=False, revision=2)
    changed = register_source(record, revised, expected_revision=record["revision"])
    if candidates(changed, revised) or candidates(changed, src):
        raise ValueError("Stale source still used")


def run(folder, build=False):
    if build:
        folder.mkdir(exist_ok=False)
    totals = Counter()
    cases = {}
    for case in read(INPUT / "manifest.json")["cases"]:
        cid = case["id"]
        src = read(INPUT / case["source"])
        if case["split"] != "validation" or src["synthetic"] is not True:
            raise ValueError("Not a synthetic validation case")
        raw = read(EVIDENCE / (cid + ".response.json"))["parsed"]
        path = folder / (cid + ".json")
        if build:
            save(path, prepare_clinical_draft(raw, src)["clinical_record"])
            continue
        original = read(path)
        old_hash = digest(original)
        current = prepare_clinical_draft(raw, src, record=original, sleep_course=True)
        record = current["clinical_record"]
        repeat = prepare_clinical_draft(raw, src, record=record, sleep_course=True)
        new = prepare_clinical_draft(raw, src, sleep_course=True)
        if (digest(original) != old_hash or repeat["clinical_record"] != record
                or repeat["draft_result"] != current["draft_result"]
                or new["draft_result"] != current["draft_result"]
                or any(record[k][:len(original[k])] != original[k]
                       for k in ("facts", "assessments", "events", "clarifications"))):
            raise ValueError(f"History or replay changed in {cid}")
        normalized = normalize_source(src)
        matches = candidates(record, normalized)
        if matches:
            controls(record, normalized, matches)
        totals["records"] += 1
        totals["candidate_requests"] += len(matches)
        totals["guard_checks"] += 3 * bool(matches)
        cases[cid] = dict(old_sha=old_hash, updated_sha=digest(record), matches=sorted(matches))
    return dict(cases=cases, counts=totals)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--records", type=Path, required=True)
    parser.add_argument("--build", action="store_true", help="Run on the pre-recognition checkout only")
    args = parser.parse_args()
    result = run(args.records, args.build)
    if not args.build and result != read(EVIDENCE / "legacy.json"):
        raise ValueError("Changed migration audit")
    print(json.dumps(result["counts"]))
