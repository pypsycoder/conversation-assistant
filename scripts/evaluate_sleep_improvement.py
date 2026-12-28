"""Paired replay of current sleep improvement routing. No provider calls."""
import json
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from scripts.evaluate_sleep_paraphrase import replay_reviewed_pairs
from scripts.evaluate_sleep_partial import archive_inputs
from scripts.evaluate_sleep_routing import compare_drafts

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-improvement-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-improvement-2026-12-28"
CONTROL = dict(route_sleep_duplicates=True, match_sleep_paraphrases=True,
               allow_partial_sleep_complaint=True)
CANDIDATE = dict(CONTROL, route_sleep_improvement=True)


def pair(raw, source):
    return compare_drafts(raw, source, CONTROL, CANDIDATE)


def archived_changes():
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),
             ("sleep-time-review-v1", "sleep-time-review-2026-12-27"))
    changed = []
    count = 0
    for cid, raw, src in archive_inputs(extra):
        before = prepare_clinical_draft(raw, src, **CONTROL)
        after = prepare_clinical_draft(raw, src, **CANDIDATE)
        count += 1
        if before != after:
            pair(raw, src)
            changed.append(cid)
    return dict(cases=count, changed=changed)


def replay():
    return replay_reviewed_pairs(INPUT, EVIDENCE, pair)


if __name__ == "__main__":
    print(json.dumps(dict(replay(), archives=archived_changes()), ensure_ascii=False, indent=2))
