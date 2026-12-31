"""Replay six synthetic receipts, keeping the later diagnostic separate."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from scripts.diagnose_patient_requests import discrepancies
from scripts.evaluate_patient_requests import EVIDENCE, FLAG, INPUT, pair, replay
from tests.test_answered_turns import A, B


class RequestEvidenceTests(TestCase):
    def test_same_sections_and_views(self):
        results = replay()
        self.assertEqual(results["replay_calls"], 0)
        self.assertEqual(results["changed"], [])
        self.assertEqual(results["original_usage"]["total_tokens"], 12258)
        for key in ("raw", "baseline", "candidate"):
            counts = results["totals"][key]
            raw = key == "raw"
            self.assertEqual([counts[k] for k in ("tp", "fp", "fn", "covered_placements",
                                                   "correct_placements", "predicted_placements")],
                             [13, 0, 2, 16, 16, 17] if raw else [15, 0, 0, 18, 18, 19])
            self.assertEqual([counts[k] for k in ("source_errors", "metadata_rows",
                                                   "life_history_misplaced")], [1, 1, 1])
            self.assertEqual(counts["exact_AB"], 5 if raw else 6)
        for version in ("baseline", "candidate"):
            counts = results["draft_groups"][version]
            self.assertEqual([counts[k] for k in ("A_tp", "A_fp", "A_fn", "B_tp", "B_fp", "B_fn")],
                             [3, 0, 0, 3, 0, 1])

    def test_reviewed_gap_quotes(self):
        for case in read(INPUT / "manifest.json")["cases"]:
            cid = case["id"]
            item = read(EVIDENCE / (cid + ".review.json"))
            review = item["gap_review"]
            self.assertTrue(review["reason"].strip())
            raw = read(EVIDENCE / (cid + ".response.json"))["parsed"]
            outputs = item["outputs"]
            self.assertEqual(outputs["candidate"], outputs["baseline"])
            self.assertEqual(outputs["moved"], [])
            for draft in (raw, outputs["candidate"]["draft"]):
                for status, name in ((A, "all_A"), (B, "raw_and_draft_B"), ("not_discussed", "not_discussed")):
                    ids = [g["evidence"][0]["segment_id"] for g in draft["gaps"] if g["status"] == status]
                    self.assertEqual(ids, review[name])
            for status, name in ((A, "all_A"), (B, "view_B")):
                ids = [g["evidence"][-1]["segment_id"] for g in outputs["candidate"]["groups"][status]]
                self.assertEqual(ids, review[name])

    def test_archived_patient_request_with_preserved_doctor_question(self):
        for corpus, evidence, cid in (("unresolved-ultra-v1", "unresolved-ultra-2026-12-17", "ua05"),
                                      ("answered-turns-v1", "answered-turns-2026-12-30", "aq03")):
            src = read(INPUT.parent / corpus / (cid + ".source.json"))
            raw = read(EVIDENCE.parent / evidence / (cid + ".response.json"))["parsed"]
            result = pair(raw, src)
            review, = result["moved"]
            self.assertEqual([e["segment_id"] for e in review["evidence"]], ["q2", "a2"])
            questions = [g for g in result["candidate"]["draft"]["gaps"] if g["status"] == A]
            self.assertEqual(questions, [raw["gaps"][0]])

    def test_secondary_disagreement_check_is_read_only(self):
        src = read(INPUT / "prq03.source.json")
        raw = read(EVIDENCE / "prq03.response.json")["parsed"]
        result = prepare_clinical_draft(raw, src, **FLAG)
        before = deepcopy(result)
        self.assertEqual(discrepancies(src, result), dict(
            request_labels=[["a2", "not_discussed", "Потребность в воде"]], uncited_unknown=["a3"]))
        self.assertEqual(before, result)
