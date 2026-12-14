import copy
import json
import tempfile
import unittest
from pathlib import Path
from backend.clinical_semantic_pipeline import process_dialogue,attach_to_three_sections
from backend.clinical_semantic_extraction import semantic_check
from backend.clinical_record_updates import validate_record,record_view,active_facts,apply_updates,empty_record
from backend.clinical_semantics import normalize_source,validate_fact

ROOT=Path(__file__).resolve().parents[1]
CORPUS=ROOT/"examples/family-answer-scope-v2"
def cases():return json.loads((CORPUS/"cases.json").read_text(encoding="utf-8"))["cases"]
def baseline(case):return json.loads((CORPUS/case["baseline"]).read_text(encoding="utf-8"))

class FamilyAnswerScopeTests(unittest.TestCase):
    def test_precommitted_diagnostic_and_fresh_controls(self):
        for c in cases():
            with self.subTest(case=c["id"]):
                r=process_dialogue(c["source"],concepts=[c["concept"]])
                if c["expected"]["abstain"]:
                    self.assertEqual(r["view"]["active"],[])
                    self.assertEqual(r["view"]["assessments"][0]["state"],"NOT_ASSESSED")
                    clarification=next(x for x in r["extraction"]["clarifications"] if x["code"]=="ambiguous_question_subject")
                    self.assertEqual({e["segment_id"] for e in clarification["evidence"]},{"q","a"})
                else:
                    self.assertEqual(len(r["view"]["active"]),1)
                    f=r["view"]["active"][0]
                    self.assertEqual((f["state"],f["subject"]),(c["expected"]["state"],c["expected"]["subject"]))
                    self.assertEqual(r["view"]["active"],baseline(c)["view"]["active"])
                    self.assertEqual(r["view"]["three_sections"],baseline(c)["view"]["three_sections"])
                    validate_fact(f,normalize_source(c["source"]))

    def test_cached_legacy_records_preserve_history_and_hide_unsupported_assignment(self):
        for c in cases():
            old=baseline(c)
            if not c["expected"]["abstain"] or not old["view"]["active"]:continue
            with self.subTest(case=c["id"]):
                record=old["record"];snapshot=copy.deepcopy(record)
                validate_record(record)
                after=process_dialogue(c["source"],record=record,concepts=[c["concept"]])
                self.assertEqual(record,snapshot)
                self.assertEqual(after["record"],snapshot)
                self.assertTrue(after["replayed"])
                self.assertEqual(after["view"]["active"],[])
                self.assertEqual(after["view"]["history"],record["facts"])
                self.assertEqual(after["view"]["audit"],record["events"])
                self.assertTrue(any(x["code"]=="ambiguous_question_subject" for x in after["view"]["clarifications"]))
                self.assertTrue(all(not rows for rows in after["view"]["three_sections"]["sections"].values()))
                self.assertEqual(record_view(record),after["view"])
                self.assertEqual(apply_updates(record,{}),record)

    def test_formal_new_set_cannot_accept_old_unsafe_fact(self):
        c=cases()[0];old=baseline(c);f=old["record"]["facts"][0]
        req=dict(request_id="new-unsafe",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        r=apply_updates(empty_record(),req,source=c["source"])
        self.assertIn(f["id"],r["pending_fact_ids"])
        self.assertEqual(active_facts(r),[])
        self.assertEqual(r["facts"][0],f)

    def test_explicit_self_question_with_family_subordinate_keeps_correct_own_fact(self):
        c=next(c for c in cases() if c["id"]=="d02")
        r=process_dialogue(c["source"],concepts=[c["concept"]])
        self.assertEqual(r["view"]["active"],baseline(c)["view"]["active"])
        self.assertEqual(r["view"]["active"][0]["subject"],"patient")

    def test_gap_review_does_not_promote_legacy_ambiguous_source(self):
        c=cases()[0];record=baseline(c)["record"]
        raw=dict(sections=dict(complaints=[],illness_history=[],life_history=[]),gaps=[dict(
            topic="Голоса",status="patient_does_not_know",evidence=[dict(segment_id="a",quote="Нет.")])])
        out=attach_to_three_sections(raw,c["source"],record=record,concepts=[c["concept"]])
        self.assertEqual(out["extraction_result"],raw)
        self.assertEqual(out["semantic_warnings"],[])
        self.assertFalse(out["export_ready"])
        self.assertTrue(out["requires_clinician_review"])
        self.assertEqual(semantic_check(record["facts"][0],normalize_source(c["source"])),"ambiguous_question_subject")

    def test_confirmed_legacy_fact_status_and_audit_are_not_overwritten(self):
        c=cases()[0];record=copy.deepcopy(baseline(c)["record"])
        record["facts"][0]["review_status"]="CONFIRMED"
        snapshot=copy.deepcopy(record)
        view=record_view(validate_record(record))
        self.assertEqual(view["active"],[])
        self.assertEqual(record,snapshot)
        self.assertEqual(view["history"][0]["review_status"],"CONFIRMED")

    def test_removed_legacy_fact_does_not_reopen_review(self):
        c=cases()[0];record=copy.deepcopy(baseline(c)["record"])
        record["removed_fact_ids"].append(record["facts"][0]["id"])
        self.assertFalse(any(x["code"]=="ambiguous_question_subject" for x in record_view(record)["clarifications"]))

    def test_existing_coverage_refresh_preserves_prefix_and_second_replay_is_idempotent(self):
        for c in cases():
            old=baseline(c)["record"];snapshot=copy.deepcopy(old)
            r=process_dialogue(c["source"],record=old,concepts=[c["concept"]])
            self.assertEqual(old,snapshot)
            for field in ["facts","assessments","events"]:
                self.assertEqual(r["record"][field][:len(old[field])],old[field])
            again=process_dialogue(c["source"],record=r["record"],concepts=[c["concept"]])
            self.assertTrue(again["replayed"])
            self.assertEqual(again["record"],r["record"])

    def test_explicit_relative_mood_is_not_treated_as_an_unframed_patient_reply(self):
        rows=json.loads((CORPUS/"explicit-relative-controls.json").read_text(encoding="utf-8"))["cases"]
        for c in rows:
            with self.subTest(case=c["id"]):
                src=dict(id=c["id"],synthetic=True,revision=1,segments=[
                    dict(id="q",speaker_id="doctor1",role="doctor",text=c["question"]),
                    dict(id="a",speaker_id="patient1",role="patient",text=c["answer"])])
                out=process_dialogue(src,concepts=[c["concept"]])
                self.assertEqual(len(out["view"]["active"]),1)
                self.assertEqual(out["view"]["active"][0]["subject"],c["subject"])
                self.assertEqual(out["view"]["three_sections"]["sections"]["complaints"],[])
                self.assertEqual(len(out["view"]["three_sections"]["sections"]["life_history"]),1)
