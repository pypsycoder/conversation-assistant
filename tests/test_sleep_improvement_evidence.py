"""Separate reviewed Ultra results, archived changes and artificial rewordings."""
from copy import deepcopy
from unittest import TestCase

from backend.nightly_research import read
from scripts.evaluate_sleep_improvement import EVIDENCE, INPUT, pair, replay


class SleepImprovementEvidenceTests(TestCase):
    def test_six_replies_have_no_isolated_improvement_in_complaints(self):
        result = replay()
        self.assertEqual(result["replay_calls"], 0)
        self.assertEqual(result["changed"], [])
        totals = result["totals"]
        self.assertEqual(totals["baseline"], totals["candidate"])
        for key, extra, clean in (("raw", 4, 2), ("baseline", 1, 5), ("candidate", 1, 5)):
            scores = totals[key]
            self.assertEqual([scores[k] for k in ("tp", "fp", "fn", "covered_placements",
                                                   "correct_placements", "predicted_placements",
                                                   "complaints_misplaced", "clean_cases")],
                             [19, 0, 0, 21, 21, 21 + extra, extra, clean])
        mixed = read(EVIDENCE / "sim05.review.json")
        rows = mixed["judgments"]["candidate"]["rows"]
        self.assertEqual(rows[0]["complete_fact_ids"], ["f4"])
        self.assertEqual(rows[2]["complete_fact_ids"], ["f2", "f4"])

    def test_archived_ease_and_unsupported_comparison(self):
        for cid in ("strv04", "strv05"):
            src = read(INPUT.parent / "sleep-time-review-v1" / f"{cid}.source.json")
            raw = read(EVIDENCE.parent / "sleep-time-review-2026-12-27" / f"{cid}.response.json")["parsed"]
            views = pair(raw, src)
            expected = deepcopy(views["baseline"]["draft"])
            if cid == "strv04":
                removed = expected["sections"]["complaints"].pop()
                self.assertIn(removed, expected["sections"]["illness_history"])
                self.assertEqual(views["actions"][0]["before"], removed)
            else:
                self.assertIn("по сравнению с прошлым годом",
                              expected["sections"]["illness_history"][-1]["text"])
                self.assertEqual(len(expected["sections"]["complaints"]), 1)
                self.assertFalse(views["actions"])
            self.assertEqual(views["candidate"]["draft"], expected)

    def test_simulated_rewording_is_separate_from_frozen_reply(self):
        # Post-hoc diagnostic. Neither rescore the real response nor change the rule.
        src = read(INPUT / "sim03.source.json")
        raw = read(EVIDENCE / "sim03.response.json")["parsed"]
        original = raw["sections"]["complaints"][0]["text"]
        self.assertIn("в прошлом: ", original)
        for wording, remaining in (
                (original, 1),
                (original.replace("в прошлом: ", ""), 0),
                ("Трудности с засыпанием в прошлом: два раза в неделю.", 1),
                ("Трудности с засыпанием два раза в неделю прошлой осенью.", 1)):
            with self.subTest(wording=wording):
                modified = deepcopy(raw)
                modified["sections"]["complaints"][0]["text"] = wording
                views = pair(modified, src)
                for key in ("baseline", "candidate"):
                    self.assertEqual(len(views[key]["draft"]["sections"]["complaints"]), remaining)
        self.assertEqual(raw["sections"]["complaints"][0]["text"], original)
