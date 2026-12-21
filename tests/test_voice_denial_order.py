"""Synthetic contrasts between present-tense self-reports and other contexts."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates
from backend.clinical_semantic_extraction import extract_clinical_facts, semantic_check
from tests.test_clinical_record_updates import CLINICIAN, request


def dialogue(reply, question="Вы сейчас слышите голоса?"):
    return dict(id="synthetic-order", synthetic=True, segments=[
        dict(id="q", role="doctor", text=question),
        dict(id="a", role="patient", text=reply),
        dict(id="q2", role="doctor", text="Как часто трудно заснуть?"),
        dict(id="a2", role="patient", text="Каждую ночь не могу долго заснуть."),
    ])


def model(src, placement):
    def row(turn):
        return dict(text=turn["text"], evidence=[dict(segment_id=turn["id"], quote=turn["text"])])
    sections = dict(complaints=[row(src["segments"][3])], illness_history=[], life_history=[])
    if placement:
        sections[placement].append(row(src["segments"][1]))
    return dict(sections=sections, gaps=[])


class VoiceDenialOrderTests(TestCase):
    def test_denial_once_in_illness_history_even_if_missing_or_misplaced(self):
        for text in ("Я не слышу голосов.", "Голосов не слышу.", "Сейчас голосов я не слышу."):
            for placement in ("complaints", "illness_history", None):
                with self.subTest(text=text, placement=placement):
                    src = dialogue(text)
                    raw = model(src, placement)
                    result = prepare_clinical_draft(deepcopy(raw), src)
                    self.assertEqual(raw, result["extraction_result"])
                    self.assertFalse(result["export_ready"])
                    self.assertFalse(result["draft_provenance_errors"])
                    sections = result["draft_result"]["sections"]
                    self.assertEqual(sections["complaints"], raw["sections"]["complaints"][:1])
                    row, = sections["illness_history"]
                    self.assertEqual(row["text"], text)
                    self.assertEqual({e["segment_id"] for e in row["evidence"]}, {"q", "a"})
                    fact, = result["clinical_view"]["active"]
                    self.assertEqual((fact["concept"], fact["subject"], fact["state"]),
                                     ("voices", "patient", "NEGATED"))
                    self.assertEqual(fact["temporal"]["scope"], "CURRENT")
                    self.assertEqual(fact["temporal"]["text"], "Сейчас" if text.startswith("Сейчас") else None)
                    again = prepare_clinical_draft(raw, src, record=result["clinical_record"])
                    self.assertEqual(again["clinical_record"], result["clinical_record"])
                    self.assertEqual(again["draft_result"], result["draft_result"])

    def test_unsupported_context_is_not_a_current_denial(self):
        default = "Голосов я не слышу."
        for question in ("Ваша мать слышит голоса?", "Слышали ли вы голоса раньше?",
                         "Что у вас со слухом?", "Слышите ли вы голоса из соседней комнаты?",
                         "Вы слышите голоса? Часто?"):
            with self.subTest(question=question):
                self.assertFalse(extract_clinical_facts(dialogue(default, question))["facts"])
        for text in ("Голосов я не слышу?", "Кажется, голосов я не слышу.",
                     "Голосов я не слышу из-за шума.", "Раньше голосов я не слышу.",
                     "Цитирую запись. Голосов я не слышу.", default + " Болит голова."):
            with self.subTest(text=text):
                self.assertFalse(extract_clinical_facts(dialogue(text))["facts"])
        for pos, change in ((0, {"role_confirmed": False}), (1, {"role_confirmed": False}),
                            (0, {"kind": "observation"}), (1, {"kind": "observation"}),
                            (1, {"role": "relative"}), (1, {"role": "doctor", "kind": "observation"})):
            with self.subTest(change=change):
                src = dialogue(default)
                src["segments"][pos].update(change)
                self.assertFalse(extract_clinical_facts(src)["facts"])

    def test_source_and_context_needed_on_readback(self):
        batch = extract_clinical_facts(dialogue("Голосов не слышу."))
        fact, = batch["facts"]
        self.assertEqual(semantic_check(fact, batch["source"]), "recognized")
        changed = deepcopy(fact)
        changed["evidence"] = [e for e in fact["evidence"] if e["kind"] == "support"]
        self.assertNotEqual(semantic_check(changed, batch["source"]), "recognized")
        changed = deepcopy(fact)
        changed["state"] = "PRESENT"
        self.assertEqual(semantic_check(changed, batch["source"]), "polarity_mismatch")

    def test_removed_denial_stays_out_on_replay(self):
        src = dialogue("Голосов не слышу.")
        raw = model(src, "complaints")
        first = prepare_clinical_draft(raw, src)
        fact, = first["clinical_view"]["active"]
        old = first["clinical_record"]
        removal = request(old, "REMOVE", target_id=fact["id"], reason="Synthetic decision")
        record = apply_updates(old, removal, authority=CLINICIAN)
        replay = prepare_clinical_draft(raw, src, record=record)
        self.assertEqual(replay["clinical_record"], record)
        self.assertFalse(replay["clinical_view"]["active"])
        self.assertEqual(replay["draft_result"], model(src, None))

    def test_current_positive_stays_in_both_sections(self):
        src = dialogue("Сейчас слышу голоса.")
        result = prepare_clinical_draft(model(src, None), src)
        fact, = result["clinical_view"]["active"]
        self.assertEqual(fact["state"], "PRESENT")
        for key in ("complaints", "illness_history"):
            rows = result["draft_result"]["sections"][key]
            self.assertEqual(sum(r["text"] == src["segments"][1]["text"] for r in rows), 1)
