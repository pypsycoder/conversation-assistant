"""Synthetic tests for the opt-in nightly sleep and denial experiment."""
from copy import deepcopy
from itertools import product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates
from tests.test_clinical_record_updates import CLINICIAN, request


def source(denial="Сейчас голосов я не слышу.", sleep="Каждую ночь мне трудно заснуть.", reverse=False):
    pairs = [("Вы сейчас слышите голоса?", denial), ("Как вы засыпаете?", sleep)]
    return dict(id="synthetic-pair", revision=1, synthetic=True, segments=[
        dict(id=prefix + str(i), role=role, speaker_id=role + "1", text=t)
        for i in ((1, 0) if reverse else (0, 1))
        for prefix, role, t in zip(("q", "a"), ("doctor", "patient"), pairs[i])])


def row(src, *ids):
    texts = {t["id"]: t["text"] for t in src["segments"]}
    return dict(text=" ".join(texts[i] for i in ids),
                evidence=[dict(segment_id=i, quote=texts[i]) for i in ids])


def model(src, reverse=False, history=()):
    mixed = row(src, *(("a1", "a0") if reverse else ("a0", "a1")))
    return dict(sections=dict(complaints=[mixed], illness_history=[row(src, i) for i in history],
                              life_history=[]), gaps=[])


def prepare(raw, src, record=None):
    return prepare_clinical_draft(raw, src, record=record, sleep_course=True)


class SleepCourseTests(TestCase):
    def test_orders_existing_history_and_replay(self):
        for turns, sentences, evidence, known in product(
                (False, True), (False, True), (False, True), ((), ("a0",), ("a1",), ("a0", "a1"))):
            with self.subTest(turns=turns, sentences=sentences, evidence=evidence, known=known):
                src = source(reverse=turns)
                raw = model(src, sentences, known)
                if evidence:
                    raw["sections"]["complaints"][0]["evidence"].reverse()
                frozen = deepcopy(raw)
                before = prepare_clinical_draft(raw, src)
                result = prepare(raw, src)
                self.assertEqual(raw, frozen)
                self.assertEqual(result["extraction_result"], frozen)
                self.assertEqual(result["clinical_record"], before["clinical_record"])
                self.assertFalse(result["export_ready"])
                self.assertTrue(result["requires_clinician_review"])
                self.assertEqual(result["draft_provenance_errors"], [])
                draft = result["draft_result"]["sections"]
                self.assertEqual(draft["complaints"], [row(src, "a1")])
                self.assertCountEqual([r["text"] for r in draft["illness_history"]],
                                      [row(src, i)["text"] for i in ("a0", "a1")])
                self.assertFalse(draft["life_history"])
                again = prepare(raw, src, before["clinical_record"])
                self.assertEqual(again["draft_result"], result["draft_result"])
                self.assertEqual(again["clinical_record"], result["clinical_record"])
                self.assertEqual(prepare(result["draft_result"], src)["draft_result"], result["draft_result"])

    def test_manual_removal_keeps_only_the_sleep_report(self):
        src = source(sleep="Трудно заснуть каждую ночь.")
        raw = model(src)
        before = prepare_clinical_draft(raw, src)
        target, = before["clinical_view"]["active"]
        old = before["clinical_record"]
        removal = request(old, "REMOVE", target_id=target["id"], reason="Synthetic decision")
        record = apply_updates(old, removal, authority=CLINICIAN)
        for _ in range(2):
            result = prepare(raw, src, record)
            self.assertEqual(result["clinical_record"], record)
            self.assertFalse(result["clinical_view"]["active"])
            sections = result["draft_result"]["sections"]
            self.assertEqual(sections["complaints"], [row(src, "a1")])
            self.assertEqual(sections["illness_history"], [row(src, "a1")])

    def test_partial_quote_extra_detail_and_paraphrase_require_review(self):
        src = source()
        for mode in ("partial", "partial_sleep", "extra", "paraphrase"):
            raw = model(src)
            mixed, = raw["sections"]["complaints"]
            if mode.startswith("partial"):
                index = int(mode == "partial_sleep")
                mixed["evidence"][index]["quote"] = mixed["evidence"][index]["quote"].split(" ", 1)[1]
            elif mode == "extra":
                mixed["text"] += " Болела голова."
            else:
                mixed["text"] = "Голоса отрицает, засыпает с трудом каждую ночь."
            self.assert_abstains(raw, src, review=True)

    def assert_abstains(self, raw, src, review=False):
        result = prepare(raw, src)
        baseline = prepare_clinical_draft(raw, src)
        self.assertEqual(result["draft_result"], baseline["draft_result"])
        self.assertEqual(result["clinical_record"], baseline["clinical_record"])
        if review:
            codes = [r["code"] for r in result["draft_row_reviews"]]
            if result["original_provenance_errors"]:
                self.assertEqual(codes, ["hold_unsupported_row"])
                self.assertFalse(result["draft_result"]["sections"]["complaints"])
            else:
                self.assertIn("sleep_scope_requires_review", codes)

    def test_uncertain_speaker_context_and_timing(self):
        for index, change in (
                (3, dict(speaker_id="patient2")), (1, dict(role_confirmed=False)),
                (3, dict(role_confirmed=False)), (3, dict(kind="observation")),
                (2, dict(text="Как раньше засыпала ваша мама?")),
                (0, dict(text="Слышали ли вы голоса раньше?")),
                (2, dict(role_confirmed=False)), (1, dict(text="Сейчас слышу голоса."))):
            src = source()
            src["segments"][index].update(change)
            self.assert_abstains(model(src), src, review=True)
        for text in ("Раньше каждую ночь мне было трудно заснуть.", "Не каждую ночь мне трудно заснуть.",
                     "Каждую ночь мне трудно заснуть?", "Мне легко заснуть каждую ночь.",
                     "Маме трудно заснуть каждую ночь.", "Каждую ночь трудно заснуть. Сейчас стало легче."):
            src = source(sleep=text)
            self.assert_abstains(model(src), src)
        src = source()
        src["synthetic"] = False
        self.assert_abstains(model(src), src)

    def test_other_sleep_turns_and_later_correction(self):
        for question, reply in (("Как спите сейчас?", "Лучше."),
                                ("Вы уверены?", "Нет, я ошибся.")):
            src = source()
            src["segments"].extend([
                dict(id="q2", role="doctor", speaker_id="doctor1", text=question),
                dict(id="a2", role="patient", speaker_id="patient1", text=reply)])
            self.assert_abstains(model(src), src, review=True)

    def test_separate_statement_and_existing_paraphrase(self):
        src = source()
        raw = model(src)
        raw["sections"]["complaints"] = [row(src, "a1")]
        raw["sections"]["complaints"][0]["text"] = "Каждую ночь трудно заснуть."
        draft = prepare(raw, src)["draft_result"]["sections"]
        self.assertIn(row(src, "a1"), draft["illness_history"])
        self.assertEqual(draft["complaints"], raw["sections"]["complaints"])
        raw["sections"]["illness_history"] = [row(src, "a1")]
        raw["sections"]["illness_history"][0]["text"] = "Ежедневные трудности с засыпанием ночью."
        self.assert_abstains(raw, src)
