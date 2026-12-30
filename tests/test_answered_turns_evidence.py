"""Regression checks for independently reviewed replies and separate offline controls."""
from unittest import TestCase

from backend.nightly_research import read
from scripts.diagnose_answered_turns import duration_probes, patient_requests
from scripts.evaluate_answered_turns import A, B, EVIDENCE, INPUT, draft_groups, replay


class AnsweredEvidenceTests(TestCase):
    def test_incomplete_answer_changes_only_the_source_view(self):
        results = replay()
        self.assertEqual(results["replay_calls"], 0)
        self.assertEqual(results["changed"], [])
        self.assertEqual(results["view_changes"], ["aq06"])
        for key, tp, fn, correct in (("raw", 14, 2, 19), ("baseline", 16, 0, 21),
                                      ("candidate", 16, 0, 21)):
            scores = results["totals"][key]
            self.assertEqual([scores[k] for k in ("tp", "fp", "fn", "covered_placements",
                                                   "correct_placements", "source_errors")],
                             [tp, 0, fn, correct, correct, 1])
        for key, hits, missed in (("baseline", 2, 1), ("candidate", 3, 0)):
            keys = ("A_tp", "A_fp", "A_fn", "B_tp", "B_fp", "B_fn")
            self.assertEqual([results["totals"][key][k] for k in keys], [hits, 0, missed, 3, 0, 0])
            self.assertEqual([results["draft_groups"][key][k] for k in keys], [2, 1, 1, 3, 0, 0])

    def test_manual_gap_review_and_references(self):
        for case in read(INPUT / "manifest.json")["cases"]:
            item = read(EVIDENCE / (case["id"] + ".review.json"))
            review = item["gap_review"]
            self.assertTrue(review["reason"].strip())
            raw = read(EVIDENCE / (case["id"] + ".response.json"))["parsed"]
            outputs = item["outputs"]
            for draft in (raw, outputs["baseline"]["draft"], outputs["candidate"]["draft"]):
                groups = draft_groups(draft)
                for key, name in ((A, "raw_and_draft_A"), (B, "all_B")):
                    self.assertEqual([g["evidence"][0]["segment_id"] for g in groups[key]], review[name])
            for version in ("baseline", "candidate"):
                groups = outputs[version]["groups"]
                for key, name in ((A, version + "_view_A"), (B, "all_B")):
                    self.assertEqual([g["evidence"][-1]["segment_id"] for g in groups[key]], review[name])

    def test_patient_requests_and_limits_of_the_duration_rule(self):
        self.assertEqual(patient_requests(), [["ua05", "a2"], ["aq03", "a2"]])
        probes = duration_probes()
        self.assertEqual(probes["baseline"]["missed"], [1, 2, 3, 4])
        self.assertEqual(probes["candidate"]["missed"], [3, 4])
        for version in probes.values():
            counts = version["metrics"]
            self.assertEqual([counts[k] for k in ("A_fp", "B_tp", "B_fp", "B_fn")], [0, 2, 0, 0])
