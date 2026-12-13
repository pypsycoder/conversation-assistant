import copy
import json
import unittest
from pathlib import Path
from backend.clinical_semantics import normalize_source,validate_fact
from backend.clinical_gap_review import gap_state_warnings
from backend.clinical_semantic_pipeline import attach_to_three_sections,process_dialogue
from tests.test_clinical_semantics import source
from tests.test_clinical_record_updates import CLINICIAN

ROOT=Path(__file__).resolve().parents[1]

def result(src,topic="Голоса",status="patient_does_not_know",quote=None):
    answer=src["segments"][-1]
    return dict(sections=dict(complaints=[],illness_history=[],life_history=[]),
        gaps=[dict(topic=topic,status=status,evidence=[dict(segment_id=answer["id"],quote=quote or answer["text"])])])

def warnings(out):return [w for w in out["semantic_warnings"] if w["code"]=="gap_unknown_contradicts_cited_state"]

class ClinicalGapReviewTests(unittest.TestCase):
    def test_precommitted_positive_and_protected_scenarios(self):
        cases=json.loads((ROOT/"examples/gap-state-v1/offline-cases.json").read_text(encoding="utf-8"))["cases"]
        for c in cases:
            with self.subTest(case=c["id"]):
                src=source(c["answer"],"Что хотите сообщить?")
                options=c["options"];answer=src["segments"][-1]
                if "role" in options:
                    answer["role"]=options["role"];answer["speaker_id"]=options["role"]+"2"
                if "role_confirmed" in options:answer["role_confirmed"]=options["role_confirmed"]
                raw=result(src,c["topic"],options.get("status","patient_does_not_know"),options.get("quote"))
                snapshot=copy.deepcopy((src,raw))
                before=process_dialogue(src)
                out=attach_to_three_sections(raw,src)
                self.assertEqual(bool(warnings(out)),c["warning"])
                self.assertEqual((src,raw),snapshot)
                self.assertEqual(out["extraction_result"],raw)
                self.assertEqual(out["clinical_record"],before["record"])
                self.assertEqual(out["clinical_view"],before["view"])
                self.assertFalse(out["export_ready"])
                self.assertTrue(out["requires_clinician_review"])
                for w in warnings(out):
                    for fid in w["fact_ids"]:
                        fact=next(f for f in out["clinical_view"]["active"] if f["id"]==fid)
                        validate_fact(fact,normalize_source(src))
                        self.assertTrue(all(e in w["evidence"] for e in fact["evidence"]))

    def test_replay_does_not_change_record_or_duplicate_warning(self):
        src=source("Голосов нет.");raw=result(src)
        first=attach_to_three_sections(raw,src)
        replay=attach_to_three_sections(raw,src,record=first["clinical_record"])
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["clinical_record"],first["clinical_record"])
        self.assertEqual(warnings(replay),warnings(first))
        self.assertEqual(len(warnings(first)),1)

    def test_old_source_revision_cannot_certify_current_gap(self):
        src=source("Голосов нет.");old=process_dialogue(src)
        newer=source("Голосов нет.",revision=2)
        self.assertEqual(gap_state_warnings(result(newer)["gaps"],normalize_source(newer),old["view"]["active"]),[])

    def test_question_context_is_linked_and_topic_time_modifier_abstains(self):
        src=source("Нет.","Есть ли сейчас мысли о самоубийстве?")
        raw=result(src,"Мысли о самоубийстве")
        raw["gaps"][0]["evidence"].insert(0,dict(segment_id="q",quote=src["segments"][0]["text"]))
        out=attach_to_three_sections(raw,src)
        self.assertEqual(len(warnings(out)),1)
        self.assertEqual({e["kind"] for e in warnings(out)[0]["evidence"]},{"context","support"})
        raw["gaps"][0]["topic"]="Мысли о самоубийстве в прошлом"
        self.assertEqual(warnings(attach_to_three_sections(raw,src)),[])

    def test_multiple_patient_utterances_with_different_times_abstain(self):
        src=source("Голосов нет.")
        src["segments"].append(dict(id="a2",role="patient",speaker_id="patient1",text="Не знаю, были ли голоса."))
        raw=result(src)
        raw["gaps"][0]["evidence"].append(dict(segment_id="a",quote="Голосов нет."))
        self.assertEqual(warnings(attach_to_three_sections(raw,src)),[])

    def test_repeated_corrections_preserve_audit_and_use_only_active_state(self):
        src=source("У меня есть голоса. Нет, вы меня неправильно поняли, голосов нет. Исправляю: у меня есть голоса.")
        out=attach_to_three_sections(result(src),src,authority=CLINICIAN)
        self.assertEqual(warnings(out),[])
        self.assertEqual(len(out["clinical_record"]["facts"]),3)
        self.assertEqual(len(out["clinical_view"]["active"]),1)
        self.assertEqual(out["clinical_view"]["active"][0]["corrected_state"],"PRESENT")

    def test_current_correction_negative_warns_with_history_retained(self):
        src=source("У меня есть голоса.")
        src["segments"].append(dict(id="a2",role="patient",speaker_id="patient1",text="Нет, вы меня неправильно поняли, голосов нет."))
        out=attach_to_three_sections(result(src),src,authority=CLINICIAN)
        self.assertEqual(len(warnings(out)),1)
        self.assertEqual(warnings(out)[0]["cited_states"][0]["state"],"NEGATED")
        self.assertEqual(len(out["clinical_record"]["facts"]),2)

    def test_invalid_source_quote_is_rejected_not_repaired(self):
        src=source("Голосов нет.");raw=result(src,quote="Голоса есть.")
        with self.assertRaises(ValueError):attach_to_three_sections(raw,src)

    def test_no_assessment_is_not_a_known_negative(self):
        src=source("Я не готов это обсуждать.")
        out=attach_to_three_sections(result(src),src)
        self.assertEqual(warnings(out),[])
        self.assertEqual(out["clinical_view"]["active"],[])

    def test_unrecognized_persisted_fact_is_not_literal_source_proof(self):
        src=source("Голосов нет.");analysis=process_dialogue(src)
        facts=copy.deepcopy(analysis["view"]["active"])
        different=source("Это требует уточнения.")
        from backend.clinical_semantics import source_ref,cite
        normalized=normalize_source(different)
        facts[0]["source"]=source_ref(normalized)
        facts[0]["evidence"]=[cite(normalized,"a",different["segments"][-1]["text"])]
        self.assertEqual(gap_state_warnings(result(different)["gaps"],normalized,facts),[])
