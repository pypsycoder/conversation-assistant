"""Synthetic interviews for the two groups in the review preview."""
import contextlib
import copy
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import UpdateAuthority, apply_updates, record_view
from backend.clinical_semantic_cli import main
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantics import cite, normalize_source
from backend.clinical_unresolved import format_unresolved
from scripts.verify_project_regressions import ACCEPTANCE, SAFETY, reviewed_inputs


A = "question_without_answer"
B = "patient_does_not_know"
EMPTY = {A: [], B: []}


def interview(*turns):
    return dict(id="synthetic", synthetic=True, segments=[
        dict(id=f"s{i}", role=role, text=text) for i, (role, text) in enumerate(turns)])


def groups(source):
    return process_dialogue(source)["view"]["unresolved_information"]


def ids(entries):
    return [[e["segment_id"] for e in row["evidence"]] for row in entries]


class UnresolvedTests(unittest.TestCase):
    def test_silence_unknown_and_unanswered_at_end_are_distinct(self):
        src = interview(("doctor", "Когда начались трудности?"), ("patient", "[молчание]"),
                        ("doctor", "Как назывался препарат?"), ("patient", "Не помню."),
                        ("doctor", "Как вы сейчас спите?"))
        result = groups(src)
        self.assertEqual(set(result), {A, B})
        self.assertEqual(ids(result[A]), [["s0"], ["s4"]])
        self.assertEqual(ids(result[B]), [["s2", "s3"]])
        for rows in result.values():
            for row in rows:
                for e in row["evidence"]:
                    kind = "context" if e["speaker_role"] == "doctor" else "support"
                    self.assertEqual(e, cite(normalize_source(src), e["segment_id"], e["quote"], kind=kind))

    def test_short_known_or_negative_answers_are_not_gaps(self):
        for question, reply in [("Какова доза?", "25 мг."), ("Вы работаете?", "Да."),
                                ("Были ли панические атаки?", "Нет."),
                                ("Как вы спите?", "Хорошо.")]:
            with self.subTest(reply=reply):
                self.assertEqual(groups(interview(("doctor", question), ("patient", reply))), EMPTY)

    def test_patient_unknown_can_be_volunteered_without_inventing_a_question(self):
        for reply in ("Дозу не помню.", "Не могу вспомнить название.",
                      "Мне неизвестно, лечился ли отец.", "Причину головной боли не знаю."):
            with self.subTest(reply=reply):
                result = groups(interview(("patient", reply)))
                self.assertEqual(ids(result[B]), [["s0"]])
                self.assertFalse(result[A])

    def test_repeated_question_after_pause_received_an_answer(self):
        q = ("doctor", "Как долго вы спите?")
        self.assertEqual(groups(interview(q, ("patient", "…"), q, ("patient", "Семь часов."))), EMPTY)

    def test_recall_requires_same_question(self):
        q = ("doctor", "Как называется препарат?")
        reply = ("patient", "Не помню.")
        self.assertEqual(groups(interview(q, reply, q, ("patient", "Вспомнил, это флуоксетин."))), EMPTY)
        other = interview(q, reply, ("doctor", "Какова доза?"), ("patient", "Вспомнил, 20 мг."))
        self.assertEqual(ids(groups(other)[B]), [["s0", "s1"]])

    def test_no_inferred_role_or_observation(self):
        for role, extra in [("relative", {}), ("unknown", {}), ("patient", {"role_confirmed": False})]:
            src = interview(("doctor", "Какая была доза?"), (role, "Не помню."))
            src["segments"][1].update(extra)
            self.assertEqual(groups(src), EMPTY)
        for extra in ({"role_confirmed": False}, {"kind": "observation"}):
            src = interview(("doctor", "Были ли приступы?"))
            src["segments"][0].update(extra)
            self.assertEqual(groups(src), EMPTY)

    def test_quoted_hypothetical_and_historical_ignorance_not_current(self):
        for role, text in [("doctor", "В анкете написано «Как вы спите?»"),
                           ("patient", "Мама сказала, что не помнит."),
                           ("patient", "В выписке написано: не знаю."),
                           ("patient", "Он сказал: «Я не помню»."),
                           ("patient", "Если не знаю, я уточняю."),
                           ("patient", "Не помню?"), ("patient", "Раньше не знал, теперь знаю."),
                           ("patient", "Не помню, хотя нет, вспомнил, 25 мг.")]:
            with self.subTest(text=text):
                self.assertEqual(groups(interview((role, text))), EMPTY)

    def test_latest_revision_replaces_open_question_and_replay_is_stable(self):
        src = interview(("doctor", "Как называется препарат?"))
        earlier = process_dialogue(src)
        self.assertEqual(ids(earlier["view"]["unresolved_information"][A]), [["s0"]])
        updated = copy.deepcopy(src)
        updated["revision"] = 2
        updated["segments"].append(dict(id="s1", role="patient", text="Не знаю."))
        second = process_dialogue(updated, record=earlier["record"])
        result = second["view"]["unresolved_information"]
        self.assertFalse(result[A])
        self.assertEqual(ids(result[B]), [["s0", "s1"]])
        self.assertEqual(result[B][0]["evidence"][0]["source_revision"], 2)
        replay = process_dialogue(updated, record=second["record"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["view"]["unresolved_information"], result)
        self.assertEqual(replay["record"], second["record"])

    def test_correction_and_authorized_removal_do_not_reopen_unknown(self):
        q = ("doctor", "Были ли у вас панические атаки?")
        reply = ("patient", "Не помню, были ли панические атаки.")
        corrected = interview(q, reply, q, ("patient", "Нет, я ошибся, панических атак никогда не было."))
        self.assertEqual(groups(corrected), EMPTY)
        record = process_dialogue(interview(q, reply))["record"]
        fact = record["facts"][0]
        self.assertEqual(fact["state"], "UNKNOWN")
        req = dict(request_id="remove", expected_revision=record["revision"],
                   operations=[dict(operation="REMOVE", target_id=fact["id"], reason="synthetic test")])
        updated = apply_updates(record, req, authority=UpdateAuthority("reviewer", "clinician", True, True))
        view = record_view(updated)
        self.assertEqual(view["unresolved_information"], EMPTY)
        self.assertEqual(view["history"], record["facts"])

    def test_false_gaps_from_model_do_not_enter_preview(self):
        raw, src = next((raw, src) for raw, src in reviewed_inputs(ACCEPTANCE)
                        if src["id"] == "fresh-draft-nf04")
        original = copy.deepcopy(raw)
        self.assertEqual(len(raw["gaps"]), 3)
        result = prepare_clinical_draft(raw, src)
        self.assertEqual(result["clinical_view"]["unresolved_information"], EMPTY)
        self.assertEqual(result["extraction_result"], original)
        self.assertEqual(raw, original)
        self.assertEqual([len(result["draft_result"]["sections"][k])
                          for k in ("complaints", "illness_history", "life_history")], [0, 3, 1])

    def test_omissions_and_bad_model_statuses(self):
        for raw, src in reviewed_inputs(SAFETY):
            expected = {"t04": [], "t08": [["q2", "a2"]], "t09": [["q1", "a1"], ["q2", "a2"]], "k05": []}
            if src["id"] in expected:
                with self.subTest(source=src["id"]):
                    result = prepare_clinical_draft(raw, src)["clinical_view"]["unresolved_information"]
                    self.assertFalse(result[A])
                    self.assertEqual(ids(result[B]), expected[src["id"]])

    def test_cli_prints_both_groups_and_keeps_json(self):
        src = interview(("doctor", "Как называется препарат?"), ("patient", "Не помню."),
                        ("doctor", "Какова доза?"))
        with tempfile.TemporaryDirectory() as folder:
            path, output = Path(folder) / "source.json", Path(folder) / "result.json"
            path.write_text(json.dumps(src), encoding="utf-8")
            args = ["cli", "extract", "--source", str(path), "--output", str(output), "--show-unresolved"]
            with patch("sys.argv", args), contextlib.redirect_stdout(io.StringIO()) as console:
                self.assertEqual(main(), 0)
            result = json.loads(output.read_text(encoding="utf-8"))["view"]["unresolved_information"]
            text = console.getvalue()
            self.assertIn("А. Вопросы врача без ответа\n• Какова доза?", text)
            self.assertIn("Б. Пациент не знает или не помнит\n• Как называется препарат? — Не помню.", text)
            self.assertNotIn("not_discussed", text)
            self.assertNotIn("препарат", format_unresolved(result, "other-visit", 1))
