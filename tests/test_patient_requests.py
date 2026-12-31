"""Only simulated labels on frozen synthetic text. No API credentials."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates, empty_record
from backend.clinical_semantic_extraction import extract_clinical_facts
from backend.nightly_research import read
from scripts.evaluate_patient_requests import FLAG, INPUT, pair
from tests.test_answered_turns import A, B, label, model
from tests.test_clinical_record_updates import CLINICIAN, request


def source(n):
    return read(INPUT / f"prq{n:02d}.source.json")


class RequestTests(TestCase):
    def test_move_only_patient_request_and_keep_unknowns(self):
        for n in (1, 2, 3):
            with self.subTest(case=n):
                src = source(n)
                items = [label(src, "q2")]
                if n != 1:
                    items.append(label(src, "a3", B))
                suspect = label(src, "a2")
                for gaps in ([suspect, *items], [*items, suspect]):
                    result = pair(model(*gaps), src)
                    self.assertEqual(result["candidate"]["draft"]["gaps"], items)
                    review, = result["moved"]
                    self.assertEqual(review["original_gap"], suspect)
                    self.assertEqual(review["evidence"], items[0]["evidence"] + suspect["evidence"])
                    self.assertEqual(result["actions"][-1]["code"], "quarantine_patient_request")
                    self.assertEqual(result["candidate"]["groups"][A][0]["evidence"][0]["segment_id"], "q2")

    def test_late_answer_does_not_reopen_question_or_generate_a_label(self):
        src = source(5)
        result = pair(model(label(src, "a2")), src)
        self.assertFalse(result["candidate"]["groups"][A])
        self.assertFalse(result["candidate"]["draft"]["gaps"])
        self.assertEqual(len(result["candidate"]["groups"][B]), 1)
        self.assertEqual(len(result["moved"]), 1)

    def test_mixed_and_unknown_replies_remain_visible(self):
        for n in (4, 6):
            src = source(n)
            raw = model(label(src, "a2"), label(src, "q2"))
            self.assertEqual(prepare_clinical_draft(raw, src), prepare_clinical_draft(raw, src, **FLAG))

    def test_ambiguous_evidence_is_never_suppressed(self):
        for mode in ("partial", "extra", "indirect", "uncertain", "other", "same_id",
                     "other_topic", "wrong_action", "wrong_object", "B", "not_discussed",
                     "not_synthetic", "missing", "other_question", "doctor", "partial_answer"):
            with self.subTest(mode=mode):
                src = source(1)
                q, a = src["segments"][2:4]
                if mode == "indirect":
                    a["text"] = "Мама спросила: «Можно открыть окно?»"
                if mode == "partial_answer":
                    a["text"] = "Можно открыть окно? Примерно шесть часов."
                if mode == "uncertain":
                    a["role_confirmed"] = False
                if mode == "other":
                    a["speaker_id"] = "patient2"
                if mode == "same_id":
                    a["speaker_id"] = q["speaker_id"]
                if mode == "not_synthetic":
                    src["synthetic"] = False
                if mode == "other_question":
                    q["text"] = "Что вы хотите попросить?"
                if mode == "doctor":
                    q["text"] = "Можно открыть окно?"
                gap = label(src, "q2" if mode == "doctor" else "a2")
                if mode == "partial":
                    gap["evidence"][0]["quote"] = "открыть окно"
                if mode == "extra":
                    gap["evidence"] += label(src, "q2")["evidence"]
                if mode == "missing":
                    gap["evidence"] = []
                if mode in ("B", "not_discussed"):
                    gap["status"] = B if mode == "B" else mode
                if mode == "other_topic":
                    gap["topic"] = "Продолжительность сна"
                if mode == "wrong_action":
                    gap["topic"] = "Закрыть окно"
                if mode == "wrong_object":
                    gap["topic"] = "Открыть дверь"
                raw = model(gap)
                if mode in ("missing", "same_id"):
                    reason = "invalid provenance" if mode == "missing" else "speaker_mismatch"
                    for opts in ({}, FLAG):
                        with self.assertRaisesRegex(ValueError, reason):
                            prepare_clinical_draft(raw, src, **opts)
                    continue
                self.assertEqual(prepare_clinical_draft(raw, src), prepare_clinical_draft(raw, src, **FLAG))

    def test_manual_review_protected(self):
        src = source(2)
        fact, = extract_clinical_facts(src, concepts=["drug_allergy"])["facts"]
        fact["review_status"] = "CONFIRMED"
        rec = apply_updates(empty_record(), request(empty_record(), "SET", fact=fact),
                            source=src, authority=CLINICIAN)
        saved = deepcopy(rec)
        raw = model(label(src, "a2"))
        self.assertEqual(prepare_clinical_draft(raw, src, record=rec),
                         prepare_clinical_draft(raw, src, record=rec, **FLAG))
        self.assertEqual(saved, rec)
