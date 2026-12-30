"""Only synthetic turns and simulated model labels. No provider calls."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates, empty_record, record_view
from backend.clinical_semantic_extraction import extract_clinical_facts
from backend.clinical_semantic_pipeline import process_dialogue
from backend.nightly_research import read
from scripts.evaluate_answered_turns import A, B, INPUT, EVIDENCE, CANDIDATE, pair, draft_groups
from tests.test_clinical_record_updates import CLINICIAN, request


def source(n):
    return read(INPUT / f"aq{n:02d}.source.json")


def label(src, sid, status=A):
    t = next(t for t in src["segments"] if t["id"] == sid)
    return dict(status=status, topic=t["text"], evidence=[dict(segment_id=sid, quote=t["text"])])


def model(*gaps):
    return dict(sections=dict(complaints=[], illness_history=[], life_history=[]), gaps=list(gaps))


class AnsweredTurnTests(TestCase):
    def test_complete_replies_and_order(self):
        for n in (1, 2):
            for reverse in (False, True):
                src = source(n)
                if reverse:
                    t = src["segments"]
                    t[:] = t[4:] + t[2:4] + t[:2]
                raw = model(*(label(src, q) for q in ("q1", "q2", "q3")))
                views = pair(raw, src)
                self.assertEqual(len(views["baseline"]["draft"]["gaps"]), 3)
                self.assertEqual(views["candidate"]["draft"]["gaps"], [])
                self.assertEqual(len(views["candidate_reviews"]), 3)
                for i, review in enumerate(views["candidate_reviews"], 1):
                    self.assertEqual(review["original_gap"], raw["gaps"][i-1])
                    self.assertEqual(review["evidence"], label(src, f"q{i}")["evidence"]
                                     + label(src, f"a{i}")["evidence"])

    def test_preserve_both_kinds_of_gap_and_current_source(self):
        for n in range(3, 7):
            with self.subTest(case=n):
                src = source(n)
                gold = read(INPUT / f"aq{n:02d}.gold.json")["unresolved"]
                gaps = [label(src, sid, key) for key in (A, B) for sid in gold[key]]
                age = next(t for t in src["segments"] if t["text"] == "Сколько вам лет?")
                raw = model(label(src, age["id"]), *gaps)
                result = pair(raw, src)
                self.assertEqual(result["candidate"]["draft"]["gaps"], gaps)
                for key in (A, B):
                    found = [g["evidence"][-1]["segment_id"] for g in result["candidate"]["groups"][key]]
                    self.assertEqual(found, gold[key])
                if n == 6:
                    self.assertFalse(result["baseline"]["groups"][A])
                    self.assertEqual(result["candidate"]["groups"][A][0]["evidence"][0]["quote"],
                                     src["segments"][2]["text"])

    def test_other_reports_and_ambiguous_evidence_are_preserved(self):
        for mode in ("partial", "mixed", "unknown", "third_party", "speaker", "relative",
                     "correction", "repeat", "uncertain", "period", "unrelated", "not_discussed",
                     "non_synthetic", "contradiction", "multiple_questions", "foreign_period", "other_sleep"):
            with self.subTest(mode=mode):
                src = source(1)
                turns = src["segments"]
                gap = label(src, "q2")
                if mode == "partial":
                    gap["evidence"][0]["quote"] = "засыпаете"
                elif mode == "mixed":
                    gap["evidence"].extend(label(src, "q1")["evidence"])
                elif mode == "unknown":
                    turns[3]["text"] = "Не помню."
                elif mode == "third_party":
                    turns[3]["text"] = "Сейчас маме трудно уснуть раз в неделю."
                elif mode == "speaker":
                    turns[3]["speaker_id"] = "other"
                elif mode == "relative":
                    turns[2]["text"] = "Как ваша мать засыпает сейчас?"
                    gap = label(src, "q2")
                elif mode in ("correction", "repeat", "contradiction"):
                    t = {"correction": "Ошибся, этого не было.", "repeat": turns[3]["text"],
                         "contradiction": "Сейчас мне трудно уснуть три раза в неделю."}[mode]
                    turns.extend([dict(turns[2], id="q4"), dict(turns[3], id="a4", text=t)])
                elif mode == "uncertain":
                    turns[3]["role_confirmed"] = False
                elif mode == "period":
                    turns[3]["text"] = turns[1]["text"]
                elif mode == "unrelated":
                    gap["topic"] = "Возраст"
                elif mode == "other_sleep":
                    gap["topic"] = "Продолжительность сна"
                elif mode == "foreign_period":
                    gap["topic"] = "Засыпание прошлым летом"
                elif mode == "not_discussed":
                    gap["status"] = "not_discussed"
                elif mode == "non_synthetic":
                    src["synthetic"] = False
                elif mode == "multiple_questions":
                    turns[2]["text"] += " Как давно?"
                    gap = label(src, "q2")
                raw = model(gap)
                self.assertEqual(prepare_clinical_draft(raw, src),
                                 prepare_clinical_draft(raw, src, **CANDIDATE))

    def test_no_new_question_when_hours_or_unknown_are_present(self):
        for text in ("Обычно сплю шесть часов.", "Не помню, сколько часов обычно сплю за ночь.",
                     "Сейчас мне трудно уснуть два раза в неделю, но сплю семь часов.",
                     "Мама говорит, что я плохо сплю.", "Сейчас засыпаю легче."):
            with self.subTest(answer=text):
                src = source(6)
                src["segments"][3]["text"] = text
                self.assertEqual(process_dialogue(src), process_dialogue(src, distinguish_sleep_duration=True))

    def test_confirmed_record_stays_under_manual_control(self):
        src = source(6)
        fact, = extract_clinical_facts(src, concepts=["drug_allergy"])["facts"]
        fact["review_status"] = "CONFIRMED"
        rec = apply_updates(empty_record(), request(empty_record(), "SET", fact=fact),
                            source=src, authority=CLINICIAN)
        saved = deepcopy(rec)
        raw = model(label(src, "q1"))
        self.assertEqual(record_view(rec), record_view(rec, distinguish_sleep_duration=True))
        self.assertEqual(prepare_clinical_draft(raw, src, record=rec),
                         prepare_clinical_draft(raw, src, record=rec, **CANDIDATE))
        self.assertEqual(rec, saved)

    def test_archived_scope_review_is_auditable(self):
        src = read(INPUT.parent / "sleep-past-label-v1/spl05.source.json")
        raw = read(EVIDENCE.parent / "sleep-past-label-2026-12-29/spl05.response.json")["parsed"]
        views = pair(raw, src)
        self.assertEqual(len(draft_groups(views["baseline"]["draft"])[A]), 3)
        self.assertFalse(draft_groups(views["candidate"]["draft"])[A])
        self.assertEqual(views["candidate"]["draft"]["gaps"], raw["gaps"][:1])
        moved = [r for r in views["candidate_reviews"] if "original_gap" in r]
        self.assertEqual([r["original_gap"] for r in moved], raw["gaps"][1:])
