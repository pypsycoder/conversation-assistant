"""Synthetic routing probes. No model calls, no final set."""
from copy import deepcopy
from itertools import product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates
from tests.test_clinical_record_updates import CLINICIAN, request
from tests.test_sleep_course import row, source


def interview(now="Теперь жалоб на засыпание нет."):
    src = source("Прошлой весной каждую ночь мне было трудно уснуть.", now)
    src["segments"][0]["text"] = "Как вы засыпали прошлой весной?"
    src["segments"][2]["text"] = "Как вы засыпаете теперь?"
    return src


def example(src, known=("a0", "a1")):
    return dict(sections=dict(complaints=[row(src, "a0"), row(src, "a1")],
                              illness_history=[row(src, sid) for sid in known],
                              life_history=[]), gaps=[])


def routed(raw, src, record=None):
    return prepare_clinical_draft(raw, src, record=record, route_sleep_duplicates=True)


class SleepRoutingTests(TestCase):
    def test_only_covered_rows_removed_both_orders_without_inference(self):
        for now, known, reverse in product(
                ("Теперь жалоб на засыпание нет.", "Теперь засыпаю легче.",
                 "Сейчас я засыпаю легко.", "Теперь мне трудно уснуть раз в неделю."),
                ((), ("a0",), ("a1",), ("a0", "a1")), (True, False)):
            with self.subTest(now=now, known=known, reverse=reverse):
                src = interview(now)
                raw = example(src, known)
                if reverse:
                    raw["sections"]["complaints"].reverse()
                frozen = deepcopy(raw)
                original = prepare_clinical_draft(raw, src)
                self.assertEqual(original["draft_result"], raw)
                expected = deepcopy(raw)
                keep = expected["sections"]["complaints"]
                if "a0" in known:
                    keep.remove(row(src, "a0"))
                if "a1" in known and "жалоб" in now:
                    keep.remove(row(src, "a1"))
                result = routed(raw, src)
                self.assertEqual(result["draft_result"], expected)
                self.assertEqual(raw, frozen)
                self.assertEqual(result["extraction_result"], frozen)
                self.assertFalse(result["export_ready"])
                self.assertTrue(result["requires_clinician_review"])
                self.assertEqual(result["clinical_record"], original["clinical_record"])
                self.assertEqual(result["draft_provenance_errors"], [])
                actions = result["normalization_actions"]
                self.assertEqual(len(actions), 2 - len(keep))
                for action in actions:
                    self.assertEqual(action["code"], "retain_sleep_in_history_only")
                    pos = int(action["row_id"].split(":")[1])
                    self.assertEqual(action["before"], raw["sections"]["complaints"][pos])
                self.assertEqual(routed(expected, src)["draft_result"], expected)
                self.assertEqual(routed(raw, src, original["clinical_record"])["draft_result"], expected)

    def test_mixed_row_wrong_time_or_citation_cannot_justify_removal(self):
        for mode in ("mixed", "mixed_history", "period", "partial", "extra", "frequency", "wrong_id"):
            with self.subTest(mode=mode):
                src = interview("Теперь трудно заснуть два раза в неделю.")
                raw = example(src)
                history = raw["sections"]["illness_history"][0]
                if mode == "mixed":
                    raw["sections"]["complaints"] = [row(src, "a0", "a1")]
                elif mode == "mixed_history":
                    raw["sections"]["illness_history"] = [row(src, "a0", "a1")]
                elif mode == "period":
                    history["text"] = history["text"].replace("весной", "зимой")
                elif mode == "partial":
                    history["evidence"][0]["quote"] = "трудно уснуть."
                elif mode == "extra":
                    raw["sections"]["complaints"][0]["text"] += " И сейчас тоже."
                elif mode == "frequency":
                    history["text"] = history["text"].replace("каждую ночь", "раз в неделю")
                else:
                    history["evidence"] = row(src, "a1")["evidence"]
                self.assertEqual(routed(raw, src), prepare_clinical_draft(raw, src))

    def test_abstain_on_ambiguous_context(self):
        for mode in ("doctor", "answer", "family", "speaker", "correction", "conflict", "disabled"):
            with self.subTest(mode=mode):
                src = interview()
                turns = src["segments"]
                if mode == "disabled":
                    src["synthetic"] = False
                elif mode == "speaker":
                    turns[3]["speaker_id"] = "patient2"
                elif mode in ("doctor", "answer"):
                    turns[int(mode == "answer")]["role_confirmed"] = False
                elif mode == "family":
                    turns[0]["text"] = "Как засыпала ваша мама прошлой весной?"
                elif mode == "correction":
                    turns[3]["text"] = "Я ошибся, сейчас засыпаю легко."
                else:
                    turns.extend([dict(turns[2], id="q2"),
                                  dict(turns[3], id="a2", text="Теперь трудно заснуть раз в неделю.")])
                raw = example(src)
                self.assertEqual(routed(raw, src), prepare_clinical_draft(raw, src))

    def test_never_restore_a_removed_fact_or_change_the_journal(self):
        src = interview()
        src["segments"].extend([dict(src["segments"][0], id="q2", text="Вы слышите голоса?"),
                                dict(src["segments"][1], id="a2", text="Сейчас голосов я не слышу.")])
        raw = example(src)
        raw["sections"]["illness_history"].append(row(src, "a2"))
        before = prepare_clinical_draft(raw, src)
        target, = before["clinical_view"]["active"]
        old = before["clinical_record"]
        removal = request(old, "REMOVE", target_id=target["id"], reason="Synthetic decision")
        record = apply_updates(old, removal, authority=CLINICIAN)
        expected = deepcopy(record)
        after = routed(raw, src, record)
        self.assertEqual(after, prepare_clinical_draft(raw, src, record=record))
        self.assertEqual(after["clinical_record"], expected)
        self.assertFalse(after["clinical_view"]["active"])
        self.assertNotIn(row(src, "a2"), after["draft_result"]["sections"]["illness_history"])
