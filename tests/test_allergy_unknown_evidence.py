"""Verify reviewed synthetic receipts, including omissions outside the three sections."""
from unittest import TestCase

from backend.nightly_research import read
from scripts.evaluate_allergy_unknown import EVIDENCE, INPUT, replay
from scripts.evaluate_answered_turns import draft_groups
from scripts.evaluate_unresolved_ultra import A, B, targets


class AllergyUnknownEvidenceTests(TestCase):
    def test_primary_scores(self):
        results = replay()
        self.assertEqual(results["replay_calls"], 0)
        self.assertEqual(results["changed"], ["alg01"])
        self.assertEqual(results["original_usage"]["total_tokens"], 12643)
        for key in ("raw", "baseline", "candidate"):
            counts = results["totals"][key]
            raw = key == "raw"
            self.assertEqual([counts[k] for k in ("tp", "fp", "fn", "covered_placements",
                                                   "correct_placements", "predicted_placements")],
                             [10, 1, 4, 13, 13, 13] if raw else [13, 2, 1, 16, 16, 16])
            self.assertEqual([counts[k] for k in ("source_errors", "partial_rows", "unsupported_atoms")],
                             [0, 1, 0 if raw else 1])
            self.assertEqual(counts["exact_AB"], 5 if raw else 6)
        for version in ("baseline", "candidate"):
            counts = results["draft_groups"][version]
            self.assertEqual([counts[k] for k in ("A_tp", "A_fp", "A_fn", "B_tp", "B_fp", "B_fn")],
                             [3, 0, 0, 2, 0, 1] if version == "baseline" else [3, 0, 0, 3, 0, 0])

    def test_reviewed_targets_and_unrelated_water_label(self):
        for case in read(INPUT / "manifest.json")["cases"]:
            cid = case["id"]
            item = read(EVIDENCE / (cid + ".review.json"))
            review = item["gap_review"]
            self.assertTrue(review["reason"].strip())
            raw = read(EVIDENCE / (cid + ".response.json"))["parsed"]
            outputs = item["outputs"]
            for key in ("raw", "baseline", "candidate"):
                draft = raw if key == "raw" else outputs[key]["draft"]
                groups = draft_groups(draft)
                self.assertCountEqual(targets(groups[A], A).elements(), review["all_A"])
                self.assertCountEqual(targets(groups[B], B).elements(),
                                      review["candidate_and_view_B" if key == "candidate" else "raw_and_baseline_B"])
                false = [g for g in draft["gaps"] if g["status"] == "not_discussed" and g["evidence"]]
                self.assertEqual(len(false), review["false_not_discussed_raw" if key == "raw"
                                                     else "false_not_discussed_draft"])
            for version in ("baseline", "candidate"):
                groups = outputs[version]["groups"]
                for status, name in ((A, "all_A"), (B, "candidate_and_view_B")):
                    self.assertCountEqual(targets(groups[status], status).elements(), review[name])
