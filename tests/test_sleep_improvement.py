"""Artificial scenarios, distinct from archived and new Ultra replies."""
from copy import deepcopy
from itertools import product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from scripts.evaluate_sleep_improvement import CANDIDATE, CONTROL, INPUT, pair
from tests.test_sleep_course import row


def interview(number):
    src = read(INPUT / f"sim{number:02d}.source.json")
    return src, dict(sections=dict(complaints=[row(src, "a2")],
                                   illness_history=[row(src, "a1"), row(src, "a2")],
                                   life_history=[row(src, "a3")]), gaps=[])


class SleepImprovementTests(TestCase):
    def assert_abstention(self, src, raw):
        before = prepare_clinical_draft(raw, src, **CONTROL)
        after = prepare_clinical_draft(raw, src, **CANDIDATE)
        self.assertEqual(before, after)

    def test_only_complete_current_duplicate_moves(self):
        for number, reverse, verb in product(range(1, 5), (False, True),
                                              ("я засыпаю", "засыпаю", "засыпает")):
            with self.subTest(case=number, reverse=reverse, verb=verb):
                src, raw = interview(number)
                turns = src["segments"]
                word = turns[3]["text"].split()[-1]
                if reverse:
                    turns[:4] = turns[2:4] + turns[:2]
                sections = raw["sections"]
                sections["complaints"][0]["text"] = f"Теперь {verb} {word}"
                sections["illness_history"][1]["text"] = f"Сейчас засыпает {word}"
                views = pair(raw, src)
                self.assertEqual(views["baseline"]["draft"], raw)
                expected = deepcopy(raw)
                expected["sections"]["complaints"].clear()
                self.assertEqual(views["candidate"]["draft"], expected)
                action, = views["actions"]
                self.assertEqual(action["before"], sections["complaints"][0])
                self.assertEqual(action["destination"], "illness_history")

    def test_active_frequency_and_mixed_turn_are_preserved(self):
        for number in (5, 6):
            src, raw = interview(number)
            self.assert_abstention(src, raw)
            self.assertEqual(pair(raw, src)["candidate"]["draft"], raw)
            for section in ("complaints", "illness_history"):
                raw["sections"][section][-1]["text"] = "Сейчас засыпает легче."
            self.assert_abstention(src, raw)

    def test_disagreeing_or_incomplete_rows(self):
        for section, problem in product(("complaints", "illness_history"),
                                        ("partial", "duplicate", "mismatch", "mixed", "other",
                                         "denial", "past", "comparison", "unknown", "residual")):
            with self.subTest(section=section, problem=problem):
                src, raw = interview(2)
                rows = raw["sections"][section]
                target = rows[-1]
                if problem == "partial":
                    target["evidence"][0]["quote"] = "засыпаю легче"
                elif problem == "duplicate":
                    rows.append(deepcopy(target))
                elif problem == "mixed":
                    target["evidence"].extend(row(src, "a1")["evidence"])
                elif problem == "other":
                    target["evidence"] = row(src, "a1")["evidence"]
                else:
                    target["text"] = {
                        "mismatch": "Сейчас засыпает легко.",
                        "denial": "Сейчас жалоб на засыпание нет.",
                        "past": "Зимой засыпал легче.",
                        "comparison": "Сейчас засыпает легче по сравнению с прошлой зимой.",
                        "unknown": "Не помню, легче ли засыпаю сейчас.",
                        "residual": "Сейчас засыпаю легче, но иногда долго не сплю.",
                    }[problem]
                self.assert_abstention(src, raw)
        src, raw = interview(2)
        raw["sections"]["illness_history"].pop()
        self.assert_abstention(src, raw)

    def test_other_subjects_corrections_and_unconfirmed_sources(self):
        for mode in ("speaker", "relative", "frequency", "correction", "conflict", "uncertain"):
            with self.subTest(mode=mode):
                src, raw = interview(2)
                turns = src["segments"]
                if mode == "speaker":
                    turns[3]["speaker_id"] = "other"
                elif mode == "relative":
                    turns[2]["text"] = "Как засыпает ваша мать?"
                elif mode == "frequency":
                    turns[2]["text"] = "Как часто вам сейчас трудно уснуть?"
                elif mode == "uncertain":
                    turns[3]["role_confirmed"] = False
                    with self.assertRaisesRegex(ValueError, "Invalid source or citations"):
                        pair(raw, src)
                else:
                    answer = ("Нет, я ошибся, улучшения нет." if mode == "correction"
                              else "Теперь трудно уснуть раз в неделю.")
                    turns.extend([dict(turns[2], id="q4"), dict(turns[3], id="a4", text=answer)])
                self.assert_abstention(src, raw)

    def test_separate_past_and_present_keep_original_action_ids(self):
        src, raw = interview(2)
        raw["sections"]["complaints"].append(row(src, "a1"))
        views = pair(raw, src)
        self.assertEqual(len(views["baseline"]["draft"]["sections"]["complaints"]), 1)
        self.assertFalse(views["candidate"]["draft"]["sections"]["complaints"])
        self.assertEqual([a["row_id"] for a in views["actions"]], ["complaints:1", "complaints:0"])

    def test_disabled_by_default_and_for_non_synthetic_text(self):
        src, raw = interview(2)
        default = prepare_clinical_draft(raw, src)
        self.assertEqual(default["draft_result"], raw)
        self.assertEqual(default, prepare_clinical_draft(raw, src, route_sleep_improvement=True))
        src["synthetic"] = False
        self.assert_abstention(src, raw)
