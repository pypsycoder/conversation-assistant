"""Synthetic tests for a delayed name, with and without a model row."""
import copy
import unittest

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates
from backend.clinical_semantic_extraction import semantic_check
from backend.clinical_semantics import normalize_source
from tests.test_clinical_record_updates import CLINICIAN, request
from tests.test_clinical_unresolved import B, ids, interview

NAME = "Как называется лекарство, которое вы сейчас принимаете?"
DOSE = "Какую дозу этого лекарства вы принимаете?"
FOLLOW = "Вы вспомнили название лекарства?"


def scenario(answer="Вспомнил, сейчас принимаю пароксетин.", question=FOLLOW):
    return interview(("doctor", NAME), ("patient", "Не помню."),
                     ("doctor", DOSE), ("patient", "Дозу не помню."),
                     ("doctor", question), ("patient", answer))


def extraction(source, include=False):
    first, last = [dict(segment_id=f"s{i}", quote=source["segments"][i]["text"]) for i in (1, 5)]
    rows = [dict(text=last["quote"], evidence=[last])] if include else []
    return dict(sections=dict(complaints=[], illness_history=rows, life_history=[]),
                gaps=[dict(topic="current_medication_name", status=B, evidence=[first])])


class MedicationRecallTests(unittest.TestCase):
    def test_missing_and_supplied_rows_agree(self):
        for phrase in ("Вспомнила, принимаю ", "Я вспомнил, сейчас принимаю ", "Сейчас принимаю "):
            for drug in ("пароксетин", "эсциталопрам"):
                src = scenario(phrase + drug + ".")
                for included in (True, False):
                    with self.subTest(phrase=phrase, drug=drug, row=included):
                        raw = extraction(src, included)
                        frozen = copy.deepcopy(raw)
                        result = prepare_clinical_draft(raw, src)
                        self.assertEqual(raw, frozen)
                        view = result["clinical_view"]
                        fact, = view["active"]
                        self.assertEqual((fact["concept"], fact["qualifier"], fact["state"],
                                          fact["temporal"]["scope"], fact["attributes"]),
                                         ("medication_use", drug, "PRESENT", "CURRENT", {}))
                        self.assertEqual(semantic_check(fact, normalize_source(src)), "recognized")
                        self.assertEqual(ids([fact]), [["s5", "s4"]])
                        self.assertEqual(ids(view["unresolved_information"][B]), [["s2", "s3"]])
                        self.assertFalse(any(c["message"] == "unanswered_question" for c in view["clarifications"]))
                        draft = result["draft_result"]
                        self.assertFalse(draft["gaps"])
                        self.assertFalse(draft["sections"]["complaints"] or draft["sections"]["life_history"])
                        history = draft["sections"]["illness_history"]
                        self.assertEqual(sum(drug in row["text"] for row in history), 1)
                        self.assertIn(["s0", "s1", "s4", "s5"], ids(history))
                        self.assertIn(["s3"], ids(history))
                        self.assertFalse(result["export_ready"])

    def test_ambiguous_or_different_reference_never_resolves_the_name(self):
        for src in (scenario("Вспомнила, раньше принимала пароксетин."),
                    scenario("Вспомнил, сейчас не принимаю пароксетин."),
                    scenario("Вспомнил, сейчас принимаю пароксетин?", FOLLOW),
                    scenario("Вспомнил, возможно, принимаю пароксетин."),
                    scenario("Вспомнил, мама принимает пароксетин."),
                    scenario(question="Как называется второй препарат?"),
                    scenario(question="Что принимает ваш отец?")):
            result = prepare_clinical_draft(extraction(src), src)
            self.assertFalse(result["clinical_view"]["active"])
            self.assertIn(["s0", "s1"], ids(result["clinical_view"]["unresolved_information"][B]))
            self.assertTrue(result["draft_result"]["gaps"])

    def test_speaker_and_source_boundaries(self):
        for edit in (dict(speaker_id="another"), dict(role="relative"), dict(role_confirmed=False)):
            src = scenario()
            src["segments"][5].update(edit)
            view = prepare_clinical_draft(extraction(src), src)["clinical_view"]
            self.assertFalse(view["active"])
            self.assertIn(["s0", "s1"], ids(view["unresolved_information"][B]))

    def test_revised_question_is_not_the_same_drug(self):
        src = scenario()
        first = prepare_clinical_draft(extraction(src), src)
        src["revision"] = 2
        src["segments"][4].update(text="Что принимает ваш отец?", revision=2)
        revised = prepare_clinical_draft(extraction(src), src, record=first["clinical_record"])
        self.assertFalse(revised["clinical_view"]["active"])
        self.assertEqual(len(revised["clinical_view"]["history"]), 1)
        self.assertIn(["s0", "s1"], ids(revised["clinical_view"]["unresolved_information"][B]))

    def test_reviewed_removal_is_not_undone_by_replay(self):
        src = scenario()
        raw = extraction(src, True)
        record = prepare_clinical_draft(raw, src)["clinical_record"]
        target = record["facts"][0]["id"]
        removed = apply_updates(record, request(record, "REMOVE", target_id=target,
                                reason="Synthetic reviewed removal"), authority=CLINICIAN)
        replay = prepare_clinical_draft(raw, src, record=removed)
        self.assertEqual(replay["clinical_record"], removed)
        self.assertFalse(replay["clinical_view"]["active"])
        self.assertIn(["s0", "s1"], ids(replay["clinical_view"]["unresolved_information"][B]))
        self.assertNotIn("пароксетин", str(replay["draft_result"]["sections"]))
