"""Explicit self-reports preserve patient source, both sections and history."""
import copy
import unittest
from backend.nightly_research import read
from backend.clinical_semantics import normalize_source,cite,make_fact,effective_state,ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates,UpdateAuthority
from scripts.evaluate_clinical_objects import signature,FIELDS

class ClinicalSelfReportTests(unittest.TestCase):
    def cases(self):
        return {c["id"]:c for c in read("examples/clinical-self-report-v1/cases.json")["cases"] if c["split"]=="diagnostic"}
    def initial(self,confirmed=True,past=False):
        src=copy.deepcopy(self.cases()["sd01"]["source"]);src["id"]="initial-mood-synthetic"
        src["segments"][1]["text"]="В 2018 году было сниженное настроение."if past else"Сниженного настроения нет."
        r=process_dialogue(src,concepts=["low_mood"]);f=copy.deepcopy(r["extraction"]["facts"][0])
        if confirmed:
            f["review_status"]="CONFIRMED"
            record=apply_updates(empty_record(),dict(request_id="confirmed-prior",expected_revision=0,
                operations=[dict(operation="SET",fact=f)]),source=src,
                authority=UpdateAuthority(actor_id="synthetic-clinician",role="clinician"))
        else:record=r["record"]
        return record,f

    def test_diagnostic_self_reports_keep_frozen_fields_and_every_required_section(self):
        for id in ("sd01","sd02","sd03","sd04","sd05","sd06","sd07","sd08"):
            c=self.cases()[id]
            with self.subTest(case=id):
                r=process_dialogue(c["source"],concepts=c["concepts"])
                self.assertEqual([signature(f)for f in r["view"]["active"]],
                    [{k:g[k]for k in FIELDS}for g in c["expected"]])
                sections=r["view"]["three_sections"]["sections"]
                self.assertEqual({name for name,rows in sections.items()if rows},set(c["expected"][0]["sections"]))
                for name in c["expected"][0]["sections"]:
                    self.assertEqual(sections[name][0]["text"],c["source"]["segments"][1]["text"])

    def test_new_self_frame_does_not_infer_panic_from_bare_attacks(self):
        c=copy.deepcopy(self.cases()["sd03"])
        c["source"]["segments"][1]["text"]="У меня приступы есть."
        r=process_dialogue(c["source"],concepts=c["concepts"])
        self.assertEqual(r["extraction"]["facts"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_questions_uncertainty_quotation_and_unconfirmed_role_do_not_affirm(self):
        for c in read("examples/clinical-self-report-v1/cases.json")["controls"]:
            if c["split"]!="diagnostic":continue
            with self.subTest(case=c["id"]):
                r=process_dialogue(c["source"],concepts=c["concepts"])
                self.assertEqual(r["extraction"]["facts"],[])
                self.assertTrue(r["view"]["clarifications"])

    def test_supported_negation_keeps_past_instead_of_new_positive(self):
        c=copy.deepcopy(self.cases()["sd03"])
        c["source"]["segments"][1]["text"]="У меня не было панических атак."
        r=process_dialogue(c["source"],concepts=c["concepts"])
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],f["temporal"]["scope"]),("NEGATED","PAST"))
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_extra_conditional_clause_is_not_a_complete_self_assertion(self):
        c=copy.deepcopy(self.cases()["sd04"])
        c["source"]["segments"][1]["text"]="У меня голоса есть, но это слова из рассказа."
        r=process_dialogue(c["source"],concepts=c["concepts"])
        self.assertEqual(r["view"]["active"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_new_positive_does_not_rewrite_confirmed_negation(self):
        record,original=self.initial()
        c=self.cases()["sd01"]
        r=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertEqual(next(f for f in r["record"]["facts"]if f["id"]==original["id"]),original)
        self.assertEqual(r["record"]["facts"][-1]["state"],"PRESENT")
        self.assertTrue(r["record"]["pending_fact_ids"])
        self.assertTrue(r["view"]["clarifications"])
        self.assertFalse(any(e["operation"]in{"CORRECT","REMOVE"}for e in r["record"]["events"]))

    def test_old_past_and_new_current_keep_both_sources_and_only_current_complaint(self):
        record,original=self.initial(confirmed=False,past=True)
        c=self.cases()["sd01"]
        r=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertEqual(len(r["view"]["active"]),2)
        self.assertEqual(r["view"]["history"][0],original)
        self.assertEqual(len(r["view"]["three_sections"]["sections"]["complaints"]),1)

    def test_other_person_resolution_and_own_current_mood_stay_separate(self):
        src=copy.deepcopy(self.cases()["sd01"]["source"])
        src["segments"][1]["text"]="У отца раньше было подавленное настроение, теперь его нет. У меня сниженное настроение есть."
        r=process_dialogue(src,concepts=["low_mood"])
        self.assertEqual({(f["subject"],effective_state(f),f["temporal"]["scope"])for f in r["view"]["active"]},
            {("relative:father","RESOLVED","PAST_TO_CURRENT"),("patient","PRESENT","CURRENT")})
        self.assertEqual({k:len(v)for k,v in r["view"]["three_sections"]["sections"].items()},
            dict(complaints=1,illness_history=1,life_history=1))

    def test_late_explicit_negation_keeps_history_and_no_current_positive_complaint(self):
        src=copy.deepcopy(self.cases()["sd05"]["source"])
        src["segments"][1]["text"]="У меня мысли о самоубийстве есть. Исправляю: мыслей о самоубийстве нет."
        r=process_dialogue(src,concepts=["suicidal_thoughts"])
        self.assertEqual(len(r["view"]["history"]),2)
        self.assertEqual(r["view"]["history"][0]["state"],"PRESENT")
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],effective_state(f)),("CORRECTED","NEGATED"))
        self.assertEqual(f["supersedes_fact_id"],r["view"]["history"][0]["id"])
        self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_legacy_coverage_refreshes_once_and_does_not_change_old_record(self):
        record=read("examples/clinical-self-report-v1/legacy-coverage.record.json")
        old=copy.deepcopy(record);c=self.cases()["sd01"]
        r=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertFalse(r["replayed"])
        self.assertEqual(r["view"]["active"][0]["state"],"PRESENT")
        self.assertEqual(r["view"]["assessment_history"],old["assessments"])
        self.assertEqual(record,old)
        self.assertEqual({k for k,v in r["view"]["three_sections"]["sections"].items()if v},{"complaints","illness_history"})
        again=process_dialogue(c["source"],concepts=c["concepts"],record=r["record"])
        self.assertTrue(again["replayed"]);self.assertEqual(again["record"],r["record"])
    def doctor_self_source(self):
        src=copy.deepcopy(self.cases()["sd01"]["source"])
        src["segments"][1].update(speaker_id="doctor2",role="doctor",kind="observation")
        return src

    def test_doctor_first_person_observation_is_not_patient_self_report(self):
        r=process_dialogue(self.doctor_self_source(),concepts=["low_mood"])
        self.assertEqual(r["extraction"]["facts"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_update_cannot_relabel_doctor_first_person_as_patient(self):
        src=normalize_source(self.doctor_self_source());quote=src["segments"][1]["text"]
        f=make_fact(src,concept="low_mood",domain="affective",text=quote,state="PRESENT",
            temporal_scope="CURRENT",evidence=[cite(src,"a",quote)])
        req=dict(request_id="doctor-self-is-not-patient",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),req,source=src)
        self.assertEqual(caught.exception.code,"speaker_mismatch")
if __name__=="__main__":unittest.main()
