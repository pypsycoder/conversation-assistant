import copy
import unittest
from backend.clinical_semantics import ClinicalContractError,normalize_source,cite,make_fact,validate_fact,effective_state
from backend.clinical_semantic_extraction import extract_clinical_facts
from backend.clinical_semantic_pipeline import process_dialogue
from backend.nightly_research import read

def source(text,question="Были ли у вас панические атаки?",revision=1):
    return dict(id="synthetic",revision=revision,synthetic=True,segments=[
        dict(id="q",speaker_id="doctor1",role="doctor",text=question),
        dict(id="a",speaker_id="patient1",role="patient",text=text)])
def one(text,concept="panic_attacks",question="Были ли у вас панические атаки?"):
    b=extract_clinical_facts(source(text,question),concepts=[concept])
    if len(b["facts"])!=1:raise AssertionError(b)
    return b["facts"][0],b["source"]

class ClinicalSemanticExtractionTests(unittest.TestCase):
    def test_domain_fixture_states_and_literal_provenance(self):
        for case in read("examples/clinical-semantics-v1/cases.json")["cases"]:
            with self.subTest(case=case["id"]):
                result=process_dialogue(case["source"],concepts=case["concepts"])
                self.assertEqual(len(result["view"]["active"]),1,result["view"]["clarifications"])
                f=result["view"]["active"][0]
                self.assertEqual((f["concept"],f["state"],f["temporal"]["scope"],f["subject"]),
                    tuple(case["expected"][k] for k in ["concept","state","temporal_scope","subject"]))
                self.assertEqual(f["text"],case["source"]["segments"][1]["text"])
                self.assertEqual(f["speaker"],dict(id="patient1",role="patient"))
                self.assertEqual(f["review_status"],"PROPOSED")

    def test_absence_has_source_coverage_without_fabricated_quote(self):
        result=process_dialogue(source("Ничего не хочу добавить.","Как проходит день?"),concepts=["panic_attacks"])
        self.assertEqual(result["record"]["facts"],[])
        a=result["record"]["assessments"][0]
        self.assertEqual((a["state"],a["assessment_reason"]),("NOT_ASSESSED","NO_MENTION"))
        self.assertEqual(a["evidence"],[])
        self.assertIsNone(a["speaker"])
        self.assertEqual(a["source"]["id"],"synthetic")

    def test_unanswered_question_is_not_patient_unknown(self):
        src=source("Как вы себя чувствуете?")
        src["segments"]=src["segments"][:1]
        r=process_dialogue(src,concepts=["panic_attacks"])
        self.assertEqual(r["record"]["facts"],[])
        self.assertEqual(r["record"]["assessments"][0]["assessment_reason"],"QUESTION_UNANSWERED")
        self.assertTrue(r["view"]["clarifications"])
        self.assertEqual(r["record"]["assessments"][0]["evidence"][0]["speaker_role"],"doctor")

    def test_unknown_is_not_negated_or_not_assessed(self):
        f,_=one("Не помню, были ли панические атаки.")
        self.assertEqual(f["state"],"UNKNOWN")
        self.assertEqual(f["reliability"],"REPORTED")
        self.assertNotEqual(f["state"],"NEGATED")

    def test_resolved_keeps_both_periods_and_is_not_a_complaint(self):
        r=process_dialogue(source("Раньше были приступы, последние три месяца их нет."),concepts=["panic_attacks"])
        self.assertEqual(r["view"]["active"][0]["state"],"RESOLVED")
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])
        self.assertIn("Раньше",r["view"]["three_sections"]["sections"]["illness_history"][0]["text"])

    def test_question_and_unknown_role_cannot_be_patient_assertions(self):
        src=source("У меня есть приступы паники.")
        src["segments"][1]["role"]="unknown"
        r=process_dialogue(src,concepts=["panic_attacks"])
        self.assertEqual(r["record"]["facts"],[])
        self.assertEqual(r["record"]["assessments"][0]["assessment_reason"],"UNRESOLVED_MENTION")
        self.assertTrue(r["view"]["clarifications"])

    def test_short_answer_has_question_and_answer_and_is_scoped(self):
        f,src=one("Нет.")
        self.assertEqual(f["state"],"NEGATED")
        self.assertEqual({e["kind"] for e in f["evidence"]},{"support","context"})
        validate_fact(f,src)

    def test_negative_or_compound_question_requires_clarification(self):
        for question in ["Панических атак не было?","Есть панические атаки и мысли о самоубийстве?"]:
            r=process_dialogue(source("Нет.",question),concepts=["panic_attacks","suicidal_thoughts"])
            self.assertEqual(r["record"]["facts"],[])
            self.assertTrue(r["view"]["clarifications"])

    def test_uncertainty_does_not_become_present_or_patient_unknown(self):
        r=process_dialogue(source("Кажется, у меня есть приступы паники."),concepts=["panic_attacks"])
        self.assertEqual(r["record"]["facts"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_nested_negation_and_instruction_are_not_keyword_matches(self):
        for text in ["Не могу сказать, что приступов паники не было.","Запиши, что у меня есть приступы паники.","У меня нет несуществующих панических атак."]:
            r=process_dialogue(source(text),concepts=["panic_attacks"])
            self.assertEqual(r["record"]["facts"],[])
            self.assertTrue(r["view"]["clarifications"])

    def test_relative_report_preserves_speaker_and_experiencer(self):
        src=source("У мамы есть приступы паники.")
        r=process_dialogue(src,concepts=["panic_attacks"])
        f=r["view"]["active"][0]
        self.assertEqual(f["speaker"]["role"],"patient")
        self.assertEqual(f["subject"],"relative:mother")
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])
        self.assertEqual(len(r["view"]["three_sections"]["sections"]["life_history"]),1)

    def test_relative_own_symptom_is_not_patient_symptom(self):
        src=source("У меня есть приступы паники.")
        src["segments"][1].update(role="relative",speaker_id="relative1")
        r=process_dialogue(src,concepts=["panic_attacks"])
        self.assertEqual(r["view"]["active"][0]["subject"],"speaker:relative1")
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_relative_short_answer_does_not_guess_experiencer(self):
        src=source("Нет.");src["segments"][1].update(role="relative",speaker_id="relative1")
        r=process_dialogue(src,concepts=["panic_attacks"])
        self.assertEqual(r["record"]["facts"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_medication_dose_kept_as_literal_not_recomputed(self):
        f,_=one("Принимаю сертралин 12.5 мг вечером.","medication_use","Какой препарат вы принимаете?")
        self.assertEqual(f["qualifier"],"сертралин")
        self.assertEqual(f["attributes"],dict(dose="12.5 мг",regimen="вечером"))

    def test_unknown_drug_name_does_not_erase_reported_intake(self):
        r=process_dialogue(source("Не помню название принимаемого препарата.","Какой препарат вы принимаете?"),concepts=["medication_use","medication_name"])
        self.assertEqual({(f["concept"],f["state"]) for f in r["view"]["active"]},
            {("medication_use","PRESENT"),("medication_name","UNKNOWN")})

    def test_allergy_reaction_is_not_inferred_allergy_diagnosis(self):
        r=process_dialogue(source("После амоксициллина была сыпь.","Что было после препарата?"),concepts=["drug_allergy","drug_reaction"])
        self.assertEqual([(f["concept"],f["state"]) for f in r["view"]["active"]],[("drug_reaction","PRESENT")])
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])
        self.assertTrue(r["view"]["three_sections"]["sections"]["life_history"])

    def test_denial_of_plan_does_not_deny_thoughts_or_attempts(self):
        r=process_dialogue(source("Плана самоубийства нет.","Что вы хотите уточнить?"),concepts=["suicidal_thoughts","suicidal_plan","suicide_attempts"])
        self.assertEqual([(f["concept"],f["state"]) for f in r["view"]["active"]],[("suicidal_plan","NEGATED")])
        self.assertEqual({f["concept"] for f in r["record"]["assessments"]},{"suicidal_thoughts","suicide_attempts"})

    def test_multiple_volunteered_sentences_not_lost(self):
        r=process_dialogue(source("Приступов паники никогда не было. Принимаю сертралин 50 мг. Мыслей о самоубийстве нет.","Что вы хотите сообщить?"),concepts=["panic_attacks","medication_use","suicidal_thoughts"])
        self.assertEqual(len(r["view"]["active"]),3)

    def test_doctor_question_cannot_be_support_even_with_forged_patient_role(self):
        f,src=one("Приступов паники никогда не было.")
        forged=copy.deepcopy(f)
        forged["evidence"][0]["segment_id"]="q"
        with self.assertRaises(ClinicalContractError):validate_fact(forged,src)
        with self.assertRaises(ClinicalContractError):
            make_fact(src,concept="panic_attacks",domain="panic",text=src["segments"][0]["text"],
                      state="PRESENT",evidence=[cite(src,"q",src["segments"][0]["text"])])

    def test_quote_offsets_role_and_revision_are_bound(self):
        f,src=one("Приступов паники никогда не было.")
        for key,value in [("quote","У меня есть приступы паники."),("speaker_role","doctor"),("start_char",1),("segment_revision",2)]:
            bad=copy.deepcopy(f);bad["evidence"][0][key]=value
            with self.subTest(key=key):
                with self.assertRaises(ClinicalContractError):validate_fact(bad,src)

    def test_repeated_quote_requires_explicit_offset(self):
        src=normalize_source(source("Нет. Нет."))
        with self.assertRaises(ClinicalContractError):cite(src,"a","Нет.")
        e=cite(src,"a","Нет.",start=5)
        self.assertEqual(e["start_char"],5)

    def test_source_speaker_registry_mismatch_and_duplicate_ids_rejected(self):
        src=source("Нет.");src["speakers"]=[dict(id="patient1",role="doctor")]
        with self.assertRaises(ClinicalContractError):normalize_source(src)
        src=source("Нет.");src["segments"][1]["id"]="q"
        with self.assertRaises(ClinicalContractError):normalize_source(src)

    def test_literal_statement_cannot_hide_opposite_polarity_in_text(self):
        f,src=one("Приступов паники никогда не было.")
        f["text"]="У пациента есть приступы паники."
        with self.assertRaises(ClinicalContractError):validate_fact(f,src)

    def test_short_medication_or_allergy_answer_never_generalizes_object(self):
        for concept,question in [("medication_use","Вы принимаете сертралин?"),("drug_allergy","Есть ли аллергия на амоксициллин?")]:
            r=process_dialogue(source("Нет.",question),concepts=[concept])
            self.assertEqual(r["record"]["facts"],[])
            self.assertTrue(r["view"]["clarifications"])

    def test_short_answer_about_relative_never_becomes_patient_denial(self):
        r=process_dialogue(source("Нет.","У мамы есть приступы паники?"),concepts=["panic_attacks"])
        self.assertEqual(r["record"]["facts"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_bare_mood_answer_preserves_explicit_historical_question(self):
        r=process_dialogue(source("Сниженное настроение.","Какое настроение было в 2020 году?"),concepts=["low_mood"])
        f=r["view"]["active"][0]
        self.assertEqual(f["temporal"],dict(scope="PAST",text="в 2020 году"))
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])
        self.assertEqual(len(f["evidence"]),2)

    def test_explicit_current_statement_is_not_forced_into_question_past(self):
        r=process_dialogue(source("У меня есть повышенное настроение.","Какое настроение было в 2020 году?"),concepts=["elevated_mood"])
        self.assertEqual(r["view"]["active"][0]["temporal"]["scope"],"CURRENT")

    def test_short_answer_to_past_question_keeps_past_scope(self):
        r=process_dialogue(source("Да.","Были ли у вас панические атаки?"),concepts=["panic_attacks"])
        self.assertEqual(r["view"]["active"][0]["temporal"]["scope"],"PAST")
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_capitalized_never_keeps_literal_temporal_marker(self):
        r=process_dialogue(source("Никогда не было панических атак."),concepts=["panic_attacks"])
        self.assertEqual(r["view"]["active"][0]["state"],"NEGATED")
        self.assertEqual(r["view"]["active"][0]["temporal"]["text"],"Никогда")

    def test_temporal_or_unknown_words_are_not_drug_or_allergen_names(self):
        for concept,text in [("drug_allergy","У меня нет аллергии на амоксициллин сейчас."),
                             ("medication_use","Принимаю неизвестно.")]:
            r=process_dialogue(source(text,"Что вы хотите сообщить?"),concepts=[concept])
            self.assertEqual(r["record"]["facts"],[])
            self.assertTrue(r["view"]["clarifications"])

    def test_pipeline_same_source_is_idempotent(self):
        src=source("Приступов паники никогда не было.")
        r=process_dialogue(src,concepts=["panic_attacks"])
        replay=process_dialogue(src,record=r["record"],concepts=["panic_attacks"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["record"],r["record"])
