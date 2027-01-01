"""Synthetic omissions and explicit counterexamples, no live API."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates, empty_record
from backend.clinical_semantic_extraction import extract_clinical_facts
from backend.nightly_research import read
from scripts.evaluate_allergy_unknown import INPUT, EVIDENCE, FLAG, pair
from tests.test_answered_turns import A, B, model, label
from tests.test_clinical_record_updates import CLINICIAN, request


def source(n):
    return read(INPUT / f"alg{n:02d}.source.json")


class AllergyUnknownTests(TestCase):
    def test_artificial_omissions(self):
        for n in range(1, 7):
            with self.subTest(case=n):
                src = source(n)
                gold = read(INPUT / f"alg{n:02d}.gold.json")["unresolved"]
                raw = model(*(label(src, q) for q in gold[A]))
                result = pair(raw, src)
                new = result["candidate"]["draft"]["gaps"]
                self.assertEqual([g for g in new if g["status"] == A], raw["gaps"])
                self.assertEqual([g["evidence"][0]["segment_id"] for g in new if g["status"] == B], gold[B])
                if n <= 3:
                    added, = result["additions"]
                    self.assertEqual(new[-1], added["after"])
                    self.assertEqual(new[-1]["evidence"], label(src, "a3")["evidence"]
                                     + label(src, "q3")["evidence"])
                    self.assertEqual(new[-1]["topic"], "Аллергия на " + src["segments"][-1]["text"].split()[-1][:-1])
                else:
                    self.assertEqual(result["baseline"], result["candidate"])

    def test_no_duplicate_or_unverified_topic(self):
        src = source(1)
        for sid, status in (("a3", B), ("q3", A), ("q3", "not_discussed"), ("a1", B)):
            gap = label(src, sid, status)
            raw = model(gap)
            self.assertEqual(prepare_clinical_draft(raw, src), prepare_clinical_draft(raw, src, **FLAG))
        gap = dict(label(src, "a2", B), topic="Аллергия на пенициллин")
        self.assertFalse(pair(model(gap), src)["additions"])

    def test_change_of_subject_later_answers_and_non_synthetic_are_protected(self):
        for mode in ("different_drug", "relative", "mixed", "unknown_role", "earlier", "later",
                     "other_speaker", "non_synthetic", "negation", "uncited", "correction"):
            with self.subTest(mode=mode):
                src = source(1)
                turns = src["segments"]
                q, a = turns[-2:]
                if mode == "different_drug":
                    q["text"] = "Есть ли аллергия на лидокаин?"
                if mode == "relative":
                    q["text"] = "Есть ли у мамы аллергия на пенициллин?"
                if mode == "mixed":
                    a["text"] += " Можно открыть окно?"
                if mode == "unknown_role":
                    a["role_confirmed"] = False
                if mode == "earlier":
                    turns[0]["text"] = q["text"]
                    turns[1]["text"] = "Аллергии на пенициллин нет."
                if mode == "later":
                    turns.extend([dict(q, id="q4"), dict(a, id="a4", text="Вспомнил, аллергии на пенициллин нет.")])
                if mode == "other_speaker":
                    a["speaker_id"] = "other"
                if mode == "non_synthetic":
                    src["synthetic"] = False
                if mode == "negation":
                    a["text"] = "Аллергии на пенициллин нет."
                if mode == "uncited":
                    a["text"] = "Не знаю."
                if mode == "correction":
                    a["text"] = "Уточню, не знаю, есть ли аллергия на пенициллин."
                self.assertEqual(prepare_clinical_draft(model(), src),
                                 prepare_clinical_draft(model(), src, **FLAG))

    def test_preserve_manual_decisions_and_correction_history(self):
        src = source(1)
        fact, = extract_clinical_facts(src, concepts=["drug_allergy"])["facts"]
        fact["review_status"] = "CONFIRMED"
        rec = apply_updates(empty_record(), request(empty_record(), "SET", fact=fact),
                            source=src, authority=CLINICIAN)
        saved = deepcopy(rec)
        self.assertEqual(prepare_clinical_draft(model(), src, record=rec),
                         prepare_clinical_draft(model(), src, record=rec, **FLAG))
        self.assertEqual(rec, saved)
        result = prepare_clinical_draft(model(), source(6), **FLAG)
        old, new = result["clinical_record"]["facts"]
        self.assertEqual([old["state"], new["state"], new["corrected_state"]],
                         ["UNKNOWN", "CORRECTED", "NEGATED"])
        self.assertEqual(new["supersedes_fact_id"], old["id"])
        self.assertFalse(result["clinical_view"]["unresolved_information"][B])
        self.assertFalse(result["draft_result"]["gaps"])

    def test_archived_gaps_are_additive_only(self):
        for folder, run, cid, sid in (("patient-requests-v1", "patient-requests-2026-12-31", "prq03", "a3"),
                                      ("unresolved-followup-v1", "ultra-ub-2026-12-18", "ub06", "a4")):
            src = read(INPUT.parent / folder / (cid + ".source.json"))
            raw = read(EVIDENCE.parent / run / (cid + ".response.json"))["parsed"]
            outputs = pair(raw, src)
            added, = outputs["additions"]
            self.assertEqual(added["after"]["evidence"][0]["segment_id"], sid)
            self.assertEqual(outputs["candidate"]["draft"]["gaps"][:-1], raw["gaps"])
