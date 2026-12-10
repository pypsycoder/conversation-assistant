"""Lossless cards never mutate clinical storage or merge protected requests."""
import copy,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from backend.nightly_research import read
from backend.clinical_clarification_view import clarification_cards
from backend.clinical_record_updates import record_view,apply_updates,SQLiteClinicalRecord
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantics import canonical
from scripts.evaluate_clarification_cards import evaluate
class ClarificationCardTests(unittest.TestCase):
    def setUp(self):
        self.fixtures=read("examples/clinical-clarification-cards-v1/cases.json")
        self.records=read("examples/clinical-clarification-cards-v1/legacy-records.json")
    def record(self,id="gd01"):return copy.deepcopy(self.records["records"][id])
    def test_diagnostic_full_partition_and_clinical_controls(self):
        r=evaluate(self.fixtures,self.records,"diagnostic",30)
        self.assertEqual(r["group_metrics"],dict(TP=19,FP=0,FN=0))
        self.assertEqual(r["kind_matches"],19)
        self.assertEqual(r["clinical_metrics"],dict(TP=3,FP=0,FN=0))
        self.assertEqual(r["active_metrics"],dict(TP=2,FP=0,FN=0))
    def test_pure_repeat_and_defensive_copies_preserve_history(self):
        record=self.record("gd03");before=copy.deepcopy(record)
        first=clarification_cards(record);self.assertEqual(first,clarification_cards(record))
        first["cards"][0]["requests"][0]["message"]="changed local copy"
        self.assertEqual(record,before)
        self.assertEqual(record["facts"][0]["review_status"],"CONFIRMED")
    def test_resolved_request_is_not_reopened(self):
        record=self.record();record["clarifications"][0]["resolved"]=True
        before=copy.deepcopy(record);result=clarification_cards(record)
        self.assertEqual(result["raw_active_requests"],1)
        self.assertEqual(result["cards"][0]["request_ids"],[record["clarifications"][1]["id"]])
        self.assertEqual(record,before)
    def test_invalid_citation_is_preserved_as_an_unmerged_request(self):
        record=self.record();record["clarifications"][0]["evidence"][0]["quote"]="другая цитата"
        before=copy.deepcopy(record);cards=clarification_cards(record)["cards"]
        self.assertEqual(len(cards),2)
        self.assertEqual([x["kind"]for x in cards],["existing","untyped_attacks"])
        self.assertEqual(record,before)
    def test_different_source_revisions_never_merge(self):
        record=self.record();src=copy.deepcopy(record["sources"][0])
        src["revision"]=2
        for s in src["segments"]:s["revision"]=2
        updated=process_dialogue(src,record=record,concepts=["panic_attacks"])["record"]
        cards=clarification_cards(updated)["cards"]
        self.assertEqual(len(cards),2)
        self.assertEqual([len(x["request_ids"])for x in cards],[2,1])
        self.assertNotEqual(cards[0]["evidence"][0]["source_revision"],cards[1]["evidence"][0]["source_revision"])
    def test_support_citation_cannot_be_a_context_group_key(self):
        record=self.record();record["clarifications"][0]["evidence"][0]["kind"]="support"
        self.assertEqual(len(clarification_cards(record)["cards"]),2)
    def test_sqlite_read_projection_does_not_change_database_bytes(self):
        record=self.record("gd03")
        with tempfile.TemporaryDirectory()as d:
            store=SQLiteClinicalRecord(d+"/record.sqlite")
            with closing(sqlite3.connect(store.path))as db:
                db.execute("UPDATE clinical_record SET revision=?,payload=? WHERE id=1",(record["revision"],canonical(record)));db.commit()
            before=Path(store.path).read_bytes()
            for _ in range(3):self.assertEqual(len(record_view(store.read())["clarification_cards"]["cards"]),1)
            self.assertEqual(Path(store.path).read_bytes(),before)
            self.assertEqual(store.read(),record)
    def test_targeted_and_proposed_requests_keep_every_field(self):
        for id,expected_count in [("pd03",3),("pd04",2)]:
            with self.subTest(case=id):
                record=self.record(id);before=copy.deepcopy(record)
                cards=clarification_cards(record)["cards"];self.assertEqual(len(cards),expected_count)
                flattened=[x for c in cards for x in c["requests"]]
                self.assertEqual(flattened,record["clarifications"])
                self.assertEqual(record,before)
    def test_another_reason_on_the_same_quote_is_not_silently_merged(self):
        record=self.record();src=record["sources"][0];ev=record["clarifications"][0]["evidence"]
        record=apply_updates(record,dict(request_id="manual-reason",expected_revision=record["revision"],
            operations=[dict(operation="REQUEST_CLARIFICATION",reason="manual_review_required",evidence=ev)]),source=src)
        cards=clarification_cards(record)["cards"]
        self.assertEqual(len(cards),2)
        self.assertEqual([len(c["request_ids"])for c in cards],[2,1])
    def test_old_context_request_gets_a_card_without_new_operations(self):
        records=read("examples/clinical-untyped-attacks-v1/context-audit-snapshots.json")["records"]
        for record in records.values():
            before=copy.deepcopy(record);cards=record_view(record)["clarification_cards"]["cards"]
            self.assertEqual(len(cards),1);self.assertEqual(cards[0]["kind"],"untyped_attacks")
            self.assertEqual(record,before)
if __name__=="__main__":unittest.main()
