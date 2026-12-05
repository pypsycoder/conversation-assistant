"""Literal in-clause pronouns preserve mood time, subject and update history."""
import copy
import unittest
from backend.nightly_research import read
from backend.clinical_semantics import normalize_source,cite,make_fact,effective_state,ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates,UpdateAuthority
from scripts.evaluate_clinical_objects import signature,FIELDS

class ClinicalResolvedPronounTests(unittest.TestCase):
    def cases(self):
        return {c["id"]:c for c in read("examples/clinical-resolved-pronoun-v1/cases.json")["cases"] if c["split"]=="diagnostic"}
    def initial(self,confirmed=True,past=False):
        src=copy.deepcopy(self.cases()["pd01"]["source"])
        src["id"]="initial-mood-synthetic"
        src["segments"][1]["text"]="В 2020 году было сниженное настроение." if past else "Сейчас сниженное настроение."
        result=process_dialogue(src,concepts=["low_mood"])
        f=copy.deepcopy(result["extraction"]["facts"][0])
        if confirmed:
            f["review_status"]="CONFIRMED"
            record=apply_updates(empty_record(),dict(request_id="confirmed-mood",expected_revision=0,
                operations=[dict(operation="SET",fact=f)]),source=src,
                authority=UpdateAuthority(actor_id="synthetic-clinician",role="clinician"))
        else:record=result["record"]
        return record,f
    def test_diagnostic_named_mood_keeps_frozen_state_time_and_subject(self):
        for id in ("pd01","pd02","pd03","pd04","pd05","pd06","pd07","pd08"):
            c=self.cases()[id]
            with self.subTest(case=id):
                r=process_dialogue(c["source"],concepts=c["concepts"])
                self.assertEqual([signature(f)for f in r["view"]["active"]],
                    [{k:g[k]for k in FIELDS}for g in c["expected"]])
                self.assertEqual(r["view"]["active"][0]["review_status"],"PROPOSED")
                self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_new_pronoun_does_not_bind_plural_voices_or_panic(self):
        for concept,text in (("voices","Раньше были голоса, сейчас его нет."),
                             ("panic_attacks","Раньше были приступы паники, сейчас его нет.")):
            src=copy.deepcopy(self.cases()["pd01"]["source"]);src["segments"][1]["text"]=text
            r=process_dialogue(src,concepts=[concept])
            self.assertEqual(r["extraction"]["facts"],[])
            self.assertTrue(r["view"]["clarifications"])

    def test_competing_symptom_and_subject_change_require_clarification(self):
        controls=read("examples/clinical-resolved-pronoun-v1/cases.json")["controls"]
        for c in controls:
            if c["id"]not in {"pcd01","pcd02"}:continue
            r=process_dialogue(c["source"],concepts=c["concepts"])
            self.assertEqual(r["view"]["active"],[])
            self.assertTrue(r["view"]["clarifications"])

    def test_no_binding_across_sentences_preserves_supported_past(self):
        src=copy.deepcopy(self.cases()["pd03"]["source"])
        src["segments"][1]["text"]="Раньше было повышенное настроение. Сейчас его нет."
        r=process_dialogue(src,concepts=["elevated_mood"])
        self.assertEqual(len(r["view"]["active"]),1)
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],f["temporal"]["scope"]),("PRESENT","PAST"))
        self.assertEqual(f["text"],"Раньше было повышенное настроение.")

    def test_resolution_does_not_remove_confirmed_current_mood(self):
        record,original=self.initial()
        c=self.cases()["pd01"]
        r=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertEqual(next(f for f in r["record"]["facts"]if f["id"]==original["id"]),original)
        new=r["record"]["facts"][-1]
        self.assertEqual(new["state"],"RESOLVED")
        self.assertIn(new["id"],r["record"]["pending_fact_ids"])
        self.assertTrue(r["view"]["clarifications"])
        self.assertEqual(r["record"]["removed_fact_ids"],[])
        self.assertFalse(any(e["operation"]in{"REMOVE","CORRECT"}for e in r["record"]["events"]))

    def test_historical_presence_and_resolution_keep_both_sources(self):
        record,original=self.initial(confirmed=False,past=True)
        c=self.cases()["pd01"]
        r=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertEqual(len(r["view"]["active"]),2)
        self.assertEqual(r["view"]["history"][0],original)
        self.assertEqual({f["temporal"]["scope"]for f in r["view"]["active"]},{"PAST","PAST_TO_CURRENT"})

    def test_late_explicit_current_correction_preserves_resolution_history(self):
        src=copy.deepcopy(self.cases()["pd03"]["source"])
        src["segments"][1]["text"]="Раньше было повышенное настроение, сейчас его нет. Исправляю: повышенное настроение есть."
        r=process_dialogue(src,concepts=["elevated_mood"])
        self.assertEqual(len(r["view"]["history"]),2)
        self.assertEqual(r["view"]["history"][0]["state"],"RESOLVED")
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],effective_state(f)),("CORRECTED","PRESENT"))
        self.assertEqual(f["supersedes_fact_id"],r["view"]["history"][0]["id"])
        self.assertEqual(len(r["view"]["three_sections"]["sections"]["complaints"]),1)

    def test_update_cannot_erase_past_or_invent_current_positive(self):
        c=self.cases()["pd01"];src=normalize_source(c["source"]);quote=src["segments"][1]["text"]
        for state in ("PRESENT","NEGATED"):
            f=make_fact(src,concept="low_mood",domain="affective",text=quote,state=state,
                temporal_scope="CURRENT",evidence=[cite(src,"a",quote)])
            req=dict(request_id="false-mood-"+state,expected_revision=0,operations=[dict(operation="SET",fact=f)])
            with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),req,source=src)
            self.assertEqual(caught.exception.code,"polarity_mismatch")

    def test_old_coverage_refreshes_once_without_rewriting_history(self):
        record=read("examples/clinical-resolved-pronoun-v1/legacy-coverage.record.json")
        old=copy.deepcopy(record);c=self.cases()["pd01"]
        r=process_dialogue(c["source"],concepts=c["concepts"],record=record)
        self.assertFalse(r["replayed"])
        self.assertEqual(r["view"]["active"][0]["state"],"RESOLVED")
        self.assertEqual(r["view"]["assessment_history"],old["assessments"])
        self.assertEqual(record,old)
        again=process_dialogue(c["source"],concepts=c["concepts"],record=r["record"])
        self.assertTrue(again["replayed"]);self.assertEqual(again["record"],r["record"])

    def test_inner_quote_cannot_bypass_reported_source(self):
        src=copy.deepcopy(self.cases()["pd01"]["source"])
        quote=src["segments"][1]["text"]
        src["segments"][1]["text"]="Я читаю выписку. "+quote
        src=normalize_source(src)
        f=make_fact(src,concept="low_mood",domain="affective",text=quote,state="RESOLVED",
            temporal_scope="PAST_TO_CURRENT",temporal_text="сейчас",evidence=[cite(src,"a",quote)])
        req=dict(request_id="false-reported-mood",expected_revision=0,operations=[dict(operation="APPEND_EVENT",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),req,source=src)
        self.assertEqual(caught.exception.code,"reported_context_mismatch")
if __name__=="__main__":unittest.main()
