"""Paired synthetic tests for topic shifts and delayed medication recall."""
import unittest

from backend.clinical_semantic_pipeline import process_dialogue
from backend.nightly_research import read
from tests.test_clinical_unresolved import A, B, EMPTY, groups, ids, interview

NAME = "Как называется препарат, который вы сейчас принимаете?"
FOLLOWUP = "Вы вспомнили название препарата?"


def recall(*, first="Название препарата не помню.", follow=FOLLOWUP,
           answer="Вспомнила, сейчас принимаю флуоксетин.",
           middle=("Как вы спите?", "Сплю семь часов.")):
    return interview(("doctor", NAME), ("patient", first),
                     ("doctor", middle[0]), ("patient", middle[1]),
                     ("doctor", follow), ("patient", answer))


class FollowupTests(unittest.TestCase):
    def test_prior_ua05_and_ua06(self):
        for case in ("ua05", "ua06"):
            with self.subTest(case=case):
                source = read(f"examples/unresolved-ultra-v1/{case}.source.json")
                expected = read(f"examples/unresolved-ultra-v1/{case}.gold.json")["unresolved"]
                actual = groups(source)
                for key in (A, B):
                    self.assertEqual([x[-1] for x in ids(actual[key])], expected[key])

    def test_standalone_request_keeps_duration_question_open(self):
        for text in ("Можно прикрыть дверь?", "Можно мне воды?", "Можно открыть окно?"):
            src = interview(("doctor", "Сколько часов вы обычно спите?"), ("patient", text),
                            ("doctor", "Как называется препарат?"), ("patient", "Не помню."))
            self.assertEqual(ids(groups(src)[A]), [["s0"]])
            self.assertEqual(ids(groups(src)[B]), [["s2", "s3"]])

    def test_request_after_substantive_reply_or_before_continuation(self):
        q = ("doctor", "Сколько часов вы спите за ночь?")
        for turns in ((("patient", "Пять часов. Можно открыть окно?"),),
                      (("patient", "Можно открыть окно?"), ("patient", "Шесть часов.")),
                      (("patient", "Часов семь?"),)):
            self.assertEqual(groups(interview(q, *turns)), EMPTY)
        self.assertEqual(groups(interview(("doctor", "Чего бы вы хотели?"),
                                          ("patient", "Можно мне воды?"))), EMPTY)

    def test_ub06_keeps_the_exact_sleep_question_and_separate_unknown(self):
        src = read("examples/unresolved-followup-v1/ub06.source.json")
        expected = read("examples/unresolved-followup-v1/ub06.gold.json")["unresolved"]
        actual = groups(src)
        for key in (A, B):
            self.assertEqual([row[-1] for row in ids(actual[key])], expected[key])
        self.assertEqual(ids(actual[A]), [["q2"]])
        self.assertEqual(actual[A][0]["evidence"][0]["quote"], "Сколько часов вы спите за ночь?")
        self.assertEqual(ids(actual[B]), [["q4", "a4"]])

    def test_polite_water_requests_alone_leave_sleep_duration_open(self):
        q = ("doctor", "Сколько часов вы спите за ночь?")
        for request in ("Можно попросить стакан воды?", "Можно мне, пожалуйста, воды?",
                        "Можно, пожалуйста, стакан воды?", "А можно немного воды?",
                        "Дайте, пожалуйста, стакан воды.", "Можно мне воды, пожалуйста?",
                        "Можно  попросить  глоток воды?"):
            with self.subTest(request=request):
                actual = groups(interview(q, ("patient", request)))
                self.assertEqual(ids(actual[A]), [["s0"]])
                self.assertFalse(actual[B])

    def test_water_request_does_not_hide_an_answer_or_start_a_new_topic(self):
        q = ("doctor", "Сколько часов вы спите за ночь?")
        request = ("patient", "Можно попросить стакан воды?")
        for text in ("Обычно пять часов. Можно попросить стакан воды?",
                     "Можно попросить стакан воды? Я сплю около семи часов.",
                     "Вы имеете в виду дневной сон?", "Часов шесть?"):
            with self.subTest(reply=text):
                self.assertEqual(groups(interview(q, ("patient", text))), EMPTY)
        self.assertEqual(groups(interview(q, request, ("patient", "Пять часов."))), EMPTY)
        unknown = groups(interview(q, request, ("patient", "Не помню.")))
        self.assertFalse(unknown[A])
        self.assertEqual(ids(unknown[B]), [["s0", "s2"]])
        self.assertEqual(groups(interview(("doctor", "Что вы хотите выпить?"), request)), EMPTY)

    def test_delayed_recall_only_removes_the_name(self):
        src = recall(middle=("Что известно о лечении отца?", "Не знаю, лечился ли отец."))
        first = process_dialogue(src)
        self.assertEqual(ids(first["view"]["unresolved_information"][B]), [["s2", "s3"]])
        replay = process_dialogue(src, record=first["record"])
        self.assertEqual(replay["record"], first["record"])
        self.assertEqual(replay["view"], first["view"])

    def test_wrong_drug_time_attribute_or_uncertain_answer(self):
        for edit in (dict(follow="Как называется второе лекарство?"),
                     dict(follow="Вспомнили дозу препарата?", answer="Вспомнила, 10 мг."),
                     dict(first="Не помню название и дозировку."),
                     dict(answer="Вспомнила, раньше принимала флуоксетин."),
                     dict(answer="Вспомнила, кажется, принимаю сертралин."),
                     dict(answer="Вспомнила, сейчас принимаю таблетки."),
                     dict(middle=("Что вы ещё принимаете?", "Ещё принимаю сертралин.")),
                     dict(middle=("Что принимает мама?", "Мама принимает флуоксетин."))):
            with self.subTest(edit=edit):
                self.assertIn(["s0", "s1"], ids(groups(recall(**edit))[B]))

    def test_explicit_dose_of_same_drug_is_independent(self):
        same = recall(middle=("Какую дозу этого препарата вы принимаете?", "Дозу не помню."))
        self.assertEqual(ids(groups(same)[B]), [["s2", "s3"]])
        other = recall(middle=("Какую дозу другого препарата вы принимаете?", "Дозу не помню."))
        self.assertEqual(ids(groups(other)[B]), [["s0", "s1"], ["s2", "s3"]])

    def test_reviewed_unknown_is_not_hidden_by_automatic_recall(self):
        from backend.clinical_record_updates import apply_updates, empty_record, record_view
        from backend.clinical_semantic_extraction import extract_clinical_facts
        from tests.test_clinical_record_updates import CLINICIAN, request

        src = recall(first="Не помню название препарата.")
        fact, = extract_clinical_facts(src, concepts=["medication_name"])["facts"]
        fact["review_status"] = "CONFIRMED"
        rec = apply_updates(empty_record(), request(empty_record(), "SET", fact=fact),
                            source=src, authority=CLINICIAN)
        self.assertEqual(ids(record_view(rec)["unresolved_information"][B]), [["s0", "s1"]])
        self.assertEqual(rec["facts"], [fact])

    def test_speakers_and_versions_do_not_mix(self):
        for pos, edit in ((5, dict(role_confirmed=False)), (5, dict(speaker_id="other")),
                          (4, dict(speaker_id="other")), (5, dict(role="relative"))):
            src = recall()
            src["segments"][pos].update(edit)
            self.assertIn(["s0", "s1"], ids(groups(src)[B]))
        src = recall()
        first = process_dialogue(src)
        src["revision"] = 2
        src["segments"][5].update(revision=2, text="Нет, так и не вспомнила.")
        later = process_dialogue(src, record=first["record"])
        self.assertIn(["s0", "s1"], ids(later["view"]["unresolved_information"][B]))
