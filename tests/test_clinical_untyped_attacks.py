"""Untyped clarification never assigns a clinical concept or overwrites history."""
import copy,sqlite3,tempfile,unittest
from contextlib import closing
from backend.nightly_research import read
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import apply_updates,UpdateAuthority,SQLiteClinicalRecord
from backend.clinical_semantics import ClinicalContractError,canonical
from scripts.evaluate_untyped_attacks import evaluate
CODE="untyped_attacks_requires_clarification"
class UntypedAttacksTests(unittest.TestCase):
    def setUp(self):
        self.fixtures=read("examples/clinical-untyped-attacks-v1/cases.json")
        self.snapshots=read("examples/clinical-untyped-attacks-v1/legacy-snapshots.json")
        self.cases={c["id"]:c for c in self.fixtures["cases"]}
    def run_case(self,id,record=None):
        c=self.cases[id]
        return process_dialogue(c["source"],record=record,concepts=c["concepts"])
    def test_diagnostic_quotes_and_clinical_criteria_are_separate(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","fresh",30)
        self.assertEqual(r["clarification_metrics"],dict(TP=8,FP=0,FN=0))
        self.assertEqual(r["clinical_metrics"],dict(TP=5,FP=0,FN=0))
        self.assertEqual(r["covered_required_sections"],r["required_sections"])
        self.assertEqual(r["repeated_stable"],16)
    def test_old_cached_sources_refresh_without_changing_clinical_dicts(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","persisted",30)
        self.assertEqual(r["clarification_metrics"],dict(TP=8,FP=0,FN=0))
        self.assertEqual(r["repeated_stable"],8)
        self.assertTrue(all(c["old_facts_preserved"]for c in r["cases"]))
        mixed=next(c for c in r["cases"]if c["id"]=="ud08")
        self.assertEqual(mixed["after_record"]["facts"][0]["review_status"],"CONFIRMED")
    def test_malformed_clarification_citation_rolls_back(self):
        old=self.snapshots["records"]["ud01"];r=self.run_case("ud01",old)
        request=copy.deepcopy(r["request"])
        op=next(o for o in request["operations"]if o["operation"]=="REQUEST_CLARIFICATION")
        op["evidence"][0]["quote"]="другая цитата"
        original=copy.deepcopy(old)
        with self.assertRaises(ClinicalContractError):
            apply_updates(old,request,source=self.cases["ud01"]["source"])
        self.assertEqual(old,original)
    def test_resolved_marker_does_not_reopen_the_same_clarification(self):
        r=self.run_case("ud01");record=copy.deepcopy(r["record"])
        # Synthetic persisted human-resolution marker; no production edit API claimed.
        for c in record["clarifications"]:c["resolved"]=True
        again=self.run_case("ud01",record)
        self.assertTrue(again["replayed"]);self.assertEqual(again["record"],record)
    def test_new_clarification_does_not_accept_old_held_proposal(self):
        c=self.cases["ud08"];record=copy.deepcopy(self.snapshots["records"]["ud08"])
        fact=copy.deepcopy(record["facts"][0]);fact["review_status"]="PROPOSED"
        record=apply_updates(record,dict(request_id="held-synthetic",expected_revision=record["revision"],
            operations=[dict(operation="REQUEST_CLARIFICATION",fact=fact,reason="synthetic held decision")]),source=c["source"])
        before=copy.deepcopy(record);r=self.run_case("ud08",record)
        self.assertEqual(r["record"]["facts"],before["facts"])
        self.assertTrue(all(x in r["record"]["clarifications"]for x in before["clarifications"]))
        self.assertTrue(all(op["operation"]=="REQUEST_CLARIFICATION"for op in r["request"]["operations"]))
    def test_soft_removed_fact_is_not_restored_by_clarification_refresh(self):
        record=copy.deepcopy(self.snapshots["records"]["ud08"]);target=record["facts"][0]
        record=apply_updates(record,dict(request_id="remove-synthetic",expected_revision=record["revision"],
            operations=[dict(operation="REMOVE",target_id=target["id"],reason="synthetic authorized removal")]),
            authority=UpdateAuthority(actor_id="synthetic-clinician",role="clinician",allow_remove=True,allow_reviewed_changes=True))
        before=copy.deepcopy(record);r=self.run_case("ud08",record)
        self.assertEqual(r["record"]["removed_fact_ids"],before["removed_fact_ids"])
        self.assertEqual(r["record"]["facts"],before["facts"]);self.assertEqual(r["view"]["active"],[])
    def test_sqlite_clarification_refresh_is_atomic_and_durable(self):
        c=self.cases["ud01"];before=self.snapshots["records"]["ud01"];r=self.run_case("ud01",before)
        with tempfile.TemporaryDirectory()as d:
            store=SQLiteClinicalRecord(d+"/record.sqlite")
            with closing(sqlite3.connect(store.path))as db:
                db.execute("UPDATE clinical_record SET revision=?,payload=? WHERE id=1",
                           (before["revision"],canonical(before)));db.commit()
            self.assertEqual(store.apply(r["request"],source=c["source"]),r["record"])
            self.assertEqual(store.apply(r["request"],source=c["source"]),r["record"])
            stale=copy.deepcopy(r["request"]);stale["request_id"]="different-stale-clarification"
            with self.assertRaises(ClinicalContractError):store.apply(stale,source=c["source"])
            self.assertEqual(store.read(),r["record"])
    def test_repeated_quote_occurrences_keep_exact_distinct_offsets(self):
        src=copy.deepcopy(self.cases["ud01"]["source"]);q="У меня приступов нет."
        src["id"]="two-untyped-quotes-synthetic";src["segments"][1]["text"]=q+" "+q
        r=process_dialogue(src,concepts=["panic_attacks"])
        asks=[x for x in r["record"]["clarifications"]if x["message"]==CODE]
        self.assertEqual(len(asks),2)
        self.assertEqual([x["evidence"][0]["start_char"]for x in asks],[0,len(q)+1])
        self.assertEqual(r["record"]["facts"],[])
        self.assertEqual(process_dialogue(src,record=r["record"],concepts=["panic_attacks"])["record"],r["record"])
    def test_untyped_correction_does_not_target_a_named_panic_fact(self):
        src=copy.deepcopy(self.cases["ud01"]["source"]);src["id"]="unbound-untyped-correction-synthetic"
        src["segments"][1]["text"]="У меня есть панические атаки. Уточню: у меня приступов нет."
        r=process_dialogue(src,concepts=["panic_attacks"])
        self.assertEqual(len(r["record"]["facts"]),1)
        self.assertEqual(r["view"]["active"][0]["state"],"PRESENT")
        self.assertFalse(any(x["operation"]=="CORRECT"for x in r["record"]["events"]))
        self.assertTrue(any(x["message"]==CODE and not x["fact_ids"]for x in r["record"]["clarifications"]))
    def test_untyped_clarification_has_no_required_catalog_concept(self):
        src=copy.deepcopy(self.cases["ud01"]["source"]);src["id"]="empty-catalog-untyped-synthetic"
        r=process_dialogue(src,concepts=[])
        self.assertEqual(r["record"]["facts"],[]);self.assertEqual(r["record"]["assessments"],[])
        self.assertTrue(any(x["message"]==CODE for x in r["record"]["clarifications"]))
    def test_existing_generic_context_request_is_not_multiplied(self):
        cases=read("examples/clinical-untyped-attacks-v1/context-audit.json")["cases"]
        records=read("examples/clinical-untyped-attacks-v1/context-audit-snapshots.json")["records"]
        for c in cases:
            with self.subTest(case=c["id"]):
                before=records[c["id"]]
                r=process_dialogue(c["source"],record=before,concepts=c["concepts"])
                self.assertEqual(r["record"],before)
                self.assertTrue(r["replayed"])
if __name__=="__main__":unittest.main()
