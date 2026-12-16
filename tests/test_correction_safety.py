import copy
import json
import unittest
from pathlib import Path
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import record_view,validate_record,active_facts,apply_updates,empty_record
from backend.clinical_semantics import normalize_source
from tests.test_clinical_record_updates import CLINICIAN,request
from backend.clinical_semantic_extraction import extract_clinical_facts
ROOT=Path(__file__).resolve().parents[1]
def src(*answers):
 return dict(id="correction-safety-synthetic",synthetic=True,revision=1,segments=[
  dict(id="a"+str(i),speaker_id="patient1",role="patient",text=a) for i,a in enumerate(answers)])
def meds(result):return [f for f in result["view"]["active"] if f["concept"]=="medication_use"]
class CorrectionSafetyTests(unittest.TestCase):
 def test_reported_sertraline_bug_replaced_without_losing_original(self):
  source=json.loads((ROOT/"examples/manual-ten-v1/t05.source.json").read_text(encoding="utf-8"))
  r=process_dialogue(source)
  self.assertEqual(meds(r)[0]["attributes"]["dose"],"50 мг")
  self.assertEqual(meds(r)[0]["state"],"CORRECTED")
  self.assertTrue(any(f["attributes"].get("dose")=="100 мг" for f in r["view"]["history"]))
 def test_legacy_read_withholds_outdated_dose_before_refresh(self):
  old=json.loads((ROOT/"reports/evidence/manual-ten-2026-12-16/t05-semantic-check.json").read_text(encoding="utf-8"))["clinical_record"]
  snapshot=copy.deepcopy(old);view=record_view(validate_record(old))
  self.assertFalse(any(f["attributes"].get("dose")=="100 мг" for f in view["active"]))
  self.assertTrue(any(c["code"]=="source_correction_requires_review" for c in view["clarifications"]))
  self.assertEqual(old,snapshot)
 def test_legacy_cache_refresh_corrects_once(self):
  old=json.loads((ROOT/"reports/evidence/manual-ten-2026-12-16/t05-semantic-check.json").read_text(encoding="utf-8"))["clinical_record"]
  source=json.loads((ROOT/"examples/manual-ten-v1/t05.source.json").read_text(encoding="utf-8"));before=copy.deepcopy(old)
  first=process_dialogue(source,record=old);again=process_dialogue(source,record=first["record"])
  self.assertEqual(meds(first)[0]["attributes"]["dose"],"50 мг")
  self.assertEqual(first["record"]["facts"][:len(old["facts"])],old["facts"])
  self.assertEqual(again["record"],first["record"]);self.assertTrue(again["replayed"]);self.assertEqual(old,before)
 def test_unparsed_correction_holds_old_value_without_inventing_new(self):
  r=process_dialogue(src("Принимаю сертралин 100 мг утром.","Поправка по препарату: возможно, принимаю сертралин 50 мг утром."))
  self.assertEqual(meds(r),[])
  self.assertTrue(any(c["message"]=="unparsed_correction_requires_review" and c["fact_ids"] for c in r["view"]["clarifications"]))
  self.assertEqual(r["record"]["facts"][0]["attributes"]["dose"],"100 мг")
 def test_unrelated_drug_is_not_held(self):
  r=process_dialogue(src("Принимаю сертралин 100 мг утром.","Принимаю флуоксетин 20 мг утром.","Поправка по препарату: принимаю флуоксетин 10 мг утром."))
  self.assertEqual([(f["qualifier"],f["attributes"]["dose"]) for f in meds(r)],[("сертралин","100 мг")])
 def test_quoted_correction_does_not_change_own_medication(self):
  r=process_dialogue(src("Принимаю сертралин 100 мг утром.","Цитирую выписку: я ошибся с дозой, принимаю сертралин 50 мг утром."))
  self.assertEqual(meds(r)[0]["attributes"]["dose"],"100 мг")
 def test_another_patient_cannot_correct_original_speaker(self):
  source=src("Принимаю сертралин 100 мг утром.","Я ошибся с дозой: принимаю сертралин 50 мг утром.");source["segments"][-1]["speaker_id"]="patient2"
  r=process_dialogue(source)
  self.assertEqual(meds(r)[0]["speaker"]["id"],"patient1");self.assertEqual(meds(r)[0]["attributes"]["dose"],"100 мг")
 def test_protected_clinician_value_is_not_overwritten(self):
  source=src("Принимаю сертралин 100 мг утром.");fact=extract_clinical_facts(source)["facts"][0];fact["review_status"]="CONFIRMED"
  old=apply_updates(empty_record(),request(empty_record(),"SET",fact=fact),source=source,authority=CLINICIAN)
  full=src("Принимаю сертралин 100 мг утром.","Я ошибся с дозой: принимаю сертралин 50 мг утром.");full["revision"]=2
  r=process_dialogue(full,record=old)
  self.assertEqual(r["record"]["facts"],old["facts"]);self.assertEqual(meds(r),[])
  self.assertTrue(any(c["code"]=="protected_review" for c in r["view"]["clarifications"]))
 def test_repeated_dose_corrections_target_latest_value(self):
  r=process_dialogue(src("Принимаю венлафаксин 150 мг утром.","Я ошибся с дозировкой: принимаю венлафаксин 75 мг утром.","Уточню дозу: принимаю венлафаксин 37,5 мг утром."))
  self.assertEqual(meds(r)[0]["attributes"]["dose"],"37,5 мг");self.assertEqual(len(r["record"]["facts"]),3)
  self.assertEqual(meds(r)[0]["supersedes_fact_id"],r["record"]["facts"][1]["id"])
 def test_no_correction_cue_does_not_silently_supersede_dose(self):
  r=process_dialogue(src("Принимаю сертралин 100 мг утром.","Сейчас принимаю сертралин 50 мг утром."))
  self.assertTrue(all(f["state"]=="PRESENT" for f in r["record"]["facts"]))
  self.assertTrue(r["record"]["pending_fact_ids"])
 def test_unknown_masculine_plan_remains_unknown(self):
  r=process_dialogue(src("Не помню, был ли план самоубийства."))
  self.assertEqual(r["view"]["active"][0]["state"],"UNKNOWN")
  self.assertEqual(r["view"]["active"][0]["temporal"]["scope"],"PAST")
 def test_historical_reaction_retains_reported_time_and_object(self):
  r=process_dialogue(src("После азитромицина появилась сыпь два года назад."))
  f=r["view"]["active"][0];self.assertEqual(f["concept"],"drug_reaction");self.assertEqual(f["qualifier"],"азитромицина");self.assertEqual(f["temporal"]["text"],"два года назад")

 def test_current_dose_correction_keeps_genuine_dated_medication_history(self):
  r=process_dialogue(src("В 2020 году принимал сертралин 150 мг утром.","Принимаю сертралин 100 мг утром.","Я ошибся с дозой: принимаю сертралин 50 мг утром."))
  values={(f["temporal"]["scope"],f["attributes"]["dose"]) for f in meds(r)}
  self.assertEqual(values,{("PAST","150 мг"),("CURRENT","50 мг")})
 def test_correction_in_one_past_year_does_not_replace_another_year(self):
  r=process_dialogue(src("В 2018 году принимал сертралин 25 мг утром.","В 2020 году принимал сертралин 100 мг утром.","Я ошибся с дозой: в 2020 году принимал сертралин 50 мг утром."))
  values={(f["temporal"]["text"],f["attributes"]["dose"]) for f in meds(r)}
  self.assertEqual(values,{("В 2018 году","25 мг"),("в 2020 году","50 мг")})
