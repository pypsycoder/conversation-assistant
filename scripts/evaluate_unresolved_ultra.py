"""Replay the frozen Ultra interviews offline. Semantic judgments are supplied, not inferred."""
import hashlib
import json
from collections import Counter
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import SECTIONS, read, score
from backend.research_preflight import verified_usage
from backend.three_sections import SYSTEM_V2, provenance_errors


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/unresolved-ultra-v1"
EVIDENCE = ROOT / "reports/evidence/unresolved-ultra-2026-12-17"
A, B = "question_without_answer", "patient_does_not_know"


def checked(path, expected):
    if hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != expected:
        raise ValueError(f"Evidence changed: {path.name}")
    return read(path)


def targets(entries, group):
    # Each reviewed item in this set has one topic per relevant turn.
    # A patient question in A remains an extra item, never a doctor question.
    ids = []
    for item in entries:
        refs = [e["segment_id"] for e in item["evidence"]]
        matching = [i for i in refs if i.startswith("q" if group == A else "a")]
        target, = matching or refs
        ids.append(target)
    return Counter(ids)


def replay():
    audit = read(EVIDENCE / "audit.json")
    cases = read(INPUT / "manifest.json")["cases"]
    if [c["id"] for c in cases] != list(audit["cases"]) or len(cases) != 6:
        raise ValueError("Unexpected case list")
    result = {key: Counter() for key in ("raw", "prepared")}
    usage = Counter()
    seconds = 0
    details = {}
    for case in cases:
        cid = case["id"]
        hashes = audit["cases"][cid]
        source = checked(INPUT / case["source"], hashes["source_sha256"])
        gold = checked(INPUT / case["gold"], hashes["gold_sha256"])
        review = checked(EVIDENCE / f"{cid}.review.json", hashes["review_sha256"])
        receipt = checked(EVIDENCE / f"{cid}.response.json", hashes["receipt_lf_sha256"])
        response = receipt["response"]
        system, user = receipt["request"]["messages"]
        raw = receipt["parsed"]
        if (source["synthetic"] is not True or system["content"] != SYSTEM_V2
                or json.loads(user["content"]) != {"segments": source["segments"]}
                or response["model"] != audit["model"] or receipt["validation_errors"]
                or json.loads(response["choices"][0]["message"]["content"]) != raw
                or provenance_errors(raw, source)):
            raise ValueError(f"Invalid receipt: {cid}")
        verified_usage(response["usage"])
        usage.update(response["usage"])
        seconds += receipt["seconds"]
        prepared = prepare_clinical_draft(raw, source)
        groups = prepared["clinical_view"].pop("unresolved_information")
        draft = prepared["draft_result"]
        if (set(groups) != {A, B} or groups != review["unresolved_information"]
                or digest(prepared) != hashes["baseline_result_sha256"]
                or prepared["extraction_result"] != raw or draft != review["draft_result"]
                or prepared["export_ready"] or not prepared["requires_clinician_review"]):
            raise ValueError(f"Frozen comparison changed: {cid}")
        details[cid] = {}
        for mode, value in (("raw", raw), ("prepared", draft)):
            rows = review[mode]["rows"]
            if [r["text"] for r in rows] != [r["text"] for s in SECTIONS for r in value["sections"][s]]:
                raise ValueError(f"Unreviewed rows: {cid}")
            counts = result[mode]
            metrics = score(gold, value, review[mode])
            counts.update({k: v for k, v in metrics.items() if type(v) is int})
            counts["metadata_rows"] += sum(row["nonclinical_metadata"] for row in rows)
            exact = True
            for key, label in ((A, "A"), (B, "B")):
                items = [g for g in raw["gaps"] if g["status"] == key] if mode == "raw" else groups[key]
                actual = targets(items, key)
                expected = Counter(gold["unresolved"][key])
                counts[label + "_tp"] += sum((actual & expected).values())
                counts[label + "_fp"] += sum((actual - expected).values())
                counts[label + "_fn"] += sum((expected - actual).values())
                details[cid][mode + "_" + label] = list(actual.elements())
                exact &= actual == expected
            counts["exact_AB"] += int(exact)
            for section in SECTIONS:
                required = {f["id"] for f in gold["facts"] if section in f["required_sections"]}
                actual = {fid for row in rows if row["row_id"].startswith(section + ":")
                          for fid in row["complete_fact_ids"]}
                counts[section + "_covered"] += len(actual & required)
                counts[section + "_required"] += len(required)
    return dict(cases=details, totals=result, original_usage=usage,
                original_generation_seconds=round(seconds, 3), replay_calls=0)


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
