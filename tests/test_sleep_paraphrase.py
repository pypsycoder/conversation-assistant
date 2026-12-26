"""Artificial rows used before collection. No Ultra replies are needed here."""
from copy import deepcopy
from itertools import permutations, product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from tests.test_sleep_course import row
from tests.test_sleep_routing import example, interview, routed


def project(raw, src):
    return prepare_clinical_draft(raw, src, route_sleep_duplicates=True, match_sleep_paraphrases=True)


def fixture():
    src = interview("Теперь трудно заснуть раз в неделю.")
    src["segments"][1]["text"] = "Прошлой весной мне было трудно заснуть три раза в неделю."
    raw = example(src)
    raw["sections"]["complaints"][0]["text"] = "Трудности с засыпанием прошлой весной трижды в неделю."
    raw["sections"]["illness_history"][0]["text"] = "Прошлой весной 3 раза в неделю было трудно уснуть."
    return raw, src


class SleepParaphraseTests(TestCase):
    def test_orders_frequency_and_current_symptom(self):
        for i, j in product(permutations(range(3)), repeat=2):
            with self.subTest(complaint=i, history=j):
                raw, src = fixture()
                for section, order, words in (
                    ("complaints", i, ["прошлой весной", "трижды в неделю", "трудности с засыпанием"]),
                    ("illness_history", j, ["прошлой весной", "3 раза в неделю", "было трудно уснуть"]),
                ):
                    raw["sections"][section][0]["text"] = " ".join(words[k] for k in order).capitalize() + "."
                frozen = deepcopy(raw)
                before = routed(raw, src)
                after = project(raw, src)
                self.assertEqual(raw, frozen)
                self.assertEqual(before["draft_result"], raw)
                expected = deepcopy(raw)
                expected["sections"]["complaints"].pop(0)
                self.assertEqual(after["draft_result"], expected)
                self.assertEqual(after["clinical_record"], before["clinical_record"])
                self.assertEqual(after["clinical_view"], before["clinical_view"])
                self.assertEqual(after["draft_provenance_errors"], [])
                self.assertEqual(project(expected, src)["draft_result"], expected)
                self.assertFalse(after["export_ready"])

    def test_near_matches_on_either_side_abstain(self):
        for section, text in product(("complaints", "illness_history"), (
                "Трудности с засыпанием прошлой зимой трижды в неделю.",
                "Трудности с засыпанием прошлой весной дважды в неделю.",
                "Трудности с засыпанием прошлой весной каждую ночь.",
                "Трудности с засыпанием прошлой весной.",
                "Трудности с засыпанием трижды в неделю.",
                "Пробуждения прошлой весной трижды в неделю.",
                "Прошлой весной три раза в неделю не было трудно заснуть.",
                "Прошлой весной трижды в неделю было трудно уснуть и сейчас тоже.",
                "Прошлой весной трижды в неделю было трудно заснуть. Сейчас реже.",
                "Прошлой весной трижды в неделю было трудно заснуть после лекарства.",
                "Прошлой весной три раза в неделю у матери были трудности с засыпанием.",
                "Прошлой весной три раза в неделю с трудом засыпала.",
                "Прошлой весной трижды в неделю было трудно заснуть?",
                "Трудности с засыпанием прошлой весной трижды в неделю, каждую ночь.",
        )):
            with self.subTest(section=section, text=text):
                raw, src = fixture()
                raw["sections"][section][0]["text"] = text
                self.assertEqual(project(raw, src), routed(raw, src))

    def test_context_and_evidence(self):
        for mode in ("partial", "mixed", "missing", "correction", "speaker", "unconfirmed",
                     "other_period", "conflict", "source_frequency", "family", "disabled"):
            with self.subTest(mode=mode):
                raw, src = fixture()
                turns = src["segments"]
                history = raw["sections"]["illness_history"]
                if mode == "partial":
                    history[0]["evidence"][0]["quote"] = "три раза в неделю."
                elif mode == "mixed":
                    history[:] = [row(src, "a0", "a1")]
                elif mode == "missing":
                    history.pop(0)
                elif mode == "speaker":
                    turns[3]["speaker_id"] = "other"
                elif mode == "unconfirmed":
                    turns[0]["role_confirmed"] = False
                elif mode == "other_period":
                    turns[0]["text"] = "Как вы засыпали прошлой зимой?"
                elif mode == "family":
                    turns[0]["text"] = "Как засыпал ваш брат прошлой весной?"
                elif mode == "source_frequency":
                    turns[1]["text"] = turns[1]["text"].replace("три раза", "два раза")
                    for section in ("complaints", "illness_history"):
                        raw["sections"][section][0]["evidence"] = row(src, "a0")["evidence"]
                elif mode == "disabled":
                    src["synthetic"] = False
                else:
                    text = ("Я ошибся, весной проблем не было." if mode == "correction"
                            else "Сейчас трудно уснуть три раза в неделю.")
                    turns.extend([dict(turns[2], id="q2"), dict(turns[3], id="a2", text=text)])
                self.assertEqual(project(raw, src), routed(raw, src))

    def test_do_not_extend_denial_rule_or_enable_by_default(self):
        raw, src = fixture()
        src["segments"][3]["text"] = "Теперь жалоб на засыпание нет."
        for section in ("complaints", "illness_history"):
            raw["sections"][section][1] = row(src, "a1")
        self.assertEqual(project(raw, src)["draft_result"]["sections"]["complaints"], [row(src, "a1")])
        self.assertEqual(prepare_clinical_draft(raw, src, match_sleep_paraphrases=True),
                         prepare_clinical_draft(raw, src))

    def test_nightly_noun_with_punctuation_and_easy_now(self):
        src = interview("Сейчас я засыпаю легко.")
        raw = example(src)
        raw["sections"]["complaints"] = [dict(row(src, "a0"),
            text="Трудности с засыпанием прошлой весной — каждую ночь.")]
        self.assertEqual(routed(raw, src)["draft_result"], raw)
        after = project(raw, src)
        self.assertFalse(after["draft_result"]["sections"]["complaints"])
        self.assertEqual(after["draft_result"]["sections"]["illness_history"],
                         raw["sections"]["illness_history"])
        self.assertEqual(after["normalization_actions"][0]["before"], raw["sections"]["complaints"][0])
