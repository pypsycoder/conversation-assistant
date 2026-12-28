"""Offline comparison of frequency omission limited to past sleep complaints."""
import json
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from backend.three_sections import provenance_errors
from scripts.evaluate_sleep_paraphrase import replay_reviewed_pairs
from scripts.evaluate_sleep_routing import compare_drafts

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/sleep-partial-v1"
EVIDENCE = ROOT / "reports/evidence/sleep-partial-2026-12-26"


def pair(raw, source):
    control = dict(route_sleep_duplicates=True, match_sleep_paraphrases=True)
    return compare_drafts(raw, source, control, dict(control, allow_partial_sleep_complaint=True))


def archive_inputs(extra=()):
    """Secondary checks only. Exclude the previously quarantined mdr03 and all final cases."""
    for group, archive in (("unresolved-ultra-v1", "unresolved-ultra-2026-12-17"),
                           ("unresolved-followup-v1", "ultra-ub-2026-12-18"),
                           ("medication-recall-v1", "medication-recall-2026-12-19"),
                           ("medication-reconcile-v1", "medication-reconcile-2026-12-20"),
                           ("voice-order-v1", "voice-order-2026-12-21"),
                           ("sleep-course-v1", "sleep-course-2026-12-23"),
                           ("sleep-coverage-v1", "sleep-coverage-2026-12-23"),
                           ("sleep-routing-v1", "sleep-routing-2026-12-24"),
                           ("sleep-paraphrase-v1", "sleep-paraphrase-2026-12-26"), *extra):
        folder = ROOT / "examples" / group
        for case in read(folder / "manifest.json")["cases"]:
            cid = case["id"]
            if case["split"] != "validation" or cid == "mdr03":
                continue
            selected = ("medication-continuation-2026-12-21"
                        if cid in {"mdr04", "mdr05", "mdr06"} else archive)
            src = read(folder / case["source"])
            raw = read(ROOT / "reports/evidence" / selected / (cid + ".response.json"))["parsed"]
            if src.get("synthetic") is not True or provenance_errors(raw, src):
                raise ValueError(f"Unverified control {cid}")
            yield cid, raw, src


def archived_changes():
    changes = []
    count = 0
    for cid, raw, src in archive_inputs():
        before, after = [prepare_clinical_draft(raw, src, route_sleep_duplicates=True,
                         match_sleep_paraphrases=True, allow_partial_sleep_complaint=enabled)
                         for enabled in (False, True)]
        count += 1
        if before != after:
            # Changed cases must also pass the full replay and history checks.
            pair(raw, src)
            changes.append(cid)
    return dict(cases=count, changed=changes)


def replay():
    return replay_reviewed_pairs(INPUT, EVIDENCE, pair)


if __name__ == "__main__":
    print(json.dumps(dict(replay(), archives=archived_changes()), ensure_ascii=False, indent=2))
