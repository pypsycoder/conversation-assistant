"""Paired validation on identical synthetic replies, with the older rule enabled in both arms."""
import json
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


def replay():
    result = replay_series(INPUT, EVIDENCE, pair)
    changed = []
    for case in read(INPUT / "manifest.json")["cases"]:
        cid = case["id"]
        review = read(EVIDENCE / f"{cid}.review.json")
        gold = read(INPUT / case["gold"])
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
            counts["exact_placement"] += int(found == expected)
    return dict(result, changed=changed)


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2))
