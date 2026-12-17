"""Cross-turn, cross-revision and draft safety on synthetic text only."""
import copy
import unittest

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import (
    UpdateAuthority, apply_updates, empty_record, record_view, register_source,
)
from backend.clinical_semantic_pipeline import process_dialogue, attach_to_three_sections
from backend.clinical_semantics import ClinicalContractError, cite, make_fact, normalize_source
from backend.three_sections import link_sources, provenance_errors


def dialogue(answer, question="Что хотите сообщить?"):
    return dict(id="synthetic", revision=1, synthetic=True, segments=[
        dict(id="q", role="doctor", text=question),
        dict(id="a", role="patient", text=answer),
    ])


def narrative(quote, section="complaints", text=None):
    rows = dict(complaints=[], illness_history=[], life_history=[])
    rows[section].append(dict(text=text or quote, evidence=[dict(segment_id="a", quote=quote)]))
    return dict(sections=rows, gaps=[])


def voices(source, record=None):
    return process_dialogue(source, record=record, concepts=["voices"])


class SourceBoundaries(unittest.TestCase):
    def test_short_answer_requires_direct_question_about_the_state(self):
        for question in ("Помните ли вы, были ли мысли о самоубийстве?",
                         "Вы уверены, что слышите голоса?", "Вас спрашивали про голоса?",
                         "У вас есть голоса или шум в ушах?", "Вы читали про голоса?",
                         "У вас были голоса раньше или есть сейчас?"):
            with self.subTest(question=question):
                src = dialogue("Да.", question)
                result = process_dialogue(src, concepts=["voices", "suicidal_thoughts"])
                self.assertEqual(result["view"]["active"], [])
                self.assertTrue(result["view"]["clarifications"])

    def test_doctor_context_must_be_confirmed_and_immediately_preceding(self):
        for role in ("unconfirmed", "doctor", "unknown"):
            with self.subTest(role=role):
                src = dialogue("Да.", "Слышите ли вы голоса?")
                if role == "unconfirmed":
                    src["segments"][0]["role_confirmed"] = False
                else:
                    src["segments"].insert(1, dict(id="middle", role=role, text="Поговорим о работе."))
                self.assertEqual(voices(src)["record"]["facts"], [])

    def test_registry_cannot_be_overruled_by_segment_confidence(self):
        src = dialogue("Голоса есть.")
        src["speakers"] = [dict(id="patient", role="patient", role_confirmed=False)]
        src["segments"][-1]["role_confirmed"] = True
        with self.assertRaises(ClinicalContractError):
            normalize_source(src)

    def test_registry_roles_work_for_untimed_narrative(self):
        src = dialogue("Голоса есть.")
        src["speakers"] = [dict(id="p", role="patient", role_confirmed=True)]
        src["segments"][-1].pop("role")
        src["segments"][-1]["speaker_id"] = "p"
        out = link_sources(narrative("Голоса есть."), src)
        self.assertEqual(out["result"]["sections"]["complaints"][0]["evidence"][0]["role"], "patient")

    def test_unconfirmed_role_cannot_support_a_narrative(self):
        src = dialogue("Голоса есть.")
        src["segments"][-1]["role_confirmed"] = False
        raw = narrative("Голоса есть.")
        self.assertTrue(provenance_errors(raw, src))
        self.assertEqual(prepare_clinical_draft(raw, src)["draft_result"]["sections"]["complaints"], [])

    def test_short_answer_distinguishes_changed_question_and_keeps_history(self):
        src = dialogue("Да.", "Были ли у вас голоса?")
        old = voices(src)["record"]
        src["revision"] = 2
        src["segments"][0].update(text="Есть ли у вас сейчас голоса?", revision=2)
        new = voices(src, old)
        self.assertEqual(len(new["view"]["history"]), 2)
        self.assertEqual([f["temporal"]["scope"] for f in new["view"]["active"]], ["CURRENT"])
        self.assertEqual(new["record"]["facts"][0], old["facts"][0])
        self.assertEqual(voices(src, new["record"])["record"], new["record"])

    def test_inserting_a_turn_breaks_an_old_context_link(self):
        src = dialogue("Да.", "Слышите ли вы голоса?")
        old = voices(src)["record"]
        src["revision"] = 2
        src["segments"].insert(1, dict(id="q2", role="doctor", text="Вы работаете?"))
        new = register_source(old, src, expected_revision=old["revision"])
        self.assertFalse(record_view(new)["active"])
        self.assertEqual(new["facts"], old["facts"])

    def test_same_segment_ids_in_distinct_dialogues_are_independent(self):
        first = dialogue("Голоса есть.")
        second = dict(first, id="second")
        old = voices(first)["record"]
        new = voices(second, old)["record"]
        self.assertEqual([f["source"]["id"] for f in new["facts"]], ["synthetic", "second"])
        self.assertEqual(voices(second, new)["record"], new)

    def test_other_dialogue_cannot_auto_correct_by_reusing_the_patient_label(self):
        src = dialogue("Принимаю сертралин 100 мг.")
        old = process_dialogue(src, concepts=["medication_use"])["record"]
        other = dict(dialogue("Я ошибся с дозой, принимаю сертралин 50 мг."), id="another")
        out = process_dialogue(other, concepts=["medication_use"], record=old)
        self.assertEqual(out["record"]["facts"], old["facts"])
        self.assertTrue(out["view"]["clarifications"])
        proposal = out["extraction"]["facts"][0]
        self.assertIsNone(proposal["supersedes_fact_id"])
        target = old["facts"][0]["id"]
        proposal["supersedes_fact_id"] = target
        op = dict(operation="CORRECT", fact=proposal, target_id=target, reason="untrusted cross-source target")
        with self.assertRaisesRegex(ClinicalContractError, "correction_source"):
            apply_updates(old, dict(request_id="cross-source", expected_revision=1, operations=[op]), source=other)

    def test_old_warning_cannot_certify_identical_words_in_another_source(self):
        first = dialogue("Голоса есть.")
        old = voices(first)["record"]
        other = dict(first, id="unconfirmed")
        other["segments"] = copy.deepcopy(first["segments"])
        other["segments"][-1]["text"] = "Цитирую выписку. Голоса есть."
        result = attach_to_three_sections(narrative("Голоса есть."), other, record=old, concepts=["voices"])
        self.assertIn("unverified_complaint_semantics", {w["code"] for w in result["semantic_warnings"]})

    def test_cropped_negation_cannot_activate_a_drug(self):
        source = normalize_source(dialogue("Не принимаю сертралин."))
        quote = "принимаю сертралин."
        fact = make_fact(source, concept="medication_use", domain="medication", text=quote,
                         state="PRESENT", temporal_scope="CURRENT", qualifier="сертралин",
                         evidence=[cite(source, "a", quote)])
        request = dict(request_id="partial", expected_revision=0, operations=[dict(operation="SET", fact=fact)])
        record = apply_updates(empty_record(), request, source=source)
        self.assertFalse(record_view(record)["active"])
        self.assertIn(fact["id"], record["pending_fact_ids"])

    def test_masculine_past_question_keeps_past(self):
        result = process_dialogue(dialogue("Нет.", "Был ли у вас план самоубийства?"), concepts=["suicidal_plan"])
        self.assertEqual(result["view"]["active"][0]["temporal"]["scope"], "PAST")

    def test_short_answer_does_not_consume_a_later_sentence(self):
        src = dialogue("Голосов нет. Да.", "Слышите ли вы голоса?")
        self.assertEqual([f["state"] for f in voices(src)["view"]["active"]], ["NEGATED"])


