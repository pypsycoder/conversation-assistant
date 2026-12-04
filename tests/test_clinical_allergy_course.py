"""Allergy state reports do not erase history or clinician-confirmed records."""
import copy
import unittest
from backend.nightly_research import read
from backend.clinical_semantics import normalize_source,cite,make_fact,effective_state,ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates,UpdateAuthority,validate_record,record_view
from scripts.evaluate_clinical_objects import signature,FIELDS

class ClinicalAllergyCourseTests(unittest.TestCase):
    def cases(self):
        return {c["id"]:c for c in read("examples/clinical-allergy-course-v1/cases.json")["cases"] if c["split"]=="diagnostic"}
    def initial(self,confirmed=True,past=False):
        src=copy.deepcopy(self.cases()["ad08"]["source"])
        if past:src["segments"][1]["text"]="В 2021 году аллергия на пенициллин."
        parsed=process_dialogue(src,concepts=["drug_allergy"])
        f=copy.deepcopy(parsed["extraction"]["facts"][0])
        if confirmed:
            f["review_status"]="CONFIRMED"
            record=apply_updates(empty_record(),dict(request_id="confirmed-initial",expected_revision=0,
                operations=[dict(operation="SET",fact=f)]),source=src,
                authority=UpdateAuthority(actor_id="synthetic-clinician",role="clinician"))
        else:record=parsed["record"]
        return record,f
    def follow(self,record,text):
        src=copy.deepcopy(self.cases()["ad08"]["source"])
        src["id"]="followup-synthetic";src["segments"][1]["text"]=text
        return process_dialogue(src,concepts=["drug_allergy"],record=record)

    def test_diagnostic_reports_keep_state_object_time_and_reliability(self):
        for id in ("ad01","ad02","ad03","ad04","ad05","ad06"):
            c=self.cases()[id]
            with self.subTest(case=id):
                r=process_dialogue(c["source"],concepts=c["concepts"])
                self.assertEqual([signature(f)for f in r["view"]["active"]],
                    [{k:g[k]for k in FIELDS}for g in c["expected"]])
                f=r["view"]["active"][0]
                self.assertEqual((f["reliability"],f["review_status"]),("REPORTED","PROPOSED"))
                self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_past_only_resolution_does_not_assert_current_absence(self):
        controls=read("examples/clinical-allergy-course-v1/cases.json")["controls"]
        c=next(c for c in controls if c["id"]=="acd04")
        r=process_dialogue(c["source"],concepts=c["concepts"])
        self.assertEqual(r["extraction"]["facts"],[])
        self.assertTrue(r["view"]["clarifications"])

    def test_rash_resolution_does_not_cancel_allergy(self):
        controls=read("examples/clinical-allergy-course-v1/cases.json")["controls"]
        c=next(c for c in controls if c["id"]=="acd01")
        r=process_dialogue(c["source"],concepts=c["concepts"])
        allergies=[f for f in r["view"]["active"]if f["concept"]=="drug_allergy"]
        self.assertEqual(len(allergies),1)
        self.assertEqual(allergies[0]["state"],"PRESENT")

    def test_current_unknown_preserves_confirmed_fact_and_requests_review(self):
        record,original=self.initial()
        r=self.follow(record,"Сейчас аллергия на пенициллин неизвестна.")
        self.assertEqual(next(f for f in r["record"]["facts"]if f["id"]==original["id"]),original)
        new=r["record"]["facts"][-1]
        self.assertEqual(new["state"],"UNKNOWN")
        self.assertIn(new["id"],r["record"]["pending_fact_ids"])
        self.assertTrue(r["view"]["clarifications"])
        self.assertEqual(r["record"]["removed_fact_ids"],[])
        self.assertFalse(any(e["operation"]in{"CORRECT","REMOVE"}for e in r["record"]["events"]))

    def test_resolution_is_appended_without_removing_confirmed_history(self):
        record,original=self.initial()
        r=self.follow(record,"Аллергия на пенициллин прошла.")
        self.assertEqual(next(f for f in r["record"]["facts"]if f["id"]==original["id"]),original)
        new=r["record"]["facts"][-1]
        self.assertEqual((new["state"],new["temporal"]["scope"]),("RESOLVED","PAST_TO_CURRENT"))
        self.assertIn(new["id"],r["record"]["pending_fact_ids"])
        self.assertTrue(any(e["operation"]=="APPEND_EVENT"for e in r["record"]["events"]))
        self.assertFalse(any(e["operation"]in{"CORRECT","REMOVE"}for e in r["record"]["events"]))
        self.assertEqual(r["record"]["removed_fact_ids"],[])

    def test_past_allergy_and_resolution_coexist_in_history(self):
        record,original=self.initial(confirmed=False,past=True)
        r=self.follow(record,"Аллергия на пенициллин прошла.")
        self.assertEqual(len(r["view"]["active"]),2)
        self.assertEqual(len(r["view"]["history"]),2)
        self.assertEqual(r["view"]["history"][0],original)
        self.assertEqual({f["temporal"]["scope"]for f in r["view"]["active"]},{"PAST","PAST_TO_CURRENT"})

    def test_explicit_correction_to_unknown_keeps_predecessor(self):
        record,original=self.initial(confirmed=False)
        r=self.follow(record,"Исправляю: аллергия на пенициллин неизвестна.")
        self.assertEqual(len(r["view"]["history"]),2)
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],effective_state(f),f["supersedes_fact_id"]),("CORRECTED","UNKNOWN",original["id"]))
        self.assertEqual(r["view"]["history"][0],original)

    def test_updates_cannot_turn_unknown_report_into_positive(self):
        c=self.cases()["ad01"];src=normalize_source(c["source"]);quote=src["segments"][1]["text"]
        f=make_fact(src,concept="drug_allergy",domain="allergy",text=quote,state="PRESENT",
            qualifier="ибупрофен",temporal_scope="CURRENT",evidence=[cite(src,"a",quote)])
        request=dict(request_id="false-positive-unknown",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),request,source=src)
        self.assertEqual(caught.exception.code,"polarity_mismatch")

    def test_inner_quote_cannot_bypass_reported_source_guard(self):
        src=copy.deepcopy(self.cases()["ad02"]["source"])
        src["segments"][1]["text"]="Я читаю запись врача. Аллергия на цефазолин прошла."
        src=normalize_source(src);quote="Аллергия на цефазолин прошла."
        f=make_fact(src,concept="drug_allergy",domain="allergy",text=quote,state="RESOLVED",
            qualifier="цефазолин",temporal_scope="PAST_TO_CURRENT",evidence=[cite(src,"a",quote)])
        request=dict(request_id="false-source-resolution",expected_revision=0,operations=[dict(operation="APPEND_EVENT",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),request,source=src)
        self.assertEqual(caught.exception.code,"reported_context_mismatch")
    def legacy(self):
        return read("examples/clinical-allergy-course-v1/legacy-coverage.record.json")

    def test_saved_coverage_is_auditable_and_refreshes_only_once(self):
        record=self.legacy();snapshot=copy.deepcopy(record);validate_record(record)
        view=record_view(record)
        self.assertEqual(view["assessments"],[])
        self.assertTrue(any(c["code"]=="outdated_coverage" for c in view["clarifications"]))
        c=self.cases()["ad01"]
        updated=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertFalse(updated["replayed"])
        self.assertEqual(updated["view"]["active"][0]["state"],"UNKNOWN")
        self.assertEqual(updated["record"]["assessments"],snapshot["assessments"])
        self.assertEqual(updated["view"]["assessment_history"],snapshot["assessments"])
        self.assertEqual(record,snapshot)
        again=process_dialogue(c["source"],concepts=c["concepts"],record=updated["record"])
        self.assertTrue(again["replayed"])
        self.assertEqual(updated["record"],again["record"])

    def test_new_false_coverage_is_still_rejected(self):
        c=self.cases()["ad01"];src=normalize_source(c["source"])
        f=make_fact(src,concept="drug_allergy",domain="allergy",text="Тема не исследовалась.",
            state="NOT_ASSESSED",assessment_reason="NO_MENTION")
        req=dict(request_id="false-new-coverage",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),req,source=src)
        self.assertEqual(caught.exception.code,"assessment_mismatch")

    def test_coverage_refresh_preserves_another_confirmed_allergen(self):
        record=self.legacy()
        confirmed,original=self.initial()
        record=apply_updates(record,dict(request_id="add-confirmed-other-allergen",expected_revision=record["revision"],
            operations=[dict(operation="SET",fact=original)]),source=confirmed["sources"][0],
            authority=UpdateAuthority(actor_id="synthetic-clinician",role="clinician"))
        c=self.cases()["ad01"]
        updated=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertEqual(next(f for f in updated["record"]["facts"]if f["id"]==original["id"]),original)
        self.assertEqual(updated["record"]["removed_fact_ids"],[])
        self.assertFalse(any(e["operation"]in{"CORRECT","REMOVE"}for e in updated["record"]["events"]))

    def test_false_clinical_fact_in_coverage_table_is_not_exempt_from_semantic_check(self):
        c=self.cases()["ad07"];src=normalize_source(c["source"]);quote=src["segments"][1]["text"]
        f=make_fact(src,concept="drug_allergy",domain="allergy",text=quote,state="PRESENT",
            qualifier="амоксициллин",temporal_scope="CURRENT",evidence=[cite(src,"a",quote)])
        snapshot=empty_record();snapshot["sources"]=[src];snapshot["assessments"]=[f]
        with self.assertRaises(ClinicalContractError)as caught:validate_record(snapshot)
        self.assertEqual(caught.exception.code,"polarity_mismatch")

if __name__=="__main__":unittest.main()
