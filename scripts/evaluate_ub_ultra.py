"""Reproduce the reviewed ub01–ub06 results and a separate offline omission probe."""
import json
from collections import Counter

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import digest
from backend.nightly_research import SECTIONS, read, score
from backend.research_preflight import REVISION, verified_usage
from backend.three_sections import SCHEMA, SYSTEM_V2, provenance_errors
from scripts.evaluate_unresolved_followup import restore
from scripts.evaluate_unresolved_ultra import A, B, ROOT, checked, targets

INPUT = ROOT / "examples/unresolved-followup-v1"
EVIDENCE = ROOT / "reports/evidence/ultra-ub-2026-12-18"


def add_clinical(counts, value, review, gold, hashes):
    rows = review["rows"]
    texts = [(f"{s}:{i}", row["text"]) for s in SECTIONS
             for i, row in enumerate(value["sections"][s])]
    if (review["response_sha256"] != hashes["receipt_original_sha256"]
            or review["gold_sha256"] != hashes["gold_original_sha256"]
            or [(r["row_id"], r["text"]) for r in rows] != texts
            or any(not r["reason"] or r["reason"] == "TODO" for r in rows)):
        raise ValueError("Invalid row review")
    metrics = score(gold, value, review)
    counts.update({k: v for k, v in metrics.items() if type(v) is int})
    counts["metadata_rows"] += sum(r["nonclinical_metadata"] for r in rows)
    for section in SECTIONS:
        required = {f["id"] for f in gold["facts"] if section in f["required_sections"]}
        present = {fid for r in rows if r["row_id"].startswith(section + ":")
                   for fid in r["complete_fact_ids"]}
        counts[section + "_covered"] += len(required & present)
        counts[section + "_required"] += len(required)


def add_groups(counts, groups, gold):
    exact = True
    for key, label in ((A, "A"), (B, "B")):
        actual = targets(groups[key], key)
        expected = Counter(gold["unresolved"][key])
        counts[label + "_tp"] += sum((actual & expected).values())
        counts[label + "_fp"] += sum((actual - expected).values())
        counts[label + "_fn"] += sum((expected - actual).values())
        exact &= actual == expected
    counts["exact_AB"] += int(exact)


def replay():
    audit = read(EVIDENCE / "audit.json")
    cases = read(INPUT / "manifest.json")["cases"]
    if ([c["id"] for c in cases] != list(audit["cases"]) or len(cases) != 6
            or set(audit["versions"]) != {"initial", "before", "candidate"}):
        raise ValueError("Incomplete series")
    clinical = {"raw": Counter(), "prepared": Counter()}
    gaps = {k: Counter() for k in ("raw", *audit["versions"])}
    seconds, usage = 0, Counter()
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
                or response["model"] != audit["model"] or response["model"] != REVISION
                or choice["finish_reason"] != "stop" or receipt["validation_errors"]
                or json.loads(choice["message"]["content"]) != raw or provenance_errors(raw, source)):
            raise ValueError(f"Invalid Ultra receipt: {cid}")
        verified_usage(response["usage"])
        usage.update(response["usage"])
        seconds += receipt["seconds"]
        prepared = prepare_clinical_draft(raw, source)
        current = prepared["clinical_view"].pop("unresolved_information")
        draft = prepared["draft_result"]
        if (digest(prepared) != hashes["baseline_result_sha256"] or current != review["unresolved_information"]
                or prepared["extraction_result"] != raw or draft != review["draft_result"]
                or prepared["export_ready"] or not prepared["requires_clinician_review"]):
            raise ValueError(f"Changed result: {cid}")
        for key, value in (("raw", raw), ("prepared", draft)):
            add_clinical(clinical[key], value, review[key], gold, hashes)
        raw_groups = {k: [g for g in raw["gaps"] if g["status"] == k] for k in (A, B)}
        add_groups(gaps["raw"], raw_groups, gold)
        # Reconstruct the archived versions' citations from their original segment IDs.
        for version in audit["versions"]:
            groups = restore(source, review["version_evidence"][version])
            if version == "candidate" and groups != current:
                raise ValueError(f"Changed preview: {cid}")
            add_groups(gaps[version], groups, gold)
    return dict(clinical=clinical, groups=gaps, original_usage=usage,
                original_generation_seconds=round(seconds, 3), replay_calls=0)


def omission_probe():
    """Two names × two wordings × two synthetic extractions. No model or tuning."""
    results = []
    for drug in ("агомелатин", "сертралин"):
        for prefix in ("Сейчас принимаю ", "Вспомнил, сейчас принимаю "):
            text = prefix + drug + "."
            turns = [("doctor", "Как называется лекарство, которое вы сейчас принимаете?"),
                     ("patient", "Название лекарства не помню."),
                     ("doctor", "Удалось вспомнить название лекарства?"), ("patient", text)]
            source = dict(id="synthetic-recall", revision=1, synthetic=True, segments=[
                dict(id=f"s{i}", speaker_id=role, role=role, text=t) for i, (role, t) in enumerate(turns)])
            for included in (False, True):
                row = dict(text=text, evidence=[dict(segment_id="s3", quote=text)])
                raw = dict(sections=dict(complaints=[], illness_history=[row] if included else [],
                                         life_history=[]), gaps=[])
                result = prepare_clinical_draft(raw, source)
                history = result["draft_result"]["sections"]["illness_history"]
                view = result["clinical_view"]
                results.append(dict(text=text, included=included,
                                    name_in_history=any(drug in r["text"] for r in history),
                                    name_in_unknowns=bool(view["unresolved_information"][B]),
                                    medication_active=any(f["concept"] == "medication_use"
                                                          for f in view["active"])))
    return results


if __name__ == "__main__":
    print(json.dumps(dict(**replay(), probe=omission_probe()), ensure_ascii=False, indent=2))
