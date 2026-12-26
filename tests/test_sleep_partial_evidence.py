"""Frozen synthetic validation. A full history does not prove a present complaint."""
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from scripts.evaluate_sleep_partial import EVIDENCE, INPUT, read, replay


class SleepPartialEvidenceTests(TestCase):
    def test_partial_rows_and_time_errors_are_counted_separately(self):
        result = replay()
        self.assertEqual(result["changed"], ["spt01", "spt04"])
        self.assertEqual(result["replay_calls"], 0)
        for key, wrong, partial in (("raw", 4, 3), ("baseline", 3, 3), ("candidate", 1, 1)):
            totals = result["totals"][key]
            self.assertEqual([totals[k] for k in ("tp", "fp", "fn")], [18, 1, 0])
            self.assertEqual(totals["covered_placements"], 20)
            self.assertEqual(totals["correct_placements"], 20)
            self.assertEqual(totals["predicted_placements"], 20 + wrong - partial)
            self.assertEqual(totals["complaints_correct_rows"], 2)
            self.assertEqual(totals["complaints_misplaced"], wrong)
            self.assertEqual(totals["partial_rows"], partial)
            self.assertEqual(totals["temporal_errors"], 1)
            self.assertEqual(totals["clean_cases"], 6 - wrong)
            self.assertEqual(totals["exact_AB"], 6)

    def test_remaining_complaints_keep_review_and_history(self):
        for cid in ("spt02", "spt03", "spt06"):
            with self.subTest(case=cid):
                raw = read(EVIDENCE / f"{cid}.response.json")["parsed"]
                src = read(INPUT / f"{cid}.source.json")
                before, after = [prepare_clinical_draft(
                    raw, src, route_sleep_duplicates=True, match_sleep_paraphrases=True,
                    allow_partial_sleep_complaint=enabled) for enabled in (False, True)]
                self.assertEqual(after, before)
                self.assertFalse(after["export_ready"])
                self.assertTrue(after["requires_clinician_review"])
                self.assertEqual(after["draft_result"]["sections"]["complaints"],
                                 raw["sections"]["complaints"])
                self.assertEqual(after["draft_semantic_warnings"], [
                    dict(code="unverified_complaint_semantics", row_id="complaints:0", fact_ids=[])])
                if cid == "spt06":
                    self.assertEqual(after["draft_result"]["gaps"], raw["gaps"])
                    self.assertEqual(len(raw["gaps"]), 5)
                    self.assertTrue(all(g["status"] == "not_discussed" for g in raw["gaps"]))
                    self.assertEqual([g["code"] for g in after["draft_gap_reviews"]],
                                     ["gap_scope_requires_review"])
