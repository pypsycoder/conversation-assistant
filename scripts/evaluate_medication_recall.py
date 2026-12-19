"""Replay mr01–mr06 offline. Keep the two frozen outputs and judgments separate."""
import argparse
import json
from collections import Counter
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.research_preflight import REVISION, verified_usage
from backend.three_sections import SCHEMA, SYSTEM_V2, provenance_errors
from scripts.evaluate_ub_ultra import add_clinical, add_groups, omission_probe
from scripts.evaluate_unresolved_ultra import A, B, checked

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/medication-recall-v1"
EVIDENCE = ROOT / "reports/evidence/medication-recall-2026-12-19"


def mixed_probe():
    """Isolate a duplicated first answer when a row also cites an unknown dose."""
    tests = []
    for drug in ("сертралин", "эсциталопрам"):
        lines = ["Как называется лекарство, которое вы сейчас принимаете?",
                 "Не помню.", "Какую дозу этого лекарства вы принимаете?",
                 "Дозу не помню.", "Вы вспомнили название лекарства?",
                 f"Я вспомнил, принимаю {drug}."]
        source = dict(id="synthetic-mixed", synthetic=True, revision=1, segments=[
            dict(id=f"s{i}", role="patient" if i % 2 else "doctor", text=text)
            for i, text in enumerate(lines)])
        for mixed in (False, True):
            def row(*indices):
                return dict(text=" ".join(lines[i] for i in indices),
                            evidence=[dict(segment_id=f"s{i}", quote=lines[i]) for i in indices])
            rows = ([row(1, 3)] if mixed else [row(1), row(3)]) + [row(5)]
            raw = dict(sections=dict(complaints=[], illness_history=rows, life_history=[]), gaps=[])
            draft = prepare_clinical_draft(raw, source)["draft_result"]
            history = draft["sections"]["illness_history"]
            tests.append(dict(mixed=mixed, drug=drug,
                              dose_unknown=sum("Дозу не помню" in r["text"] for r in history),
                              named=sum(drug in r["text"] for r in history),
                              first_answer=sum("Не помню" in r["text"] for r in history)))
    return tests


def persisted_case(check, directory, cid, source, raw, prepared, expected):
    """Export synthetic baseline records once, then verify upgrade and replay offline."""
    path = directory / f"{cid}.json"
    if check == "before":
        original = prepared["clinical_record"]
        if digest(original) != expected:
            raise ValueError(f"Different baseline record for {cid}")
        with path.open("x", encoding="utf-8") as file:
            json.dump(original, file, ensure_ascii=False)
        return {"baseline_written": True}
    original = read(path)
    if digest(original) != expected:
        raise ValueError(f"Invalid baseline record for {cid}")
    upgraded = prepare_clinical_draft(raw, source, record=original)
    record = upgraded["clinical_record"]
    repeat = prepare_clinical_draft(raw, source, record=record)
    if (any(record[k][:len(original[k])] != original[k] for k in ("facts", "events"))
            or repeat["clinical_record"] != record):
        raise ValueError(f"History or repeat changed for {cid}")
    view = upgraded["clinical_view"]
    return dict(added_facts=len(record["facts"]) - len(original["facts"]),
                unanswered=[e["segment_id"] for c in view["clarifications"]
                            if c["message"] == "unanswered_question" for e in c["evidence"]],
                unchanged_on_repeat=True)


def replay(check="after", records=None):
    """Check local code against its frozen variant; score both stored drafts."""
    audit = read(EVIDENCE / "audit.json")
    cases = read(INPUT / "manifest.json")["cases"]
    if ([x["id"] for x in cases] != list(audit["cases"]) or len(cases) != 6
            or audit["model"] != REVISION or check not in ("before", "after")):
        raise ValueError("Invalid series")
    migration = {}
    if records is not None and check == "before":
        records.mkdir(exist_ok=False)
    totals = {k: Counter() for k in ("raw", "before", "after")}
    usage = Counter()
    seconds = 0
    for case in cases:
        cid = case["id"]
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
        verified_usage(response["usage"])
        usage.update(response["usage"])
        seconds += receipt["seconds"]
        prepared = prepare_clinical_draft(raw, source)
        frozen = review[check]
        if (digest(prepared) != frozen["sha"] or prepared["extraction_result"] != raw
                or prepared["draft_result"] != frozen["draft"]
                or prepared["clinical_view"]["unresolved_information"] != frozen["groups"]
                or prepared["export_ready"] or not prepared["requires_clinician_review"]):
            raise ValueError(f"Result changed for {cid} on {check}")
        if records is not None:
            migration[cid] = persisted_case(check, records, cid, source, raw, prepared,
                                           hashes["baseline_record_sha256"])
        for key, counts in totals.items():
            value = raw if key == "raw" else review[key]["draft"]
            if provenance_errors(value, source):
                raise ValueError(f"Broken citations for {cid} on {key}")
            add_clinical(counts, value, review["judgments"][key], gold, hashes)
            groups = ({k: [g for g in raw["gaps"] if g["status"] == k] for k in (A, B)}
                      if key == "raw" else review[key]["groups"])
            add_groups(counts, groups, gold)
            if cid in {"mr01", "mr02", "mr06"} and key != "raw":
                counts["named_current_use"] += int(any(
                    f["concept"] == "medication_use" and f["state"] == "PRESENT"
                    and f["subject"] == "patient" and f["time"]["scope"] == "CURRENT"
                    and f["drug"] and "a3" in f["support"]
                    and f["drug"] in source["segments"][5]["text"] for f in review[key]["active"]))
                counts["repeated_initial_answer"] += int(sum(
                    any(e["segment_id"] == "a1" for e in row["evidence"])
                    and "не помню" in row["text"].casefold()
                    for row in value["sections"]["illness_history"]) > 1)
    if usage["total_tokens"] != audit["tokens"]:
        raise ValueError("Token count differs from the original series")
    return dict(checked_version=check, totals=totals, migration=migration, original_usage=usage,
                original_generation_seconds=round(seconds, 3), replay_calls=0,
                omission_probe=omission_probe(), mixed_probe=mixed_probe())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", choices=["before", "after"], default="after")
    parser.add_argument("--records", type=Path,
                        help="New directory for --check before, same directory for --check after")
    options = parser.parse_args()
    print(json.dumps(replay(options.check, options.records), ensure_ascii=False, indent=2))
