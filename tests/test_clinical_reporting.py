"""Regression checks for explicit reported-text framing; synthetic text only."""
import copy
import unittest
from backend.nightly_research import read
from backend.clinical_semantics import normalize_source,cite,make_fact,ClinicalContractError
from backend.clinical_semantic_extraction import extract_clinical_facts,semantic_check
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates,UpdateAuthority

FIXTURES="examples/clinical-semantic-reporting-v1/cases.json"

class ClinicalReportingTests(unittest.TestCase):
    def diagnostic(self):
        return [c for c in read(FIXTURES)["cases"] if c["id"] in {"sd01","sd02","sd03","sd04","sd05","sd06"}]

    def test_explicit_report_is_preserved_as_clarification_not_patient_fact(self):
        for case in self.diagnostic():
            with self.subTest(case=case["id"]):
                original=copy.deepcopy(case["source"])
                r=process_dialogue(case["source"],concepts=case["concepts"])
                self.assertEqual(r["extraction"]["facts"],[])
                self.assertEqual(r["view"]["active"],[])
                self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])
                self.assertTrue(r["view"]["clarifications"])
                c=r["view"]["clarifications"][0]
                self.assertEqual(c["evidence"][0]["quote"],case["source"]["segments"][1]["text"])
                self.assertEqual(r["record"]["sources"][0]["segments"][1]["text"],original["segments"][1]["text"])
                self.assertEqual(case["source"],original)
                self.assertEqual(r["view"]["assessments"][0]["assessment_reason"],"UNRESOLVED_MENTION")

    def forged_report_fact(self):
        src=normalize_source(self.diagnostic()[0]["source"])
        quote="Голоса есть."
        fact=make_fact(src,concept="voices",domain="psychotic",text=quote,
            state="PRESENT",evidence=[cite(src,"a",quote)],temporal_scope="CURRENT")
        return src,fact

    def test_update_cannot_strip_reporting_frame_by_submitting_inner_quote(self):
        src,f=self.forged_report_fact()
        self.assertEqual(semantic_check(f,src),"reported_context_mismatch")
        record=empty_record();snapshot=copy.deepcopy(record)
        request=dict(request_id="reported-set",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError) as caught:apply_updates(record,request,source=src)
        self.assertEqual(caught.exception.code,"reported_context_mismatch")
        self.assertEqual(record,snapshot)

    def test_clinician_permission_does_not_invent_direct_support(self):
        src,f=self.forged_report_fact()
        request=dict(request_id="reported-clinician-set",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError):
            apply_updates(empty_record(),request,source=src,
                authority=UpdateAuthority(actor_id="synthetic-clinician",role="clinician",allow_reviewed_changes=True))

    def test_reading_books_is_not_reading_a_clinical_record(self):
        src=copy.deepcopy(self.diagnostic()[0]["source"])
        src["segments"][1]["text"]="Я читаю книги. Сейчас слышу голоса."
        r=process_dialogue(src,concepts=["voices"])
        self.assertEqual(len(r["view"]["active"]),1)
        self.assertEqual(r["view"]["active"][0]["state"],"PRESENT")

    def test_unrelated_leading_sentence_keeps_current_symptom_and_time(self):
        src=copy.deepcopy(self.diagnostic()[0]["source"])
        src["segments"][1]["text"]="Мне сложно об этом говорить. Сейчас слышу голоса."
        r=process_dialogue(src,concepts=["voices"])
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],f["temporal"]["scope"],f["temporal"]["text"]),("PRESENT","CURRENT","Сейчас"))

    def test_framed_answer_does_not_leak_question_to_next_utterance(self):
        src=copy.deepcopy(self.diagnostic()[0]["source"])
        src["segments"][0]["text"]="Есть ли голоса?"
        src["segments"].append(dict(id="a2",speaker_id="patient1",role="patient",text="Да."))
        r=process_dialogue(src,concepts=["voices"])
        self.assertEqual(r["view"]["active"],[])

    def test_report_clarification_replay_is_idempotent(self):
        c=self.diagnostic()[0]
        first=process_dialogue(c["source"],concepts=c["concepts"])
        replay=process_dialogue(c["source"],concepts=c["concepts"],record=first["record"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(first["record"],replay["record"])

    def test_report_mentions_remain_separate_from_absent_topic(self):
        c=copy.deepcopy(self.diagnostic()[0])
        b=extract_clinical_facts(c["source"],concepts=["voices","panic_attacks"])
        reasons={f["concept"]:f["assessment_reason"] for f in b["assessments"]}
        self.assertEqual(reasons,dict(voices="UNRESOLVED_MENTION",panic_attacks="NO_MENTION"))

if __name__=="__main__":unittest.main()
