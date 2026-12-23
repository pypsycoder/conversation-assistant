"""Synthetic contrasts for separate, already covered sleep reports."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from tests.test_sleep_course import model, source


def fixture():
    texts = ("Как часто вам трудно заснуть?", "Мне трудно заснуть каждую ночь.",
             "Как давно вам трудно заснуть?", "Не помню.")
    src = dict(id="synthetic-covered", revision=1, synthetic=True, segments=[
        dict(id=f"s{i}", role="doctor" if i % 2 == 0 else "patient", text=t)
        for i, t in enumerate(texts)])

    def item(i, text):
        return dict(text=text, evidence=[dict(segment_id=f"s{i}", quote=texts[i])])

    raw = dict(sections=dict(complaints=[item(1, "Трудно заснуть каждую ночь.")],
                             illness_history=[item(1, "Трудности с засыпанием отмечаются каждую ночь."),
                                              item(3, "Не помнит, как давно трудно заснуть.")],
                             life_history=[]), gaps=[])
    return src, raw


def compare(src, raw):
    frozen = deepcopy(raw)
    before = prepare_clinical_draft(raw, src, sleep_course=True)
    after = prepare_clinical_draft(raw, src, sleep_course=True, skip_covered_sleep=True)
    if raw != frozen or before["draft_result"] != after["draft_result"]:
        raise AssertionError("Changed original or prepared text")
    return before, after


class SleepCoverageTests(TestCase):
    def test_only_experimental_warning_changes(self):
        src, raw = fixture()
        before, after = compare(src, raw)
        self.assertEqual([r["code"] for r in before["draft_row_reviews"]], ["sleep_scope_requires_review"])
        self.assertEqual(after["draft_row_reviews"], [])
        self.assertEqual(dict(before, draft_row_reviews=[]), after)
        self.assertFalse(after["export_ready"])
        old = deepcopy(before["clinical_record"])
        repeat = prepare_clinical_draft(raw, src, record=old, sleep_course=True, skip_covered_sleep=True)
        self.assertEqual(repeat["clinical_record"], old)
        self.assertEqual(repeat["draft_result"], after["draft_result"])
        self.assertFalse(repeat["draft_row_reviews"])
        self.assertEqual(prepare_clinical_draft(raw, src),
                         prepare_clinical_draft(raw, src, skip_covered_sleep=True))

    def test_incomplete_or_conflicting_history_stays_flagged(self):
        for text in ("Трудно заснуть.", "В прошлом году каждую ночь трудно заснуть.",
                     "Каждую ночь легко заснуть.", "Маме трудно заснуть каждую ночь.",
                     "Каждую ночь трудно заснуть. Днём лучше."):
            src, raw = fixture()
            raw["sections"]["illness_history"][0]["text"] = text
            self.assert_flagged(src, raw)
        for key in ("complaints", "illness_history"):
            src, raw = fixture()
            raw["sections"][key][0]["evidence"][0]["quote"] = "трудно заснуть"
            self.assert_flagged(src, raw)
        src, raw = fixture()
        raw["sections"]["illness_history"][1]["text"] = "Не знает, как давно трудно заснуть."
        self.assert_flagged(src, raw)
        src, raw = fixture()
        raw["sections"]["illness_history"].pop(0)
        self.assert_flagged(src, raw)

    def test_other_speaker_or_revision_stays_flagged(self):
        for index, change in ((3, dict(speaker_id="other")), (2, dict(role_confirmed=False)),
                              (2, dict(kind="observation")), (2, dict(text="Как раньше вы спали?"))):
            src, raw = fixture()
            src["segments"][index].update(change)
            if "text" in change:
                before, after = compare(src, raw)
                self.assertFalse(before["draft_row_reviews"])
                self.assertTrue(after["draft_row_reviews"])
            else:
                self.assert_flagged(src, raw)
        for correction in ("Я ошибся.", "Нет, сейчас засыпаю легко."):
            src, raw = fixture()
            src["segments"].extend([dict(id="s4", role="doctor", text="Вы уверены?"),
                                    dict(id="s5", role="patient", text=correction)])
            self.assert_flagged(src, raw)

    def assert_flagged(self, src, raw):
        before, after = compare(src, raw)
        self.assertEqual(before, after)
        self.assertIn("sleep_scope_requires_review", [r["code"] for r in after["draft_row_reviews"]])

    def test_mixed_complaint_still_requires_split(self):
        src = source()
        raw = model(src, history=("a1",))
        before, after = compare(src, raw)
        self.assertEqual(before, after)
        self.assertIn("split_sleep_complaint", [a["code"] for a in after["normalization_actions"]])
