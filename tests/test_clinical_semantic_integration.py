import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from backend.clinical_semantics import ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantic_extraction import extract_clinical_facts
from backend.clinical_record_updates import empty_record,apply_updates,active_facts,proposals,SQLiteClinicalRecord
from backend.three_sections import with_clinical_semantics,provenance_errors,link_sources
from tests.test_clinical_semantics import source
from tests.test_clinical_record_updates import base,append,request,CLINICIAN

class ClinicalSemanticIntegrationTests(unittest.TestCase):
    def test_existing_three_sections_and_input_objects_preserved(self):
        src=source("У меня есть приступы паники.")
        legacy=dict(sections=dict(complaints=[dict(text="Приступы паники.",evidence=[dict(segment_id="a",quote=src["segments"][1]["text"])])],
                                  illness_history=[],life_history=[]),gaps=[])
        snapshot=copy.deepcopy((src,legacy))
        combined=with_clinical_semantics(legacy,src,concepts=["panic_attacks"])
        self.assertEqual(combined["extraction_result"],legacy)
        self.assertEqual((src,legacy),snapshot)
        self.assertFalse(combined["export_ready"])
        self.assertTrue(combined["requires_clinician_review"])
        self.assertEqual(provenance_errors(combined["extraction_result"],src),[])
        self.assertEqual(combined["clinical_view"]["active"][0]["state"],"PRESENT")

    def test_negative_legacy_complaint_is_flagged_and_semantic_projection_is_safe(self):
        src=source("Приступов паники никогда не было.")
        legacy=dict(sections=dict(complaints=[dict(text="Приступы паники.",evidence=[dict(segment_id="a",quote=src["segments"][1]["text"])])],
                                  illness_history=[],life_history=[]),gaps=[])
        result=with_clinical_semantics(legacy,src,concepts=["panic_attacks"])
        self.assertTrue(result["semantic_warnings"])
        self.assertEqual(result["clinical_view"]["three_sections"]["sections"]["complaints"],[])
        self.assertEqual(result["extraction_result"],legacy)

    def test_three_section_fixture_with_all_sections_keeps_every_row(self):
        src=source("У меня есть приступы паники. В 2020 году были приступы паники. У мамы есть приступы паники.","Что вы хотите сообщить?")
        quotes=src["segments"][1]["text"].split(". ")
        quotes=[q if q.endswith(".") else q+"." for q in quotes]
        legacy=dict(sections={name:[dict(text=q,evidence=[dict(segment_id="a",quote=q)])] for name,q in zip(
            ["complaints","illness_history","life_history"],quotes)},gaps=[])
        out=with_clinical_semantics(legacy,src,concepts=["panic_attacks"])
        self.assertEqual(out["extraction_result"],legacy)
        self.assertEqual({name:len(rows) for name,rows in out["clinical_view"]["three_sections"]["sections"].items()},
                         dict(complaints=1,illness_history=2,life_history=1))

    def test_legacy_complaint_with_unconfirmed_role_is_not_silently_certified(self):
        src=source("У меня есть приступы паники.")
        src["segments"][1]["role_confirmed"]=False
        legacy=dict(sections=dict(complaints=[dict(text="Приступы паники.",evidence=[dict(segment_id="a",quote=src["segments"][1]["text"])])],
                                  illness_history=[],life_history=[]),gaps=[])
        result=with_clinical_semantics(legacy,src,concepts=["panic_attacks"])
        self.assertEqual(result["clinical_view"]["active"],[])
        self.assertTrue(any(w["code"]=="unverified_complaint_semantics" for w in result["semantic_warnings"]))
        self.assertFalse(result["export_ready"])

    def test_invalid_old_extraction_not_silently_repaired(self):
        src=source("Нет.")
        invalid=dict(sections=dict(complaints=[dict(text="Есть паника.",evidence=[dict(segment_id="missing",quote="Нет.")])],
                                  illness_history=[],life_history=[]),gaps=[])
        with self.assertRaises(ValueError):with_clinical_semantics(invalid,src)

    def test_cli_extract_and_update_missing_field_keep_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);src=root/"source.json";result=root/"extracted.json";patch=root/"patch.json";after=root/"after.json"
            src.write_text(json.dumps(source("Приступов паники никогда не было."),ensure_ascii=False),encoding="utf-8")
            patch.write_text("{}",encoding="utf-8")
            r=subprocess.run([sys.executable,"-B","-m","backend.clinical_semantic_cli","extract","--source",str(src),
                              "--concept","panic_attacks","--output",str(result)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            before=json.loads(result.read_text(encoding="utf-8"))
            r=subprocess.run([sys.executable,"-B","-m","backend.clinical_semantic_cli","update","--record",str(result),
                              "--request",str(patch),"--output",str(after)],capture_output=True,text=True)
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(after.read_text(encoding="utf-8"))["record"],before["record"])

    def test_cli_existing_output_never_changes_sqlite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);db=SQLiteClinicalRecord(root/"record.sqlite")
            before=db.read();output=root/"existing.json";output.write_text("preserved",encoding="utf-8")
            patch=root/"patch.json";patch.write_text(json.dumps(request(before,"KEEP")),encoding="utf-8")
            r=subprocess.run([sys.executable,"-B","-m","backend.clinical_semantic_cli","sqlite-update","--database",db.path,
                              "--request",str(patch),"--output",str(output)],capture_output=True,text=True)
            self.assertNotEqual(r.returncode,0)
            self.assertEqual(output.read_text(encoding="utf-8"),"preserved")
            self.assertEqual(db.read(),before)

    def test_context_must_be_whole_adjacent_single_topic_question(self):
        for question,fragment,extra in [
            ("Как вы спите?","Как вы спите?",False),
            ("Были ли панические атаки? Как вы спите?","Были ли панические атаки?",False),
            ("Были ли панические атаки?","Были ли панические атаки?",True),
        ]:
            from backend.clinical_semantics import normalize_source,make_fact,cite
            src=source("Раньше были приступы, последние три месяца их нет.",question)
            if extra:src["segments"].insert(1,dict(id="extra",role="doctor",speaker_id="doctor1",text="Как вы спите?"))
            src=normalize_source(src)
            f=make_fact(src,concept="panic_attacks",domain="panic",text=src["segments"][-1]["text"],state="RESOLVED",
                temporal_scope="PAST_TO_CURRENT",temporal_text="последние три месяца",
                evidence=[cite(src,"a",src["segments"][-1]["text"]),cite(src,"q",fragment,kind="context")])
            updated=apply_updates(empty_record(),request(empty_record(),"APPEND_EVENT",fact=f),source=src)
            self.assertEqual(active_facts(updated),[])

    def test_wrong_semantic_domain_cannot_bypass_complaint_safety(self):
        src=source("У меня есть приступы паники.")
        f=extract_clinical_facts(src,concepts=["panic_attacks"])["facts"][0];f["domain"]="medication"
        with self.assertRaises(ClinicalContractError):
            apply_updates(empty_record(),request(empty_record(),"SET",fact=f),source=src)

    def test_reviewed_corrections_protected_across_priority_domains(self):
        cases=[
            ("medication_use","Принимаю сертралин 50 мг.","Я ошибся, не принимаю сертралин."),
            ("drug_allergy","У меня аллергия на амоксициллин.","Я ошибся, у меня нет аллергии на амоксициллин."),
            ("suicidal_thoughts","У меня есть мысли о самоубийстве.","Я ошибся, мыслей о самоубийстве нет."),
            ("voices","Слышу голоса, когда никого нет.","Я ошибся, голоса не слышу."),
            ("low_mood","Сниженное настроение.","Я ошибся, сниженного настроения нет."),
        ]
        for concept,positive,correction in cases:
            with self.subTest(concept=concept):
                src=source(positive,"Что вы хотите сообщить?")
                f=extract_clinical_facts(src,concepts=[concept])["facts"][0];f["review_status"]="CONFIRMED"
                record=apply_updates(empty_record(),request(empty_record(),"SET",fact=f),source=src,authority=CLINICIAN)
                full=append(src,correction,"Что вы хотите исправить?")
                batch=extract_clinical_facts(full,concepts=[concept],known_facts=active_facts(record),known_history=record["facts"])
                patch=proposals(batch,record,"correction")
                automatic=apply_updates(record,patch,source=full)
                self.assertEqual(automatic["facts"],record["facts"])
                self.assertTrue(any(c["code"]=="protected_review" for c in automatic["clarifications"]))
                authorized=apply_updates(record,patch,source=full,authority=CLINICIAN)
                self.assertEqual(active_facts(authorized)[0]["corrected_state"],"NEGATED")
                self.assertEqual(authorized["facts"][0],record["facts"][0])

    def test_drug_identity_correction_requires_explicit_clinician_grant(self):
        record,src=base("Принимаю сертралин 50 мг.","medication_use")
        full=append(src,"Я ошибся, принимаю пароксетин 20 мг.","Что вы хотите исправить?")
        batch=extract_clinical_facts(full,concepts=["medication_use"],known_facts=active_facts(record),known_history=record["facts"])
        f=batch["facts"][0]
        self.assertIsNone(f["supersedes_fact_id"])
        f["supersedes_fact_id"]=record["facts"][0]["id"]
        patch=request(record,"CORRECT",target_id=f["supersedes_fact_id"],fact=f,reason="Explicit clinician object correction")
        with self.assertRaises(ClinicalContractError):apply_updates(record,patch,source=full)
        corrected=apply_updates(record,patch,source=full,authority=CLINICIAN)
        self.assertEqual(active_facts(corrected)[0]["qualifier"],"пароксетин")
        self.assertEqual(corrected["facts"][0]["qualifier"],"сертралин")
        self.assertTrue(corrected["events"][-1]["permissions"]["allow_reviewed_changes"])
