"""Synthetic controls for a redundant past label in a complaint."""
from copy import deepcopy
from itertools import product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from scripts.evaluate_sleep_past_label import INPUT, CONTROL, CANDIDATE, pair
from tests.test_sleep_course import row


def build(n=1, reverse=False, alternate=False):
    src = read(INPUT / f"spl{n:02d}.source.json")
    turns = src["segments"]
    period = turns[0]["text"].split("засыпали ")[1][:-1]
    frequency = turns[1]["text"].casefold().split(" " + period)[0]
    detail = f"{period} {frequency}" if alternate else f"{frequency} {period}"
    old = dict(row(src, "a1"), text=f"Трудности с засыпанием в прошлом: {detail}.")
    current = [row(src, "a2")] if n >= 5 else []
    if reverse:
        turns[:4] = turns[2:4] + turns[:2]
    return src, dict(sections=dict(complaints=[old] + current, illness_history=[
        row(src, "a1"), row(src, "a2")], life_history=[row(src, "a3")]), gaps=[])


class SleepPastLabelTests(TestCase):
    def test_orders_and_current_symptoms(self):
        for n, reverse, alternate in product(range(1, 7), (False, True), (False, True)):
            with self.subTest(case=n, reverse=reverse, alternate=alternate):
                src, raw = build(n, reverse, alternate)
                views = pair(raw, src)
                self.assertEqual(views["baseline"]["draft"], raw)
                expected = deepcopy(raw)
                removed = expected["sections"]["complaints"].pop(0)
                self.assertEqual(views["candidate"]["draft"], expected)
                action, = views["actions"]
                self.assertEqual(action["before"], removed)
                self.assertEqual(action["row_id"], "complaints:0")

    def unchanged(self, src, raw):
        self.assertEqual(prepare_clinical_draft(raw, src, **CONTROL),
                         prepare_clinical_draft(raw, src, **CANDIDATE))

    def test_reject_ambiguous_time_frequency_and_subject(self):
        for text in ("раз в неделю прошлым летом", "три раза в неделю прошлой зимой",
                     "три раза в неделю", "прошлым летом", "в прошлом году прошлым летом",
                     "три раза в неделю прошлым летом и сейчас", "не было",
                     "примерно три раза в неделю прошлым летом",
                     "три раза в неделю прошлым летом, теперь раз в неделю",
                     "в прошлом: три раза в неделю прошлым летом"):
            with self.subTest(text=text):
                src, raw = build()
                raw["sections"]["complaints"][0]["text"] = "Трудности с засыпанием в прошлом: " + text
                self.unchanged(src, raw)

    def test_evidence_and_history_must_be_complete(self):
        for mode in ("partial", "mixed", "current", "unknown", "negative", "speaker", "uncertain",
                     "correction", "relative", "absent", "frequency", "period", "label", "short",
                     "duplicate", "other", "history_quote", "residual"):
            with self.subTest(mode=mode):
                src, raw = build()
                turns = src["segments"]
                target = raw["sections"]["complaints"][0]
                history = raw["sections"]["illness_history"]
                if mode in ("partial", "history_quote"):
                    item = target if mode == "partial" else history[0]
                    item["evidence"][0]["quote"] = "трудно уснуть"
                elif mode == "mixed":
                    target["evidence"].extend(row(src, "a2")["evidence"])
                elif mode == "current":
                    target["evidence"] = row(src, "a2")["evidence"]
                elif mode in ("unknown", "negative"):
                    prefix = "Не помню, были ли " if mode == "unknown" else "Отрицаю "
                    target["text"] = prefix + target["text"].lower()
                elif mode == "speaker":
                    turns[1]["speaker_id"] = "another"
                elif mode == "uncertain":
                    turns[1]["role_confirmed"] = False
                    with self.assertRaises(ValueError):
                        pair(raw, src)
                elif mode == "correction":
                    turns.extend([dict(turns[0], id="q4"),
                                  dict(turns[1], id="a4", text="Ошибся, этого не было.")])
                elif mode == "relative":
                    turns[0]["text"] = "Как засыпала ваша мама прошлым летом?"
                elif mode == "absent":
                    history.pop(0)
                elif mode == "duplicate":
                    history.append(deepcopy(history[0]))
                elif mode == "residual":
                    turns[3]["text"] = "Сейчас легче, но иногда всё ещё трудно уснуть."
                    history[1] = row(src, "a2")
                else:
                    history[0]["text"] = {
                        "frequency": "Два раза в неделю прошлым летом было трудно уснуть.",
                        "period": "Три раза в неделю прошлой зимой было трудно уснуть.",
                        "label": target["text"],
                        "short": "Прошлым летом было трудно уснуть.",
                        "other": "Три раза в неделю прошлым летом было трудно проснуться.",
                    }[mode]
                self.unchanged(src, raw)

    def test_switches(self):
        src, raw = build()
        self.assertEqual(prepare_clinical_draft(raw, src)["draft_result"], raw)
        self.assertEqual(prepare_clinical_draft(raw, src, match_sleep_past_label=True)["draft_result"], raw)
        src["synthetic"] = False
        self.unchanged(src, raw)
