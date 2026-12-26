"""Offline regression for reviewed synthetic paraphrases and the partial-row blind spot."""
from unittest import TestCase

from scripts.evaluate_sleep_paraphrase import INPUT, EVIDENCE, read, replay, row_checks


class ParaphraseEvidenceTests(TestCase):
    def test_partial_row_is_still_misplaced_when_history_is_complete(self):
        facts = read(INPUT / "sph02.gold.json")["facts"]
        review = read(EVIDENCE / "sph02.review.json")
        for version in ("raw", "baseline", "candidate"):
            rows = review["judgments"][version]["rows"]
            self.assertEqual(rows[0]["partial_fact_ids"], ["f1"])
            self.assertEqual(rows[0]["complete_fact_ids"], [])
            totals = row_checks(rows, facts)
            self.assertEqual(totals["illness_history_correct_rows"], 2)
            self.assertEqual(totals["partial_rows"], 1)
            self.assertEqual(totals["complaints_misplaced"], 1)
            self.assertEqual(totals["clean_cases"], 0)

    def test_identical_replies_and_separate_placement_metrics(self):
        result = replay()
        self.assertEqual(result["changed"], ["sph01", "sph04"])
        self.assertEqual(result["replay_calls"], 0)
        for version, wrong in (("raw", 4), ("baseline", 3), ("candidate", 1)):
            totals = result["totals"][version]
            self.assertEqual([totals[k] for k in ("tp", "fp", "fn")], [18, 0, 0])
            self.assertEqual(totals["covered_placements"], 20)
            self.assertEqual(totals["predicted_placements"], 20 + wrong - 1)
            self.assertEqual(totals["partial_rows"], 1)
            self.assertEqual(totals["complaints_misplaced"], wrong)
            self.assertEqual(totals["complaints_correct_rows"], 2)
            self.assertEqual(totals["problem_rows"], wrong)
            self.assertEqual(totals["clean_cases"], 6 - wrong)
            self.assertEqual(totals["exact_AB"], 6)
