"""Offline comparison of frozen direct Ultra results. Quarantine rejected receipts."""
import argparse
import json
from collections import Counter
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.research_preflight import REVISION, verified_usage
from backend.three_sections import SCHEMA, SYSTEM_V2, provenance_errors
from scripts.evaluate_ub_ultra import add_clinical, add_groups
from scripts.evaluate_unresolved_ultra import A, B, checked

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/medication-reconcile-v1"
EVIDENCE = ROOT / "reports/evidence/medication-reconcile-2026-12-20"
VARIANTS = ("baseline", "previous_code", "candidate")


def snapshot(result):
    """Bind the complete result and retain the fields used for manual review."""
    view = result["clinical_view"]
    if result["export_ready"] or not result["requires_clinician_review"] or result["draft_provenance_errors"]:
        raise ValueError("Invalid draft")
    active = [dict(concept=f["concept"], state=f["state"], time=f["temporal"],
                   drug=f["qualifier"], subject=f["subject"],
                   support=[e["segment_id"] for e in f["evidence"]])
              for f in view["active"]]
    questions = [[c["message"], [e["segment_id"] for e in c.get("evidence", [])]]
                 for c in view["clarifications"]]
    return dict(sha=digest(result), draft=result["draft_result"],
                groups=view["unresolved_information"], active=active, questions=questions)


def migration(raw, source, original, fresh):
    original_hash = digest(original)
    updated = prepare_clinical_draft(raw, source, record=original)
    record = updated["clinical_record"]
    repeat = prepare_clinical_draft(raw, source, record=record)
    if (digest(original) != original_hash or repeat["clinical_record"] != record
            or repeat["clinical_view"] != updated["clinical_view"]
            or repeat["draft_result"] != updated["draft_result"]
            or any(record[k][:len(original[k])] != original[k]
                   for k in ("facts", "assessments", "events", "clarifications"))):
        raise ValueError("History or replay changed")
    view = snapshot(updated)
    return dict(sha=view["sha"], questions=view["questions"],
                active=view["active"], groups=view["groups"],
                draft_matches_new=view["draft"] == fresh["draft"],
                obsolete=len(updated["clinical_view"]["clarification_cards"].get("superseded_requests", [])),
                preserved_history=True, stable_replay=True)


def evaluate_variant(variant, raw, source, path=None):
    computed = prepare_clinical_draft(raw, source)
    current = snapshot(computed)
    if computed["extraction_result"] != raw:
        raise ValueError("Changed original response")
    if variant == "baseline":
        current["record_sha"] = digest(computed["clinical_record"])
        if path:
            with path.open("x", encoding="utf-8") as file:
                json.dump(computed["clinical_record"], file, ensure_ascii=False)
    elif path:
        current["migration"] = migration(raw, source, read(path), current)
    return current


def offline_controls():
    """Two turns with the same words still refer to distinct medication attributes."""
    # Keep these fixed fixtures independent of which code checkout is loaded.
    def dialogue(dose="Дозировку не помню."):
        text = ["Как называется лекарство, которое вы сейчас принимаете?", "Не помню.",
                "Какую дозу этого лекарства вы принимаете?", dose,
                "Вы вспомнили название лекарства?", "Я вспомнила, принимаю сертралин.",
                "Когда болит голова?", "По утрам болит голова."]
        return dict(id="synthetic", synthetic=True, segments=[
            dict(id=f"s{i}", role="patient" if i % 2 else "doctor", text=t)
            for i, t in enumerate(text)])

    def model(source, *groups):
        def row(group):
            turns = [source["segments"][i] for i in group]
            return dict(text=" ".join(t["text"] for t in turns),
                        evidence=[dict(segment_id=t["id"], quote=t["text"]) for t in turns])
        return dict(sections=dict(complaints=[], illness_history=[row(g) for g in groups],
                                  life_history=[]), gaps=[])

    counts = Counter()
    for dose in ("Дозировку не помню.", "Не помню.", "12,5 мг утром.", "50 мг вечером."):
        src = dialogue(dose)
        for groups in (((1, 3), (5,)), ((1,), (3,), (5,)), ((1, 3, 5),), ()):
            result = prepare_clinical_draft(model(src, *groups), src)
            rows = result["draft_result"]["sections"]["illness_history"]

            def occurrences(sid, text):
                return sum(text in row["text"] and any(e["segment_id"] == sid
                           for e in row["evidence"]) for row in rows)

            first = occurrences("s1", "Не помню")
            counts["cases"] += 1
            counts["first_repeated"] += int(first > 1)
            counts["first_missing"] += int(first == 0)
            counts["dose_once"] += int(occurrences("s3", dose.rstrip(".")) == 1)
            counts["drug_once"] += int(occurrences("s5", "сертралин") == 1)
            counts["name_still_unknown"] += int(any(
                item["evidence"][-1]["segment_id"] == "s1"
                for item in result["clinical_view"]["unresolved_information"][B]))
    for indices in ((1, 3, 7), (3, 7), (1, 7)):
        src = dialogue()
        rows = prepare_clinical_draft(model(src, indices, (5,)), src)["draft_result"]["sections"]["illness_history"]
        counts["with_symptom"] += 1
        counts["symptom_time_once"] += int(sum("По утрам болит голова." in r["text"] for r in rows) == 1)
    return counts


