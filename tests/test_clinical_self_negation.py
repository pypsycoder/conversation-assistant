"""Literal self-negations preserve time, speaker, history and human review."""
import copy,sqlite3,tempfile,unittest
from contextlib import closing
from backend.nightly_research import read
from backend.clinical_semantics import normalize_source,cite,make_fact,effective_state,canonical,ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates,UpdateAuthority,SQLiteClinicalRecord
from scripts.evaluate_self_negation import evaluate

class ClinicalSelfNegationTests(unittest.TestCase):
    def setUp(self):
        self.fixtures=read("examples/clinical-self-negation-v1/cases.json")
        self.snapshots=read("examples/clinical-self-negation-v1/legacy-snapshots.json")
        self.case=self.fixtures["cases"][0]
    def source(self,text,question="Как вы себя чувствуете?"):
        src=copy.deepcopy(self.case["source"]);src["id"]="negation-integration-synthetic"
        src["segments"][0]["text"]=question;src["segments"][1]["text"]=text
        return src
    def test_fresh_diagnostic_complete_states_time_subject_and_sections(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","clinical","fresh",30)
        self.assertEqual(r["raw_metrics"],dict(TP=15,FP=0,FN=0))
        self.assertEqual(r["active_metrics"],dict(TP=14,FP=0,FN=0))
        self.assertEqual(r["covered_required_sections"],14)
        self.assertEqual(r["section_rows"]["complaints"],0)
    def test_persisted_diagnostic_preserves_old_dicts_and_replays_once(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","clinical","persisted",30)
        self.assertEqual(r["raw_metrics"],dict(TP=15,FP=0,FN=0))
        self.assertEqual(r["repeated_stable"],12)
        self.assertTrue(all(c["old_facts_preserved"]for c in r["cases"]))
    def test_diagnostic_uncertainty_gap_role_and_question_controls(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","controls","fresh",30)
        self.assertEqual(r["passed"],6)
    def test_first_person_doctor_observation_cannot_be_patient_negation(self):
        src=self.source("У меня голосов нет.")
        src["segments"][1].update(speaker_id="doctor2",role="doctor",kind="observation")
        r=process_dialogue(src,concepts=["voices"])
        self.assertEqual(r["extraction"]["facts"],[])
        s=normalize_source(src)
        f=make_fact(s,concept="voices",domain="psychotic",text="У меня голосов нет.",
                    state="NEGATED",temporal_scope="CURRENT",evidence=[cite(s,"a","У меня голосов нет.")])
        with self.assertRaises(ClinicalContractError)as e:
            apply_updates(empty_record(),dict(request_id="doctor-negation",expected_revision=0,
                operations=[dict(operation="SET",fact=f)]),source=s)
        self.assertEqual(e.exception.code,"speaker_mismatch")
    def test_explicit_self_negation_does_not_inherit_past_question(self):
        src=self.source("У меня голосов нет.","В 2019 году были голоса?")
        f=process_dialogue(src,concepts=["voices"])["view"]["active"][0]
        self.assertEqual((f["state"],f["temporal"]["scope"],f["temporal"]["text"]),("NEGATED","CURRENT",None))
    def test_current_negation_does_not_rewrite_confirmed_positive(self):
        prior=self.source("У меня есть голоса.")
        prior["id"]="confirmed-positive-synthetic"
        first=process_dialogue(prior,concepts=["voices"])
        f=copy.deepcopy(first["extraction"]["facts"][0]);f["review_status"]="CONFIRMED"
        record=apply_updates(empty_record(),dict(request_id="trusted-confirmation",expected_revision=0,
            operations=[dict(operation="SET",fact=f)]),source=prior,
            authority=UpdateAuthority(actor_id="synthetic-reviewer",role="clinician"))
        result=process_dialogue(self.source("У меня голосов нет."),record=record,concepts=["voices"])
        self.assertEqual(result["record"]["facts"][0],f)
        negative=result["record"]["facts"][-1]
        self.assertEqual(negative["state"],"NEGATED")
        self.assertIn(negative["id"],result["record"]["pending_fact_ids"])
        self.assertTrue(result["view"]["clarifications"])
        self.assertFalse(any(e["operation"]in{"CORRECT","REMOVE"}for e in result["record"]["events"]))
    def test_automatic_positive_cannot_use_negative_quote(self):
        src=normalize_source(self.source("У меня голосов нет."))
        f=make_fact(src,concept="voices",domain="psychotic",text="У меня голосов нет.",
            state="PRESENT",temporal_scope="CURRENT",evidence=[cite(src,"a","У меня голосов нет.")])
        record=empty_record();old=copy.deepcopy(record)
        with self.assertRaises(ClinicalContractError)as e:
            apply_updates(record,dict(request_id="wrong-polarity",expected_revision=0,
                operations=[dict(operation="SET",fact=f)]),source=src)
        self.assertEqual(e.exception.code,"polarity_mismatch");self.assertEqual(record,old)
    def test_repeated_corrections_keep_a_linked_audit_chain(self):
        src=self.source("У меня есть голоса. Уточню: у меня голосов нет. Исправляю: у меня есть голоса.")
        r=process_dialogue(src,concepts=["voices"]);history=r["view"]["history"]
        self.assertEqual(len(history),3)
        self.assertEqual([effective_state(f)for f in history],["PRESENT","NEGATED","PRESENT"])
        self.assertEqual(history[1]["supersedes_fact_id"],history[0]["id"])
        self.assertEqual(history[2]["supersedes_fact_id"],history[1]["id"])
        self.assertEqual(r["view"]["active"],[history[2]])
    def test_sqlite_negative_refresh_is_atomic_and_durable(self):
        c=self.case;before=self.snapshots["records"][c["id"]]
        result=process_dialogue(c["source"],record=before,concepts=c["concepts"])
        with tempfile.TemporaryDirectory()as d:
            store=SQLiteClinicalRecord(d+"/record.sqlite")
            with closing(sqlite3.connect(store.path))as db:
                db.execute("UPDATE clinical_record SET revision=?,payload=? WHERE id=1",
                           (before["revision"],canonical(before)));db.commit()
            self.assertEqual(store.apply(result["request"],source=c["source"]),result["record"])
            self.assertEqual(store.apply(result["request"],source=c["source"]),result["record"])
            stale=copy.deepcopy(result["request"]);stale["request_id"]="different-stale-negation"
            with self.assertRaises(ClinicalContractError):
                store.apply(stale,source=c["source"])
            self.assertEqual(store.read(),result["record"])
if __name__=="__main__":unittest.main()
