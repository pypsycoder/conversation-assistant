"""Only automatic, previously unanswered medication questions can leave the live projection."""
import copy
import unittest

from backend.clinical_clarification_view import clarification_cards
from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import apply_updates, empty_record, record_view, register_source
from backend.clinical_semantic_extraction import DEFAULT_CONCEPTS
from backend.clinical_semantics import cite, digest, normalize_source, source_ref
from tests.test_clinical_record_updates import CLINICIAN, request
from tests.test_clinical_unresolved import B, ids, interview
from tests.test_medication_recall import DOSE, FOLLOW, NAME


def dialogue(dose="Дозировку не помню."):
    return interview(("doctor", NAME), ("patient", "Не помню."),
                     ("doctor", DOSE), ("patient", dose),
                     ("doctor", FOLLOW), ("patient", "Я вспомнила, принимаю сертралин."),
                     ("doctor", "Когда болит голова?"), ("patient", "По утрам болит голова."))


def model(source, *groups):
    def row(indices):
        turns = [source["segments"][i] for i in indices]
        return dict(text=" ".join(t["text"] for t in turns),
                    evidence=[dict(segment_id=t["id"], quote=t["text"]) for t in turns])
    return dict(sections=dict(complaints=[], illness_history=[row(g) for g in groups],
                              life_history=[]), gaps=[])


def old_record(source, authority=None):
    """Use a real update and audit trail, with a pre-recognition automatic question."""
    src = normalize_source(source)
    question = src["segments"][4]
    evidence = [cite(src, question["id"], question["text"], kind="context", start=0)]
    rid = "extract-" + digest(dict(source=source_ref(src), concepts=DEFAULT_CONCEPTS))[:32]
    raw = model(source)
    record = prepare_clinical_draft(raw, source, concepts=["medication_use"])["clinical_record"]
    op = request(record, "REQUEST_CLARIFICATION", reason="unanswered_question", evidence=evidence)
    op["request_id"] = rid
    return apply_updates(record, op, source=source, authority=authority)


class ReconcileTests(unittest.TestCase):
    def test_fragment_boundaries_do_not_change_name_or_dose(self):
        for dose in ("Дозировку не помню.", "Не помню.", "12,5 мг утром.", "50 мг вечером."):
            src = dialogue(dose)
            for groups in (((1, 3), (5,)), ((1,), (3,), (5,)), ((1, 3, 5),), ()):
                with self.subTest(dose=dose, groups=groups):
                    raw = model(src, *groups)
                    result = prepare_clinical_draft(raw, src)
                    self.assertEqual(raw, result["extraction_result"])
                    history = result["draft_result"]["sections"]["illness_history"]
                    self.assertEqual(len(history), 2)
                    self.assertEqual(sum("сертралин" in r["text"] for r in history), 1)
                    self.assertEqual(ids(history)[0], ["s0", "s1", "s4", "s5"])
                    self.assertIn("s3", ids(history)[1])
                    self.assertNotIn("s1", ids(history)[1])
                    self.assertIn(dose.rstrip("."), history[1]["text"])
                    self.assertEqual(ids(result["clinical_view"]["unresolved_information"][B]),
                                     [["s2", "s3"]] if "помню" in dose else [])
                    self.assertFalse(result["export_ready"])

    def test_single_name_audit_retains_its_row_shape(self):
        src = interview(("doctor", NAME), ("patient", "Не помню."),
                        ("doctor", FOLLOW), ("patient", "Вспомнила, принимаю пароксетин."))
        result = prepare_clinical_draft(model(src, (3,)), src)
        link, = [a for a in result["normalization_actions"] if a["code"] == "link_recalled_medication"]
        self.assertEqual(link["after"], result["draft_result"]["sections"]["illness_history"][0])

    def test_mixed_symptom_is_preserved_including_time(self):
        src = dialogue()
        for indices in ((1, 3, 7), (3, 7), (1, 7)):
            result = prepare_clinical_draft(model(src, indices, (5,)), src)
            rows = result["draft_result"]["sections"]["illness_history"]
            for text in ("По утрам болит голова.", "Дозировку не помню.", "сертралин", "Не помню"):
                self.assertEqual(sum(text in r["text"] for r in rows), 1)

    def test_do_not_assign_uncertain_or_other_dose(self):
        for dose in ("Возможно, 25 мг.", "Раньше 25 мг.", "Мама принимает 25 мг."):
            src = dialogue(dose)
            result = prepare_clinical_draft(model(src, (1, 3), (5,)), src)
            self.assertIn(["s0", "s1"], ids(result["clinical_view"]["unresolved_information"][B]))
            self.assertFalse(any(c["code"].startswith("link_recalled_medication") for c in result["normalization_actions"]))
        src = dialogue("25 мг.")
        src["segments"][2]["text"] = "Какую дозу второго лекарства вы принимаете?"
        result = prepare_clinical_draft(model(src, (1,), (3,), (5,)), src)
        self.assertIn(["s0", "s1"], ids(result["clinical_view"]["unresolved_information"][B]))

    def test_live_projection_keeps_the_request_in_the_audit(self):
        src = dialogue()
        record = old_record(src)
        frozen = copy.deepcopy(record)
        view = record_view(record)
        cards = clarification_cards(record)
        self.assertEqual(cards, view["clarification_cards"])
        hidden, = cards["superseded_requests"]
        self.assertEqual(hidden, frozen["clarifications"][-1])
        self.assertNotIn(hidden, view["clarifications"])
        self.assertEqual(view["audit"], frozen["events"])
        self.assertEqual(record, frozen)
        self.assertEqual(record_view(record), view)

    def test_same_evidence_from_clinician_stays_open(self):
        src = dialogue()
        record = old_record(src)
        evidence = record["clarifications"][-1]["evidence"]
        manual = request(record, "REQUEST_CLARIFICATION", reason="unanswered_question", evidence=evidence)
        updated = apply_updates(record, manual, source=src, authority=CLINICIAN)
        view = record_view(updated)
        self.assertIn(updated["clarifications"][-1], view["clarifications"])
        self.assertNotIn(record["clarifications"][-1], view["clarifications"])
        # Even with an extractor-shaped request id, clinical authority wins.
        manual_record = old_record(src, authority=CLINICIAN)
        self.assertIn(manual_record["clarifications"][-1], record_view(manual_record)["clarifications"])

    def test_untrusted_or_changed_context_keeps_old_request(self):
        src = dialogue()
        record = old_record(src)
        for edit in (dict(speaker_id="different"), dict(role_confirmed=False)):
            revised = copy.deepcopy(src)
            revised["revision"] = 2
            revised["segments"][5].update(revision=2, **edit)
            changed = register_source(record, revised, expected_revision=record["revision"])
            self.assertIn(record["clarifications"][-1], record_view(changed)["clarifications"])
        altered = copy.deepcopy(record)
        altered["clarifications"][-1]["evidence"][0]["quote"] = "Другой текст"
        self.assertIn(altered["clarifications"][-1], record_view(altered)["clarifications"])

    def test_removal_restores_visibility_without_changing_old_history(self):
        src = dialogue()
        record = old_record(src)
        target = next(f["id"] for f in record_view(record)["active"] if f["concept"] == "medication_use")
        removed = apply_updates(record, request(record, "REMOVE", target_id=target,
                                reason="Synthetic decision"), authority=CLINICIAN)
        self.assertIn(record["clarifications"][-1], record_view(removed)["clarifications"])
        self.assertEqual(record["clarifications"], removed["clarifications"])
