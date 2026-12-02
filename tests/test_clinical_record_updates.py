import copy
import tempfile
import unittest
from pathlib import Path
from backend.clinical_semantics import ClinicalContractError,make_fact,cite,normalize_source
from backend.clinical_semantic_extraction import extract_clinical_facts
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import (
    UpdateAuthority,empty_record,apply_updates,register_source,active_facts,record_view,SQLiteClinicalRecord,validate_record,
)
from tests.test_clinical_semantics import source,one

CLINICIAN=UpdateAuthority("synthetic-clinician","clinician",True,True)
def base(text="У меня есть приступы паники.",concept="panic_attacks"):
    src=source(text)
    result=process_dialogue(src,concepts=[concept])
    return result["record"],src

def append(src,text,question="Приступы паники были?"):
    result=copy.deepcopy(src);result["revision"]+=1
    n=len(result["segments"])
    result["segments"] += [dict(id="q"+str(n),speaker_id="doctor1",role="doctor",text=question),
                           dict(id="a"+str(n),speaker_id="patient1",role="patient",text=text)]
    return result
def request(record,operation,**kwargs):
    return dict(request_id="r"+str(record["revision"]+1),expected_revision=record["revision"],
                operations=[dict(operation=operation,**kwargs)])
def corrected_record():
    record,src=base()
    full=append(src,"Нет, вы меня неправильно поняли, приступов не было.")
    return process_dialogue(full,record=record,concepts=["panic_attacks"])["record"],full

