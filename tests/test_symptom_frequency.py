import copy
import unittest
from backend.symptom_frequency_repair import repair_symptom_frequency
from backend.nightly_research import read
from tests.test_history_course_repair import source,row,result
from scripts.evaluate_symptom_frequency import evaluate

class SymptomFrequencyTests(unittest.TestCase):
    def test_three_semantic_positives_and_nine_boundary_guards(self):
        r=evaluate(read("examples/symptom-frequency-v1/offline.json"))
        self.assertEqual(r["semantic_positive_count"],3)
        self.assertEqual(r["boundary_preservation_count"],9)
        self.assertEqual(r["totals"]["control"]["covered_placements"],4)
        self.assertEqual(r["totals"]["candidate"]["covered_placements"],7)
        self.assertEqual(r["totals"]["candidate"]["fp"],0)

    def test_only_recurrence_added_strength_and_inputs_preserved(self):
        present="Сейчас сильно болит голова."; recurrence="Такое повторяется каждый день."
        src=source(present+" "+recurrence)
        original=result(complaints=[row(present)])
        snapshot=copy.deepcopy((original,src))
        after,changes,_=repair_symptom_frequency(original,src)
        self.assertEqual((original,src),snapshot)
        self.assertEqual(after["sections"]["complaints"],original["sections"]["complaints"])
        self.assertEqual(after["sections"]["illness_history"][0]["text"],"Головная боль повторяется каждый день.")
        self.assertNotIn("силь",after["sections"]["illness_history"][0]["text"].casefold())
        self.assertEqual([e["quote"] for e in after["sections"]["illness_history"][0]["evidence"]],[present,recurrence])
        self.assertEqual(len(changes),1)
        self.assertEqual(repair_symptom_frequency(after,src)[0],after)
        self.assertFalse(repair_symptom_frequency(after,src)[1])

    def test_unknown_onset_row_is_preserved_not_reinterpreted(self):
        text="Сейчас сильно тошнит. Такое повторяется каждый вечер. Не знаю, когда это началось."
        for label in ["Не знает, когда это началось.","Время начала неизвестно.","Начало неизвестно."]:
            original=result([row(label,"Не знаю, когда это началось.")])
            after,changes,_=repair_symptom_frequency(original,source(text))
            self.assertEqual(after["sections"]["illness_history"][0],original["sections"]["illness_history"][0])
            self.assertEqual(len(changes),1)

    def test_other_turn_prevents_insertion_even_when_pair_matches(self):
        text="Сейчас сильно тошнит. Такое повторяется каждый вечер."
        src=source(text);src["segments"].append(dict(id="s4",role="patient",text="Нет, это неправильно."))
        original=result()
        self.assertEqual(repair_symptom_frequency(original,src)[0],original)

    def test_nonempty_history_never_guesses_whether_paraphrase_is_duplicate(self):
        text="Сейчас сильно тошнит. Такое повторяется каждый вечер."
        for label in ["Тошнота бывает по вечерам.","Сильная тошнота.","Начало вчера."]:
            original=result([row(label,"Сейчас сильно тошнит.")])
            self.assertEqual(repair_symptom_frequency(original,source(text))[0],original)

    def test_bad_support_and_nonsynthetic_input_rejected(self):
        text="Сейчас сильно тошнит. Такое повторяется каждый вечер."
        with self.assertRaises(ValueError):repair_symptom_frequency(result([row("Тошнит.","Неверно.")]),source(text))
        with self.assertRaises(ValueError):repair_symptom_frequency(result([row("Тошнит.","Сейчас сильно тошнит.")]),source(text,"doctor"))
        src=source(text);src["synthetic"]=False
        with self.assertRaises(ValueError):repair_symptom_frequency(result(),src)