class DraftHolds(unittest.TestCase):
    def test_allergy_predicate_is_not_a_second_word_of_the_drug(self):
        for ending, state, scope in (("отрицается", "NEGATED", "CURRENT"),
                                     ("была", "PRESENT", "PAST")):
            with self.subTest(ending=ending):
                src = dialogue("Аллергия на пенициллин " + ending + ".")
                out = process_dialogue(src, concepts=["drug_allergy"])
                fact, = out["view"]["active"]
                self.assertEqual((fact["state"], fact["temporal"]["scope"], fact["qualifier"]),
                                 (state, scope, "пенициллин"))

    def test_uncertain_allergy_predicates_are_held_for_review(self):
        for ending in ("исключена", "сомнительна", "возможна", "маловероятна", "не исключена"):
            with self.subTest(ending=ending):
                quote = "Аллергия на цефазолин " + ending + "."
                src = dialogue(quote)
                out = prepare_clinical_draft(narrative(quote, "life_history", "Аллергия на цефазолин."), src)
                self.assertFalse(out["clinical_view"]["active"])
                self.assertTrue(out["clinical_view"]["clarifications"])
                self.assertFalse(out["draft_result"]["sections"]["life_history"])

    def test_mixed_quote_preserves_unparsed_second_sentence(self):
        text = "Голосов нет. Несколько дней трудно спать."
        src = dialogue(text)
        raw = narrative(text, "illness_history")
        out = prepare_clinical_draft(raw, src)
        rows = out["draft_result"]["sections"]
        self.assertEqual([x["text"] for x in rows["illness_history"]],
                         ["Голосов нет.", "Несколько дней трудно спать."])
        self.assertFalse(rows["complaints"])
        self.assertEqual(out["extraction_result"], raw)
        self.assertFalse(provenance_errors(out["draft_result"], src))
        replay = prepare_clinical_draft(out["draft_result"], src, record=out["clinical_record"])
        self.assertEqual(out["draft_result"], replay["draft_result"])

    def test_other_subject_in_mixed_quote_stays_available_for_review(self):
        text = "Голосов нет. У матери болит спина."
        out = prepare_clinical_draft(narrative(text, "complaints"), dialogue(text))
        self.assertFalse(out["draft_result"]["sections"]["complaints"])
        self.assertEqual(out["draft_row_reviews"][0]["evidence"][0]["quote"], "У матери болит спина.")

    def test_legacy_partial_object_does_not_break_history_or_remain_active(self):
        text = "Аллергия на пенициллин отрицается."
        src = normalize_source(dialogue(text))
        old = empty_record()
        old["sources"].append(src)
        old["facts"].append(make_fact(src, concept="drug_allergy", domain="allergy", text=text,
                                      state="PRESENT", temporal_scope="CURRENT",
                                      qualifier="пенициллин отрицается", evidence=[cite(src, "a", text)]))
        view = record_view(old)
        self.assertFalse(view["active"])
        self.assertEqual(view["history"], old["facts"])
        self.assertTrue(view["clarifications"])

    def test_earlier_untimed_yes_no_fact_remains_auditable(self):
        src = dialogue("Нет.", "Был ли у вас план самоубийства?")
        old = process_dialogue(src, concepts=["suicidal_plan"])["record"]
        old["facts"][0]["temporal"]["scope"] = "UNSPECIFIED"
        view = record_view(old)
        self.assertEqual(view["history"], old["facts"])
        self.assertFalse(view["active"])
        self.assertTrue(view["clarifications"])

    def test_disputed_positive_does_not_survive_in_raw_fallback(self):
        src = dialogue("Голоса есть.")
        src["segments"].append(dict(id="b", role="patient", text="Голосов нет."))
        raw = narrative("Голоса есть.")
        out = prepare_clinical_draft(raw, src)
        self.assertEqual(out["extraction_result"], raw)
        self.assertFalse(out["clinical_view"]["active"])
        self.assertFalse(out["draft_result"]["sections"]["complaints"])
        self.assertTrue(any(x["code"] == "hold_unsupported_row" for x in out["normalization_actions"]))
        self.assertFalse(out["export_ready"])

    def test_removed_fact_cannot_return_as_model_row_or_unknown_recovery(self):
        for text in ("Голоса есть.", "Не помню, были ли голоса."):
            with self.subTest(text=text):
                src = dialogue(text)
                old = voices(src)["record"]
                op = dict(operation="REMOVE", target_id=old["facts"][0]["id"], reason="Synthetic removal")
                removed = apply_updates(old, dict(request_id="remove", expected_revision=1, operations=[op]),
                                        authority=UpdateAuthority("reviewer", "clinician", True, True))
                out = prepare_clinical_draft(narrative(text, "illness_history"), src,
                                             record=removed, concepts=["voices"])
                self.assertFalse(any(out["draft_result"]["sections"].values()))
                self.assertEqual(out["clinical_record"], removed)

    def test_unknown_dose_dispute_holds_only_disputed_row(self):
        src = dialogue("Принимаю сертралин 100 мг утром.")
        src["segments"] += [
            dict(id="b", role="patient", text="Поправка по препарату: возможно, принимаю сертралин 50 мг утром."),
            dict(id="c", role="patient", text="Голосов нет."),
        ]
        out = prepare_clinical_draft(narrative(src["segments"][1]["text"], "illness_history"), src)
        rows = out["draft_result"]["sections"]["illness_history"]
        self.assertEqual([r["text"] for r in rows], ["Голосов нет."])
        self.assertTrue(out["clinical_view"]["clarifications"])

    def test_uncertain_new_dose_is_held_with_the_old_dose(self):
        src = dialogue("Принимаю сертралин 100 мг утром.")
        quote = "Поправка по препарату: возможно, принимаю сертралин 50 мг утром."
        src["segments"].append(dict(id="b", role="patient", text=quote))
        raw = narrative(quote, "illness_history", "Принимаю сертралин 50 мг.")
        raw["sections"]["illness_history"][0]["evidence"][0]["segment_id"] = "b"
        out = prepare_clinical_draft(raw, src)
        self.assertFalse(any(out["draft_result"]["sections"].values()))
        self.assertEqual(out["draft_row_reviews"][0]["evidence"][0]["quote"], quote)
        self.assertEqual(out["clinical_view"]["history"][0]["attributes"]["dose"], "100 мг")

    def test_one_good_citation_cannot_mask_an_invented_second_one(self):
        raw = narrative("Голоса есть.")
        raw["sections"]["complaints"][0]["evidence"].append(dict(segment_id="missing", quote="x"))
        with self.assertRaises(ValueError):
            prepare_clinical_draft(raw, dialogue("Голоса есть."))

    def test_reported_text_is_not_own_symptom(self):
        src = dialogue("Цитирую выписку. Голоса есть.")
        out = prepare_clinical_draft(narrative("Голоса есть."), src)
        self.assertFalse(any(out["draft_result"]["sections"].values()))

    def test_ambiguous_short_answer_is_not_rendered_as_a_positive(self):
        src = dialogue("Да.", "Вы помните, были ли мысли о самоубийстве?")
        out = prepare_clinical_draft(narrative("Да.", text="Есть мысли о самоубийстве."), src)
        self.assertFalse(any(out["draft_result"]["sections"].values()))
        self.assertEqual(out["extraction_result"]["sections"]["complaints"][0]["evidence"][0]["quote"], "Да.")