class ClinicalRecordUpdateTests(unittest.TestCase):
    def test_missing_operations_and_empty_patch_keep_everything(self):
        record,_=base()
        for patch in [{},{"operations":[]},{"request_id":"empty","expected_revision":record["revision"]}]:
            self.assertEqual(apply_updates(record,patch),record)

    def test_null_or_unsupported_fields_cannot_clear_records(self):
        record,_=base();before=copy.deepcopy(record)
        for patch in [{"operations":None},{"facts":[]},{"allow_remove":True},{"operations":[{"operation":"SET"}]}]:
            with self.assertRaises(ClinicalContractError):apply_updates(record,patch)
        self.assertEqual(record,before)

    def test_keep_records_an_audit_event_without_changing_fact(self):
        record,_=base();fact=copy.deepcopy(record["facts"][0])
        updated=apply_updates(record,request(record,"KEEP",target_id=fact["id"]))
        self.assertEqual(updated["facts"][0],fact)
        self.assertEqual(updated["events"][-1]["operation"],"KEEP")

    def test_set_cannot_replace_existing_positive_with_negative(self):
        record,src=base()
        full=append(src,"Приступов паники нет.")
        updated=process_dialogue(full,record=record,concepts=["panic_attacks"])["record"]
        self.assertEqual(len(updated["facts"]),2)
        self.assertEqual(updated["facts"][0],record["facts"][0])
        self.assertTrue(updated["pending_fact_ids"])
        self.assertTrue(updated["clarifications"])
        self.assertEqual(record_view(updated)["three_sections"]["sections"]["complaints"],[])

    def test_unknown_does_not_clear_positive(self):
        record,src=base()
        full=append(src,"Не знаю, есть ли приступы паники.")
        updated=process_dialogue(full,record=record,concepts=["panic_attacks"])["record"]
        self.assertEqual(updated["facts"][0]["state"],"PRESENT")
        self.assertEqual(updated["facts"][-1]["state"],"UNKNOWN")
        self.assertTrue(updated["pending_fact_ids"])

    def test_not_assessed_does_not_negate_existing_symptom(self):
        record,_=base()
        other=source("Больше ничего не скажу.","Как проходит день?",revision=1);other["id"]="different-text"
        updated=process_dialogue(other,record=record,concepts=["panic_attacks"])["record"]
        self.assertEqual(updated["facts"],record["facts"])
        self.assertEqual(updated["assessments"][-1]["state"],"NOT_ASSESSED")

    def test_explicit_correction_keeps_original_and_new_value(self):
        original,_=base();updated,_=corrected_record()
        self.assertEqual(updated["facts"][0],original["facts"][0])
        last=updated["facts"][-1]
        self.assertEqual((last["state"],last["corrected_state"]),("CORRECTED","NEGATED"))
        self.assertEqual(last["supersedes_fact_id"],updated["facts"][0]["id"])
        self.assertEqual(active_facts(updated),[last])
        self.assertEqual(record_view(updated)["three_sections"]["sections"]["complaints"],[])
        self.assertEqual(updated["events"][-1]["operation"],"CORRECT")

    def test_repeated_correction_targets_active_successor(self):
        record,src=corrected_record()
        full=append(src,"Я ошибся, не помню, были ли панические атаки.")
        result=process_dialogue(full,record=record,concepts=["panic_attacks"])["record"]
        self.assertEqual(len(result["facts"]),3)
        latest=active_facts(result)[0]
        self.assertEqual(latest["corrected_state"],"UNKNOWN")
        self.assertEqual(latest["supersedes_fact_id"],record["facts"][-1]["id"])
        self.assertEqual(result["facts"][:2],record["facts"])

    def test_old_correction_target_cannot_be_reused(self):
        record,src=corrected_record()
        full=append(src,"Я ошибся, у меня есть приступы паники.")
        batch=extract_clinical_facts(full,concepts=["panic_attacks"],known_facts=active_facts(record),known_history=record["facts"])
        f=batch["facts"][0];f["supersedes_fact_id"]=record["facts"][0]["id"]
        with self.assertRaises(ClinicalContractError) as error:
            apply_updates(record,request(record,"CORRECT",target_id=f["supersedes_fact_id"],fact=f,reason="Explicit correction"),source=full)
        self.assertEqual(error.exception.code,"stale_target")

    def test_remove_latest_correction_never_resurrects_predecessor(self):
        record,_=corrected_record();before=copy.deepcopy(record["facts"])
        updated=apply_updates(record,request(record,"REMOVE",target_id=record["facts"][-1]["id"],reason="Synthetic authorized procedure"),authority=CLINICIAN)
        self.assertEqual(updated["facts"],before)
        self.assertEqual(active_facts(updated),[])
        self.assertEqual(updated["events"][-1]["operation"],"REMOVE")

    def test_remove_requires_trusted_out_of_band_permission_and_reason(self):
        record,_=base();target=record["facts"][0]["id"]
        for authority,reason in [(None,"reason"),(UpdateAuthority("d","clinician"),"reason"),(CLINICIAN,"")]:
            with self.assertRaises(ClinicalContractError):
                apply_updates(record,request(record,"REMOVE",target_id=target,reason=reason),authority=authority)
        self.assertEqual(record["removed_fact_ids"],[])

    def test_request_cannot_authorize_its_own_removal(self):
        record,_=base()
        patch=request(record,"REMOVE",target_id=record["facts"][0]["id"],reason="delete")
        patch["allow_remove"]=True
        with self.assertRaises(ClinicalContractError):apply_updates(record,patch)

    def test_confirmed_fact_cannot_be_automatically_rewritten(self):
        raw=source("У меня есть приступы паники.")
        batch=extract_clinical_facts(raw,concepts=["panic_attacks"]);fact=batch["facts"][0]
        fact["review_status"]="CONFIRMED"
        record=apply_updates(empty_record(),request(empty_record(),"SET",fact=fact),source=raw,authority=CLINICIAN)
        full=append(raw,"Нет, вы меня неправильно поняли, приступов не было.")
        updated=process_dialogue(full,record=record,concepts=["panic_attacks"])["record"]
        self.assertEqual(updated["facts"],record["facts"])
        self.assertEqual(updated["clarifications"][-1]["code"],"protected_review")
        self.assertEqual(updated["clarifications"][-1]["proposal"]["corrected_state"],"NEGATED")

    def test_automatic_input_cannot_mark_fact_clinician_confirmed(self):
        fact,src=one("Приступов паники никогда не было.")
        fact["review_status"]="CONFIRMED"
        with self.assertRaises(ClinicalContractError):
            apply_updates(empty_record(),request(empty_record(),"SET",fact=fact),source=src)

    def test_stale_record_revision_and_request_id_collision_rejected(self):
        record,_=base()
        stale=request(record,"KEEP");stale["expected_revision"]=0
        with self.assertRaises(ClinicalContractError):apply_updates(record,stale)
        first=request(record,"KEEP");updated=apply_updates(record,first)
        changed=copy.deepcopy(first);changed["operations"][0]["reason"]="different content"
        with self.assertRaises(ClinicalContractError):apply_updates(updated,changed)

    def test_identical_request_replay_is_idempotent_before_revision_check(self):
        record,_=base();patch=request(record,"KEEP")
        updated=apply_updates(record,patch)
        self.assertEqual(apply_updates(updated,patch),updated)

    def test_invalid_second_operation_rolls_back_whole_batch_in_memory(self):
        record,_=base();snapshot=copy.deepcopy(record)
        patch=request(record,"KEEP")
        patch["operations"].append(dict(operation="REMOVE",target_id=record["facts"][0]["id"],reason="no grant"))
        with self.assertRaises(ClinicalContractError):apply_updates(record,patch)
        self.assertEqual(record,snapshot)

    def test_past_and_current_facts_coexist_without_rewriting_history(self):
        record,src=base("В 2020 году были приступы паники.")
        full=append(src,"Сейчас приступов паники нет.")
        updated=process_dialogue(full,record=record,concepts=["panic_attacks"])["record"]
        self.assertFalse(updated["clarifications"])
        self.assertEqual({f["temporal"]["scope"] for f in active_facts(updated)},{"PAST","CURRENT"})
        self.assertEqual(record_view(updated)["three_sections"]["sections"]["complaints"],[])

    def test_never_denial_contradicts_documented_history(self):
        record,src=base("В 2020 году были приступы паники.")
        full=append(src,"Приступов паники никогда не было.")
        updated=process_dialogue(full,record=record,concepts=["panic_attacks"])["record"]
        self.assertTrue(updated["clarifications"])
        self.assertEqual(len(updated["facts"]),2)
        self.assertEqual(updated["facts"][0],record["facts"][0])

    def test_append_event_does_not_accept_unmarked_current_overwrite(self):
        f,src=one("У меня есть приступы паники.")
        with self.assertRaises(ClinicalContractError):
            apply_updates(empty_record(),request(empty_record(),"APPEND_EVENT",fact=f),source=src)

    def test_forged_present_from_negative_quote_is_rejected(self):
        f,src=one("Приступов паники никогда не было.");f["state"]="PRESENT"
        with self.assertRaises(ClinicalContractError) as error:
            apply_updates(empty_record(),request(empty_record(),"SET",fact=f),source=src)
        self.assertEqual(error.exception.code,"polarity_mismatch")

    def test_literal_but_unsupported_interpretation_is_pending_not_active(self):
        src=normalize_source(source("Панические атаки у меня как-то странно проявлялись."))
        f=make_fact(src,concept="panic_attacks",domain="panic",text=src["segments"][1]["text"],state="PRESENT",
                    evidence=[cite(src,"a",src["segments"][1]["text"])],temporal_scope="CURRENT")
        updated=apply_updates(empty_record(),request(empty_record(),"SET",fact=f),source=src)
        self.assertEqual(active_facts(updated),[])
        self.assertEqual(updated["pending_fact_ids"],[f["id"]])

    def test_role_revision_invalidates_projection_without_deleting_history(self):
        record,src=base()
        changed=copy.deepcopy(src);changed["revision"]=2
        changed["segments"][1].update(role="doctor",speaker_id="doctor1",revision=2)
        updated=register_source(record,changed,expected_revision=record["revision"])
        self.assertEqual(updated["facts"],record["facts"])
        self.assertEqual(active_facts(updated),[])
        self.assertTrue(any(c["code"]=="stale_source" for c in record_view(updated)["clarifications"]))

    def test_source_revision_collision_and_segment_rollback_rejected(self):
        record,src=base()
        bad=copy.deepcopy(src);bad["segments"][1]["text"]="Нет."
        with self.assertRaises(ClinicalContractError):register_source(record,bad,expected_revision=record["revision"])
        changed=copy.deepcopy(src);changed["revision"]=2;changed["segments"][1].update(text="Нет.",revision=2)
        newer=register_source(record,changed,expected_revision=record["revision"])
        rollback=copy.deepcopy(src);rollback["revision"]=3
        with self.assertRaises(ClinicalContractError):register_source(newer,rollback,expected_revision=newer["revision"])

    def test_same_segment_version_cannot_silently_change_speaker(self):
        record,src=base();bad=copy.deepcopy(src);bad["revision"]=2
        bad["segments"][1].update(role="relative",speaker_id="relative1")
        with self.assertRaises(ClinicalContractError):register_source(record,bad,expected_revision=record["revision"])

    def test_correction_cycle_rejected(self):
        record,_=corrected_record()
        bad=copy.deepcopy(record)
        first=bad["facts"][0]
        first.update(state="CORRECTED",corrected_state="PRESENT",supersedes_fact_id=bad["facts"][1]["id"])
        with self.assertRaises(ClinicalContractError):validate_record(bad)

    def test_loaded_record_polarity_cannot_be_changed_without_correction(self):
        record,_=base("Приступов паники никогда не было.")
        record["facts"][0]["state"]="PRESENT"
        with self.assertRaises(ClinicalContractError):validate_record(record)

    def test_coverage_cannot_claim_no_mention_when_source_confirms_symptom(self):
        src=normalize_source(source("У меня есть приступы паники."))
        f=make_fact(src,concept="panic_attacks",domain="panic",text="Нет сведений.",
                    state="NOT_ASSESSED",assessment_reason="NO_MENTION")
        with self.assertRaises(ClinicalContractError):
            apply_updates(empty_record(),request(empty_record(),"SET",fact=f),source=src)

    def test_automatic_correction_does_not_silently_resolve_other_conflicting_report(self):
        original,src=base()
        full=append(src,"Приступов паники нет.")
        conflicted=process_dialogue(full,record=original,concepts=["panic_attacks"])["record"]
        third=append(full,"Я ошибся, у меня есть приступы паники.")
        batch=extract_clinical_facts(third,concepts=["panic_attacks"],known_facts=active_facts(conflicted,include_conflicted=True),known_history=conflicted["facts"])
        f=batch["facts"][0]
        updated=apply_updates(conflicted,request(conflicted,"CORRECT",target_id=f["supersedes_fact_id"],fact=f,reason="Explicit correction"),source=third)
        self.assertTrue(any(not c["resolved"] for c in updated["clarifications"]))
        self.assertEqual(active_facts(updated),[])

    def test_old_nonassessment_is_history_after_information_arrives(self):
        src=source("Больше ничего не скажу.","Как проходит день?")
        initial=process_dialogue(src,concepts=["panic_attacks"])["record"]
        full=append(src,"У меня есть приступы паники.")
        updated=process_dialogue(full,record=initial,concepts=["panic_attacks"])["record"]
        view=record_view(updated)
        self.assertEqual(len(view["active"]),1)
        self.assertEqual(view["assessments"],[])
        self.assertTrue(view["assessment_history"])

    def test_set_target_and_unknown_clarification_target_are_rejected(self):
        record,src=base()
        f=record["facts"][0]
        with self.assertRaises(ClinicalContractError):
            apply_updates(record,request(record,"SET",fact=f,target_id=f["id"]))
        with self.assertRaises(ClinicalContractError):
            apply_updates(record,request(record,"REQUEST_CLARIFICATION",target_id="missing",reason="review"))

    def test_blank_removal_reason_is_not_an_authorized_procedure(self):
        record,_=base()
        with self.assertRaises(ClinicalContractError):
            apply_updates(record,request(record,"REMOVE",target_id=record["facts"][0]["id"],reason="   "),authority=CLINICIAN)

    def test_clinician_can_correct_record_without_patient_saying_correction_marker(self):
        record,src=base()
        full=append(src,"Приступов паники нет.")
        batch=extract_clinical_facts(full,concepts=["panic_attacks"],known_facts=active_facts(record),known_history=record["facts"])
        f=batch["facts"][0]
        f.update(state="CORRECTED",corrected_state="NEGATED",supersedes_fact_id=record["facts"][0]["id"])
        patch=request(record,"CORRECT",target_id=f["supersedes_fact_id"],fact=f,reason="Explicit clinician correction of earlier record")
        with self.assertRaises(ClinicalContractError):apply_updates(record,patch,source=full)
        updated=apply_updates(record,patch,source=full,authority=CLINICIAN)
        self.assertEqual(active_facts(updated)[0]["corrected_state"],"NEGATED")
        self.assertEqual(updated["facts"][0],record["facts"][0])
        validate_record(updated)

    def test_sqlite_durable_replay_atomic_rollback_and_concurrency(self):
        with tempfile.TemporaryDirectory() as tmp:
            db=SQLiteClinicalRecord(Path(tmp)/"synthetic.sqlite")
            raw=source("Приступов паники никогда не было.")
            batch=extract_clinical_facts(raw,concepts=["panic_attacks"]);f=batch["facts"][0]
            patch=request(empty_record(),"SET",fact=f)
            first=db.apply(patch,source=raw)
            self.assertEqual(SQLiteClinicalRecord(Path(tmp)/"synthetic.sqlite").read(),first)
            self.assertEqual(db.apply(patch,source=raw),first)
            bad=request(first,"KEEP");bad["operations"].append(dict(operation="REMOVE",target_id=f["id"],reason="not authorized"))
            with self.assertRaises(ClinicalContractError):db.apply(bad)
            self.assertEqual(db.read(),first)
            stale=request(first,"KEEP")
            updated=db.apply(stale)
            other=copy.deepcopy(stale);other["request_id"]="concurrent-other"
            with self.assertRaises(ClinicalContractError):db.apply(other)
            self.assertEqual(db.read(),updated)