def questions_on_followup(output):
    return sum(message == "unanswered_question" and ids == ["q3"]
               for message, ids in output["questions"])


def measure(totals, review, raw, source, gold, hashes):
    for key, counts in totals.items():
        output = review["outputs"].get(key)
        if key == "raw":
            value = raw
            groups = {k: [g for g in raw["gaps"] if g["status"] == k] for k in (A, B)}
        else:
            value = output["draft"]
            groups = output["groups"]
            if provenance_errors(value, source):
                raise ValueError(f"Unverified draft for {key}")
            counts["open_name"] += questions_on_followup(output)
            counts["named_current"] += int(any(
                f["concept"] == "medication_use" and f["state"] == "PRESENT"
                and f["subject"] == "patient" and f["time"]["scope"] == "CURRENT"
                and f["drug"] and "a3" in f["support"]
                and f["drug"] in source["segments"][5]["text"] for f in output["active"]))
            if "migration" in output:
                counts["old_open_name"] += questions_on_followup(output["migration"])
                counts["old_matches_new"] += int(output["migration"]["draft_matches_new"])
        add_clinical(counts, value, review["judgments"][key], gold, hashes)
        add_groups(counts, groups, gold)
        # One name-unknown answer and a separate dose-unknown are distinct
        # even if both are worded identically.
        counts["repeated_first_citation"] += int(sum(
            any(e["segment_id"] == "a1" for e in row["evidence"])
            for row in value["sections"]["illness_history"]) > 1)


def replay(variant="candidate", records=None):
    """Recompute one code version and compare the stored per-row judgments of all three."""
    audit = read(EVIDENCE / "audit.json")
    cases = read(INPUT / "manifest.json")["cases"]
    if (variant not in VARIANTS or list(audit["versions"]) != list(VARIANTS)
            or [c["id"] for c in cases] != list(audit["cases"]) + audit["unsent"]
            or audit["model"] != REVISION or audit["status"] != "stopped"
            or audit["calls"] != 3 or len(audit["cases"]) != 3 or len(cases) != 6):
        raise ValueError("Unexpected series or stop point")
    if records and variant == "baseline":
        records.mkdir(exist_ok=False)
    totals = {s: {k: Counter() for k in ("raw", *VARIANTS)}
              for s in ("eligible", "rejected_diagnostic_only")}
    usage = Counter()
    seconds = 0
    for case in cases:
        cid = case["id"]
        if cid in audit["unsent"]:
            continue
        hashes = audit["cases"][cid]
        source = checked(INPUT / case["source"], hashes["source_sha256"])
        gold = checked(INPUT / case["gold"], hashes["gold_sha256"])
        review = checked(EVIDENCE / f"{cid}.review.json", hashes["review_sha256"])
        receipt = checked(EVIDENCE / f"{cid}.response.json", hashes["receipt_lf_sha256"])
        response, raw = receipt["response"], receipt["parsed"]
        choice, = response["choices"]
        system, user = receipt["request"]["messages"]
        if (source["synthetic"] is not True or case["split"] != "validation"
                or system["content"] != SYSTEM_V2 or receipt["request"]["response_format"]["schema"] != SCHEMA
                or json.loads(user["content"]) != {"segments": source["segments"]}
                or response["model"] != REVISION or choice["finish_reason"] != "stop"
                or json.loads(choice["message"]["content"]) != raw or receipt["validation_errors"]):
            raise ValueError(f"Invalid Ultra receipt: {cid}")
        errors = provenance_errors(raw, source)
        if (errors != hashes["provenance_errors"] or bool(errors) == hashes["eligible"]
                or bool(errors) != (cid == "mdr03")):
            raise ValueError(f"Changed provenance result for {cid}")
        verified_usage(response["usage"])
        usage.update(response["usage"])
        seconds += receipt["seconds"]
        path = records / (cid + ".json") if records else None
        if path and variant != "baseline":
            if digest(read(path)) != review["outputs"]["baseline"]["record_sha"]:
                raise ValueError(f"Unexpected baseline record for {cid}")
        # Replay the exact raw object only. The rejected receipt never enters
        # the primary denominator even if local processing removes a bad row.
        actual = evaluate_variant(variant, raw, source, path)
        expected = dict(review["outputs"][variant])
        if path is None:
            expected.pop("migration", None)
        if actual != expected:
            raise ValueError(f"Changed {variant} output for {cid}")
        group = "rejected_diagnostic_only" if errors else "eligible"
        measure(totals[group], review, raw, source, gold, hashes)
    if usage["total_tokens"] != audit["tokens"]:
        raise ValueError("Inconsistent original usage")
    controls = offline_controls()
    if dict(controls) != audit["offline_controls"][variant]:
        raise ValueError(f"Different offline controls for {variant}")
    return dict(checked_version=variant, checked_migration=bool(records and variant != "baseline"),
                offline_controls=controls,
                totals=totals, original_usage=usage, original_generation_seconds=round(seconds, 3),
                unsent=audit["unsent"], replay_calls=0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="candidate")
    parser.add_argument("--records", type=Path,
                        help="New directory for baseline, same directory for both upgrades")
    args = parser.parse_args()
    print(json.dumps(replay(args.variant, args.records), ensure_ascii=False, indent=2))
