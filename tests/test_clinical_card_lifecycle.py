"""Lifecycle metadata are local read-only presentation checks, not clinical states."""
import copy,sqlite3,tempfile,unittest
from contextlib import closing
from pathlib import Path
from backend.nightly_research import read
from backend.clinical_clarification_view import clarification_cards
from backend.clinical_record_updates import record_view,apply_updates,SQLiteClinicalRecord
from backend.clinical_semantics import canonical
from scripts.evaluate_card_lifecycle import evaluate
class CardLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.fixture=read("examples/clinical-card-lifecycle-v1/scenarios.json")
        self.scenarios={c["id"]:c for c in self.fixture["scenarios"]}
    def rec(self,id,frame=0):return copy.deepcopy(self.scenarios[id]["frames"][frame]["record"])
    def card(self,id,frame=0):return clarification_cards(self.rec(id,frame))["cards"][0]
    def test_diagnostic_snapshot_statuses_and_relations(self):
        r=evaluate(self.fixture,"diagnostic",30)
        self.assertEqual(r["group_metrics"],dict(TP=21,FP=0,FN=0))
        self.assertEqual((r["status_matches"],r["status_required"]),(21,21))
        self.assertEqual((r["token_relations_passed"],r["token_relations_required"]),(9,9))
    def test_new_request_after_closed_markers_has_same_group_but_new_token(self):
        before=self.card("ld05",0);after=self.card("ld05",2)
        self.assertEqual(before["id"],after["id"])
        self.assertNotEqual(before["state_token"],after["state_token"])
        self.assertEqual(clarification_cards(self.rec("ld05",1))["cards"],[])
    def test_source_reference_freshness_changes_without_rewriting_request(self):
        before=self.card("ld06",0);after=self.card("ld06",1)
        self.assertEqual(before["requests"],after["requests"])
        self.assertEqual(before["request_evidence_status"],"current_source")
        self.assertEqual(after["request_evidence_status"],"older_source")
        self.assertNotEqual(before["state_token"],after["state_token"])
    def test_unrelated_global_revision_does_not_invalidate_card(self):
        before=self.rec("ld08",0);after=self.rec("ld08",1)
        self.assertNotEqual(before["revision"],after["revision"])
        self.assertEqual(clarification_cards(before)["cards"][0]["state_token"],
                         clarification_cards(after)["cards"][0]["state_token"])
    def test_metadata_does_not_write_sqlite_or_accept_targeted_fact(self):
        record=self.rec("ld09",1)
        with tempfile.TemporaryDirectory()as d:
            store=SQLiteClinicalRecord(d+"/record.sqlite")
            with closing(sqlite3.connect(store.path))as db:
                db.execute("UPDATE clinical_record SET revision=?,payload=? WHERE id=1",(record["revision"],canonical(record)));db.commit()
            before=Path(store.path).read_bytes()
            for _ in range(3):
                view=record_view(store.read());self.assertEqual(view["active"],[])
                self.assertEqual(len(view["clarification_cards"]["cards"]),2)
            self.assertEqual(Path(store.path).read_bytes(),before)
            self.assertEqual(store.read(),record)
    def test_token_is_invariant_to_raw_request_order(self):
        record=self.rec("ld02",1);before=clarification_cards(record)["cards"][0]["state_token"]
        record["clarifications"].reverse()
        self.assertEqual(clarification_cards(record)["cards"][0]["state_token"],before)
    def test_no_request_evidence_does_not_claim_missing_proposal_evidence(self):
        record=self.rec("ld09",0);fact=copy.deepcopy(record["facts"][0]);fact["review_status"]="PROPOSED"
        record=apply_updates(record,dict(request_id="proposal-without-request-citation",expected_revision=record["revision"],
            operations=[dict(operation="REQUEST_CLARIFICATION",reason="manual_review_required",fact=fact)]),source=record["sources"][0])
        card=clarification_cards(record)["cards"][-1]
        self.assertEqual(card["request_evidence_status"],"no_evidence")
        self.assertTrue(card["requests"][0]["proposal"]["evidence"])
    def test_corrupted_citation_is_unverifiable_and_preserved(self):
        record=self.rec("ld01");record["clarifications"][0]["evidence"][0]["end_char"]+=1
        before=copy.deepcopy(record);cards=clarification_cards(record)["cards"]
        self.assertEqual(cards[0]["request_evidence_status"],"unverifiable")
        self.assertEqual(record,before)
    def test_another_version_of_an_already_old_source_changes_token(self):
        record=self.rec("ld06",1);before=clarification_cards(record)["cards"][0]
        source=copy.deepcopy(record["sources"][-1]);source["revision"]+=1
        for segment in source["segments"]:segment["revision"]+=1
        newer=apply_updates(record,dict(request_id="third-source-version",expected_revision=record["revision"],
            operations=[dict(operation="KEEP",reason="synthetic source registration")]),source=source)
        after=clarification_cards(newer)["cards"][0]
        self.assertEqual(before["request_evidence_status"],after["request_evidence_status"])
        self.assertEqual(after["request_evidence_status"],"older_source")
        self.assertNotEqual(before["state_token"],after["state_token"])
    def test_token_and_status_are_pure_repeatable_metadata(self):
        record=self.rec("ld03",1);before=copy.deepcopy(record)
        a=clarification_cards(record);b=clarification_cards(record)
        self.assertEqual(a,b);self.assertEqual(record,before)
        self.assertTrue(all(len(c["state_token"])==64 for c in a["cards"]))
    def test_boolean_revision_is_not_accepted_as_integer_provenance(self):
        record=self.rec("ld01")
        record["clarifications"][0]["evidence"][0]["source_revision"]=True
        before=copy.deepcopy(record);cards=clarification_cards(record)["cards"]
        self.assertEqual(len(cards),2)
        self.assertEqual(cards[0]["request_evidence_status"],"unverifiable")
        self.assertEqual(cards[0]["kind"],"existing")
        self.assertEqual(record,before)
if __name__=="__main__":unittest.main()
