"""Persisted refresh preserves provenance, held decisions and durable CAS."""
import copy,json,sqlite3,tempfile,unittest
from contextlib import closing
from backend.nightly_research import read
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import SQLiteClinicalRecord
from backend.clinical_semantics import ClinicalContractError,canonical
from scripts.evaluate_partial_refresh import evaluate

class PartialRefreshTests(unittest.TestCase):
    def setUp(self):
        self.fixtures=read("examples/clinical-partial-refresh-v1/cases.json")
        self.snapshots=read("examples/clinical-partial-refresh-v1/legacy-snapshots.json")
    def test_diagnostic_full_facts_sections_and_idempotence(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","clinical",30)
        self.assertEqual(r["stored_metrics"],dict(TP=16,FP=0,FN=0))
        self.assertEqual(r["active_metrics"],r["stored_metrics"])
        self.assertEqual(r["covered_required_sections"],r["required_sections"])
        self.assertEqual(r["repeated_stable"],8)
    def test_diagnostic_held_removed_corrected_and_pending_controls(self):
        r=evaluate(self.fixtures,self.snapshots,"diagnostic","controls",30)
        self.assertEqual(r["passed"],r["sample_size"])
    def test_sqlite_refresh_commits_once_and_stale_revision_rolls_back(self):
        c=self.fixtures["cases"][0];before=self.snapshots["records"][c["id"]]
        result=process_dialogue(c["source"],record=before,concepts=c["concepts"])
        with tempfile.TemporaryDirectory() as d:
            store=SQLiteClinicalRecord(d+"/record.sqlite")
            with closing(sqlite3.connect(store.path)) as db:
                db.execute("UPDATE clinical_record SET revision=?,payload=? WHERE id=1",
                           (before["revision"],canonical(before)))
                db.commit()
            self.assertEqual(store.apply(result["request"],source=c["source"]),result["record"])
            self.assertEqual(store.apply(result["request"],source=c["source"]),result["record"])
            stale=copy.deepcopy(result["request"]);stale["request_id"]="different-stale-refresh"
            with self.assertRaises(ClinicalContractError):
                store.apply(stale,source=c["source"])
            self.assertEqual(store.read(),result["record"])
    def test_input_snapshot_remains_unchanged(self):
        c=self.fixtures["cases"][1];record=self.snapshots["records"][c["id"]]
        original=copy.deepcopy(record)
        process_dialogue(c["source"],record=record,concepts=c["concepts"])
        self.assertEqual(record,original)
