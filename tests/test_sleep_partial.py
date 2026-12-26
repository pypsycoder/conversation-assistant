"""Artificial sleep clauses. Never call Ultra or use saved replies here."""
from copy import deepcopy
from itertools import product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from scripts.evaluate_sleep_partial import INPUT, pair
from tests.test_sleep_course import row
from tests.test_sleep_paraphrase import fixture, project


def candidate(raw, src):
    return prepare_clinical_draft(raw, src, route_sleep_duplicates=True,
                                  match_sleep_paraphrases=True, allow_partial_sleep_complaint=True)


def short_case():
    raw, src = fixture()
    raw["sections"]["complaints"][0]["text"] = "Трудности с засыпанием прошлой весной."
    return raw, src


class SleepPartialTests(TestCase):
    def test_six_inputs_short_row_both_orders_and_persistent_current_complaint(self):
        for case in read(INPUT / "manifest.json")["cases"]:
            self.assertEqual(case["split"], "validation")
            src = read(INPUT / case["source"])
            period = src["segments"][0]["text"].removeprefix("Как вы засыпали ").removesuffix("?")
            current = "complaints" in read(INPUT / case["gold"])["facts"][1]["required_sections"]
            for order, reverse in product((False, True), repeat=2):
                with self.subTest(case=case["id"], order=order, reverse=reverse):
                    text = (f"{period.capitalize()} было трудно уснуть." if order
                            else f"Трудности с засыпанием {period}.")
                    short = dict(row(src, "a1"), text=text)
                    keep = [row(src, "a2")] if current else []
                    complaints = keep + [short] if reverse else [short] + keep
                    history = [row(src, sid) for sid in ("a1", "a2")]
                    raw = dict(sections=dict(complaints=complaints, illness_history=history,
                                             life_history=[row(src, "a3")]), gaps=[])
                    saved = deepcopy(raw)
                    views = pair(raw, src)
                    self.assertEqual(raw, saved)
                    self.assertEqual(views["baseline"]["draft"], saved)
                    expected = deepcopy(saved)
                    expected["sections"]["complaints"] = keep
                    self.assertEqual(views["candidate"]["draft"], expected)
                    action, = views["actions"]
                    self.assertEqual(action["before"], short)
                    self.assertEqual(action["destination"], "illness_history")
                    self.assertEqual(action["row_id"], "complaints:" + str(complaints.index(short)))

    def test_omission_is_not_a_wildcard(self):
        for section, text in product(("complaints", "illness_history"), (
                "Трудности с засыпанием прошлой осенью.",
                "Прошлой весной было трудно уснуть дважды в неделю.",
                "Прошлой весной было трудно уснуть каждую ночь.",
                "Прошлой весной иногда было трудно уснуть.",
                "Прошлой весной почти всегда было трудно уснуть.",
                "Трудности с засыпанием сейчас.",
                "Трудности с засыпанием.",
                "Прошлой весной было трудно уснуть и сейчас тоже.",
                "Прошлой весной было трудно уснуть. Теперь трудно заснуть раз в неделю.",
                "Трудности с засыпанием прошлой весной после отмены препарата.",
                "Трудности с засыпанием прошлой весной у сестры.",
                "Прошлой весной трудностей с засыпанием не было.",
                "Прошлой весной не помню, как засыпал.",
                "Прошлой весной с трудом засыпала.",
                "Ранние пробуждения прошлой весной.",
                "Прошлой весной было трудно уснуть?",
        )):
            with self.subTest(section=section, text=text):
                raw, src = short_case()
                raw["sections"][section][0]["text"] = text
                self.assertEqual(candidate(raw, src), project(raw, src))

    def test_missing_or_unreliable_support(self):
        for mode in ("no_history", "short_history", "short_source", "partial_history_quote",
                     "partial_complaint_quote", "extra_source", "extra_history", "wrong_source",
                     "wrong_speaker", "wrong_question", "unconfirmed", "conflict", "correction",
                     "wrong_period", "non_synthetic"):
            with self.subTest(mode=mode):
                raw, src = short_case()
                turns = src["segments"]
                history = raw["sections"]["illness_history"]
                short = raw["sections"]["complaints"][0]
                if mode == "no_history":
                    history.pop(0)
                elif mode == "short_history":
                    history[0]["text"] = short["text"]
                elif mode == "short_source":
                    turns[1]["text"] = "Прошлой весной мне было трудно заснуть."
                    for r in (history[0], short):
                        r["evidence"] = row(src, "a0")["evidence"]
                elif mode.startswith("partial_"):
                    r = history[0] if mode == "partial_history_quote" else short
                    r["evidence"][0]["quote"] = "мне было трудно заснуть"
                elif mode == "extra_source":
                    short["evidence"] += row(src, "a1")["evidence"]
                elif mode == "extra_history":
                    history.append(row(src, "a0"))
                elif mode == "wrong_source":
                    short["evidence"] = row(src, "a1")["evidence"]
                elif mode == "wrong_speaker":
                    turns[3]["speaker_id"] = "other"
                elif mode == "wrong_question":
                    turns[0]["text"] = "Как засыпала ваша мама прошлой весной?"
                elif mode == "unconfirmed":
                    turns[1]["role_confirmed"] = False
                elif mode == "wrong_period":
                    turns[0]["text"] = "Как вы засыпали прошлой зимой?"
                elif mode == "non_synthetic":
                    src["synthetic"] = False
                else:
                    text = ("Я ошибся, весной проблем не было." if mode == "correction"
                            else "Сейчас трудно уснуть два раза в неделю.")
                    turns.extend([dict(turns[2], id="q2"), dict(turns[3], id="a2", text=text)])
                self.assertEqual(candidate(raw, src), project(raw, src))

    def test_requires_previous_opt_ins(self):
        raw, src = short_case()
        for flags in ({}, dict(route_sleep_duplicates=True), dict(match_sleep_paraphrases=True)):
            self.assertEqual(prepare_clinical_draft(raw, src, allow_partial_sleep_complaint=True, **flags),
                             prepare_clinical_draft(raw, src, **flags))
