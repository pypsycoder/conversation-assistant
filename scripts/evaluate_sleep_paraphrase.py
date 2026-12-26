"""Paired validation on identical synthetic replies, with the older rule enabled in both arms."""
import json
from collections import Counter
from pathlib import Path

from backend.nightly_research import SECTIONS, read
from scripts.evaluate_sleep_course import replay_series
from scripts.evaluate_sleep_routing import compare_drafts

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-paraphrase-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-paraphrase-2026-12-26"


def pair(raw, source):
    control = dict(route_sleep_duplicates=True)
    return compare_drafts(raw, source, control, dict(control, match_sleep_paraphrases=True))


def row_checks(rows, facts):
    """Count partial and misplaced rows even when another section covers the whole fact."""
    allowed = {f["id"]: f.get("allowed_sections", f["required_sections"]) for f in facts}
    required = {(f["id"], section) for f in facts for section in f["required_sections"]}
    counts = Counter()
    seen = set()
    for row in rows:
        if row.get("nonclinical_metadata"):
            continue
        section = row["row_id"].split(":")[0]
        ids = row["complete_fact_ids"]
        partial = row.get("partial_fact_ids", [])
        bad_section = any(section not in allowed[fid] for fid in ids + partial)
        duplicate = any((fid, section) in seen for fid in ids)
        seen.update((fid, section) for fid in ids)
        errors = any(row[key] for key in ("unsupported_atoms", "polarity_errors",
                                          "temporal_errors", "source_errors"))
        counts[section + "_rows"] += 1
        counts[section + "_misplaced"] += int(bad_section)
        counts["partial_rows"] += int(bool(partial))
        if ids and not (bad_section or partial or duplicate or errors):
            counts[section + "_correct_rows"] += 1
        else:
            counts["problem_rows"] += 1
    counts["clean_cases"] = int(required <= seen and counts["problem_rows"] == 0)
    return counts


def replay():
    return replay_reviewed_pairs(INPUT, EVIDENCE, pair)


def replay_reviewed_pairs(corpus, evidence, project):
    result = replay_series(corpus, evidence, project)
    changed = []
    for case in read(corpus / "manifest.json")["cases"]:
        cid = case["id"]
        review = read(evidence / f"{cid}.review.json")
        gold = read(corpus / case["gold"])
        expected = {(f["id"], s) for f in gold["facts"] for s in f["required_sections"]}
        outputs = review["outputs"]
        if outputs["baseline"]["draft"] != outputs["candidate"]["draft"]:
            changed.append(cid)
        for key, counts in result["totals"].items():
            rows = review["judgments"][key]["rows"]
            found = {(fid, row["row_id"].split(":")[0]) for row in rows
                     for fid in row["complete_fact_ids"]}
            for section in SECTIONS:
                counts[section + "_proposed"] += sum(s == section for _, s in found)
            counts["exact_full_placement"] += int(found == expected)
            counts.update(row_checks(rows, gold["facts"]))
    return dict(result, changed=changed)


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
