"""Artificial warning probes, independent of the model's actual answers."""
from copy import deepcopy
from itertools import product
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read
from scripts.evaluate_sleep_time_review import INPUT, CONTROL, pair, projections
from tests.test_sleep_course import row


def complaint(src, sid="a1", text="Трудности с засыпанием."):
    return dict(sections=dict(complaints=[dict(row(src, sid), text=text)],
                              illness_history=[row(src, "a1"), row(src, "a2")],
                              life_history=[row(src, "a3")]), gaps=[])


class SleepTimeReviewTests(TestCase):
    def test_past_only_or_current_confirmation(self):
        for case in read(INPUT / "manifest.json")["cases"]:
            self.assertEqual(case["split"], "validation")
            src = read(INPUT / case["source"])
            gold = read(INPUT / case["gold"])
            confirmed = "complaints" in gold["facts"][1]["required_sections"]
            for text, reverse in product(("Трудности с засыпанием.", "Сейчас трудно уснуть.",
                                           "Трудности засыпания"), (True, False)):
                with self.subTest(case=case["id"], text=text, reverse=reverse):
                    value = deepcopy(src)
                    if reverse:
                        turns = value["segments"]
                        turns[:4] = turns[2:4] + turns[:2]
                    raw = complaint(value, text=text)
                    views = pair(raw, value)
                    prior, = views["baseline_warnings"]
                    warning, = views["candidate_warnings"]
                    self.assertEqual(prior["code"], "unverified_complaint_semantics")
                    if confirmed:
                        self.assertEqual(prior, warning)
                    else:
                        detail = warning["time_review"]
                        self.assertEqual(detail["period"], src["segments"][0]["text"].split("засыпали ")[1][:-1])
                        self.assertEqual(detail["segment_id"], "a1")
                        self.assertEqual(detail["quote"], src["segments"][1]["text"])
                    self.assertEqual(views["candidate"]["draft"], raw)
            if confirmed:
                raw = complaint(src, "a2", src["segments"][3]["text"])
                before, after = projections(raw, src)
                self.assertEqual(before, after)

    def test_one_annotation_on_the_correct_draft_row(self):
        src = read(INPUT / "strv01.source.json")
        raw = complaint(src, text="Трудно заснуть два раза в неделю.")
        raw["sections"]["complaints"].insert(0, row(src, "a1"))
        views = pair(raw, src)
        warnings = views["candidate_warnings"]
        self.assertEqual([w["row_id"] for w in warnings if "time_review" in w], ["complaints:1"])
        self.assertEqual(views["baseline"]["draft"], views["candidate"]["draft"])
        self.assertEqual(len(warnings), len(views["baseline_warnings"]))

    def test_abstain_on_ambiguous_evidence_or_context(self):
        for mode in ("partial", "mixed", "extra_claim", "both_periods", "past", "different_frequency",
                     "wrong_turn", "family", "speaker", "uncertain", "conflict", "correction",
                     "question", "negative", "different_symptom", "unknown", "wrong_period"):
            with self.subTest(mode=mode):
                src = read(INPUT / "strv01.source.json")
                raw = complaint(src)
                turns = src["segments"]
                target = raw["sections"]["complaints"][0]
                alternatives = {
                    "extra_claim": "Трудно заснуть после лекарства.",
                    "both_periods": "Трудно заснуть прошлой осенью и сейчас.",
                    "past": "Прошлой осенью были трудности с засыпанием.",
                    "different_frequency": "Трудно заснуть три раза в неделю.",
                    "question": "Трудно заснуть?",
                    "negative": "Трудностей с засыпанием нет.",
                    "different_symptom": "Трудно проснуться.",
                    "unknown": "Не помню, трудно ли заснуть.",
                }
                if mode in alternatives:
                    target["text"] = alternatives[mode]
                elif mode == "partial":
                    target["evidence"][0]["quote"] = "мне было трудно заснуть"
                elif mode == "mixed":
                    target["evidence"].extend(row(src, "a2")["evidence"])
                elif mode == "wrong_turn":
                    target["evidence"] = row(src, "a2")["evidence"]
                elif mode == "family":
                    turns[0]["text"] = "Как засыпала ваша мама прошлой осенью?"
                elif mode == "wrong_period":
                    turns[0]["text"] = "Как вы засыпали прошлой зимой?"
                elif mode == "speaker":
                    turns[1]["speaker_id"] = "other"
                elif mode == "uncertain":
                    turns[1]["role_confirmed"] = False
                    with self.assertRaisesRegex(ValueError, "Invalid source or citations"):
                        projections(raw, src)
                    before, after = [prepare_clinical_draft(raw, src, **CONTROL, review_sleep_time=flag)
                                     for flag in (False, True)]
                    self.assertEqual(before, after)
                    self.assertTrue(after["original_provenance_errors"])
                    self.assertEqual(after["draft_result"]["sections"]["complaints"], [])
                    self.assertIn("complaints:0", [w["row_id"] for w in after["draft_row_reviews"]
                                                   if w["code"] == "hold_unsupported_row"])
                    continue
                else:
                    text = ("Я ошибся, осенью таких трудностей не было." if mode == "correction"
                            else "Сейчас трудно уснуть два раза в неделю.")
                    turns.extend([dict(turns[2], id="q4"), dict(turns[3], id="a4", text=text)])
                before, after = projections(raw, src)
                self.assertEqual(before, after)

    def test_disabled_outside_synthetic_opt_in(self):
        src = read(INPUT / "strv01.source.json")
        raw = complaint(src)
        default = prepare_clinical_draft(raw, src)
        self.assertNotIn("time_review", default["draft_semantic_warnings"][0])
        src["synthetic"] = False
        self.assertEqual(prepare_clinical_draft(raw, src, **CONTROL),
                         prepare_clinical_draft(raw, src, review_sleep_time=True, **CONTROL))
