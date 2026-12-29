"""Frozen replies and a separate, post-hoc check of the previous improvement flag."""
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from scripts.evaluate_sleep_past_label import CANDIDATE, EVIDENCE, INPUT, pair, replay
from scripts.evaluate_sleep_routing import compare_drafts


class PastLabelEvidenceTests(TestCase):
    def test_archived_sim03(self):
        src = read(INPUT.parent / "sleep-improvement-v1/sim03.source.json")
        raw = read(EVIDENCE.parent / "sleep-improvement-2026-12-28/sim03.response.json")["parsed"]
        views = pair(raw, src)
        self.assertEqual(len(views["baseline"]["draft"]["sections"]["complaints"]), 1)
        self.assertFalse(views["candidate"]["draft"]["sections"]["complaints"])
        self.assertEqual(views["actions"][0]["before"], raw["sections"]["complaints"][0])

    def test_fresh_results_and_distinct_gap_views(self):
        report = replay()
        self.assertFalse(report["changed"])
        totals = report["totals"]
        self.assertEqual(totals["baseline"], totals["candidate"])
        for key, extra, partial in (("raw", 4, 2), ("candidate", 1, 0)):
            self.assertEqual([totals[key][k] for k in ("tp", "fp", "fn", "covered_placements",
                                                       "complaints_misplaced", "partial_rows")],
                             [18, 0, 0, 20, extra, partial])
        src = read(INPUT / "spl05.source.json")
        raw = read(EVIDENCE / "spl05.response.json")["parsed"]
        result = prepare_clinical_draft(raw, src, **CANDIDATE)
        status = "question_without_answer"
        self.assertFalse(result["clinical_view"]["unresolved_information"][status])
        self.assertEqual(sum(g["status"] == status for g in result["draft_result"]["gaps"]), 3)

    def test_separate_replay_with_previous_improvement_switch(self):
        changed = []
        for case in read(INPUT / "manifest.json")["cases"]:
            cid = case["id"]
            src = read(INPUT / case["source"])
            raw = read(EVIDENCE / f"{cid}.response.json")["parsed"]
            views = compare_drafts(raw, src, CANDIDATE, dict(CANDIDATE, route_sleep_improvement=True))
            if views["baseline"]["draft"] != views["candidate"]["draft"]:
                changed.append(cid)
                self.assertEqual(views["baseline"]["draft"]["sections"]["complaints"][0]["text"],
                                 "Сейчас засыпаю легче.")
                self.assertFalse(views["candidate"]["draft"]["sections"]["complaints"])
        self.assertEqual(changed, ["spl02"])
