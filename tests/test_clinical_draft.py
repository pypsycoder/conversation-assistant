import copy
import json
import unittest
from pathlib import Path
from backend.clinical_draft import prepare_clinical_draft
from backend.three_sections import provenance_errors
ROOT=Path(__file__).resolve().parents[1]
def source(answer,question="Что хотите сообщить?"):
 return dict(id="draft-synthetic",synthetic=True,revision=1,segments=[dict(id="q",speaker_id="doctor1",role="doctor",text=question),dict(id="a",speaker_id="patient1",role="patient",text=answer)])
def row(text,quote,segment="a"):return dict(text=text,evidence=[dict(segment_id=segment,quote=quote)])
def raw(complaints=(),illness=(),life=(),gaps=()):return dict(sections=dict(complaints=list(complaints),illness_history=list(illness),life_history=list(life)),gaps=list(gaps))
def oldcase(cid):
 src=json.loads((ROOT/"examples/manual-ten-v1"/(cid+".source.json")).read_text(encoding="utf-8"))
 result=json.loads((ROOT/"reports/evidence/manual-ten-2026-12-16"/(cid+"-response.json")).read_text(encoding="utf-8"))["parsed"]
 return result,src
class ClinicalDraftTests(unittest.TestCase):
 def test_all_ten_saved_outputs_are_source_valid_and_originals_immutable(self):
  for i in range(1,11):
   with self.subTest(case=i):
    value,src=oldcase("t%02d"%i);snapshot=copy.deepcopy((value,src));r=prepare_clinical_draft(value,src)
    self.assertEqual((value,src),snapshot);self.assertEqual(r["extraction_result"],value)
    self.assertEqual(provenance_errors(r["draft_result"],src),[])
    self.assertFalse(r["export_ready"]);self.assertTrue(r["requires_clinician_review"])
 def test_t05_corrected_dose_history_reaction_and_unknown_are_retained(self):
  value,src=oldcase("t05");r=prepare_clinical_draft(value,src);ill=r["draft_result"]["sections"]["illness_history"]
  self.assertIn("100 мг",ill[0]["text"]);self.assertIn("50 мг",ill[0]["text"]);self.assertIn("ошибочно",ill[0]["text"])
  life=" ".join(x["text"] for x in r["draft_result"]["sections"]["life_history"])
  self.assertIn("два года назад",life);self.assertIn("Не знаю",life)
  self.assertEqual([f["attributes"]["dose"] for f in r["clinical_view"]["active"] if f["concept"]=="medication_use"],["50 мг"])
 def test_t01_drug_is_only_in_illness_once(self):
  r=prepare_clinical_draft(*oldcase("t01"))["draft_result"]
  self.assertEqual(r["sections"]["life_history"],[])
  self.assertEqual(sum("пароксетин" in x["text"] for x in r["sections"]["illness_history"]),1)
 def test_short_negative_contains_question_in_text_and_evidence(self):
  r=prepare_clinical_draft(*oldcase("t02"))["draft_result"]
  x=next(x for x in r["sections"]["illness_history"] if "Нет" in x["text"])
  self.assertIn("панические атаки",x["text"]);self.assertTrue(any(e["segment_id"]=="q2" for e in x["evidence"]))
 def test_resolved_and_negated_states_do_not_become_complaints(self):
  for cid in ["t03","t04","t06","t10"]:
   self.assertEqual(prepare_clinical_draft(*oldcase(cid))["draft_result"]["sections"]["complaints"],[])
 def test_t04_known_correction_and_voices_not_wrong_unknown_or_unassessed(self):
  r=prepare_clinical_draft(*oldcase("t04"))
  self.assertFalse(any(g["topic"] in {"Панические атаки","Голоса"} for g in r["draft_result"]["gaps"]))
  self.assertTrue(any("ошибочно" in x["text"] for x in r["draft_result"]["sections"]["illness_history"]))
 def test_t08_t09_metadata_is_audited_not_silently_accepted(self):
  for cid in ["t08","t09"]:
   r=prepare_clinical_draft(*oldcase(cid))
   self.assertTrue(r["original_provenance_errors"]);self.assertEqual(r["draft_provenance_errors"],[])
   self.assertTrue(any(x["code"]=="omit_interview_metadata" for x in r["normalization_actions"]))
 def test_medical_doctor_only_row_still_rejected(self):
  src=source("Не знаю.","Есть ли голоса?")
  value=raw(illness=[row("У пациента есть голоса.","Есть ли голоса?","q")])
  with self.assertRaises(ValueError):prepare_clinical_draft(value,src)
 def test_metadata_classifier_cannot_erase_numeric_clinical_row(self):
  src=source("Нет.","Есть ли голоса?");value=raw(life=[row("Возраст35лет, сведения не обсуждались.","Есть ли голоса?","q")])
  with self.assertRaises(ValueError):prepare_clinical_draft(value,src)
 def test_nonverbatim_medical_quote_is_not_repaired(self):
  src=source("Голосов нет.");value=raw(illness=[row("Голоса есть.","Голоса есть.")])
  with self.assertRaises(ValueError):prepare_clinical_draft(value,src)
 def test_pure_unassessed_topic_never_creates_negative_or_unknown(self):
  src=source("Пока не готов это обсуждать.","Были ли панические атаки?")
  r=prepare_clinical_draft(raw(),src)
  self.assertEqual(r["clinical_view"]["active"],[])
  self.assertTrue(all(not v for v in r["draft_result"]["sections"].values()))
 def test_true_unknown_not_removed_by_known_medication_use(self):
  r=prepare_clinical_draft(*oldcase("t09"))["draft_result"]
  self.assertEqual(len(r["gaps"]),2)
  text=" ".join(x["text"] for x in r["sections"]["illness_history"])
  self.assertIn("название не помню",text);self.assertIn("Дозировку тоже не помню",text)
 def test_unknown_past_not_removed_by_current_negative(self):
  src=source("Не помню, были ли голоса. Сейчас голосов нет.")
  value=raw(gaps=[dict(topic="Голоса",status="patient_does_not_know",evidence=[dict(segment_id="a",quote="Не помню, были ли голоса.")])])
  r=prepare_clinical_draft(value,src)["draft_result"]
  self.assertEqual(len(r["gaps"]),1)
 def test_unknown_other_allergen_not_replaced_by_known_negative(self):
  src=source("Аллергии на пенициллин нет.")
  value=raw(gaps=[dict(topic="Аллергия на лидокаин",status="patient_does_not_know",evidence=[dict(segment_id="a",quote=src["segments"][-1]["text"])])])
  self.assertEqual(len(prepare_clinical_draft(value,src)["draft_result"]["gaps"]),1)
 def test_current_positive_complaints_keep_both_sections(self):
  src=source("Сейчас у меня есть голоса.");value=raw(complaints=[row("Слышу голоса.",src["segments"][-1]["text"])])
  r=prepare_clinical_draft(value,src)["draft_result"]
  self.assertEqual(len(r["sections"]["complaints"]),1);self.assertEqual(len(r["sections"]["illness_history"]),1)
 def test_free_text_current_symptom_not_dropped(self):
  src=source("Сейчас трудно сосредоточиться на чтении.");value=raw(complaints=[row(src["segments"][-1]["text"],src["segments"][-1]["text"])])
  self.assertEqual(prepare_clinical_draft(value,src)["draft_result"]["sections"]["complaints"],value["sections"]["complaints"])
 def test_family_and_own_states_not_mixed(self):
  r=prepare_clinical_draft(*oldcase("t07"))["draft_result"]
  self.assertTrue(all("матери" not in x["text"] for x in r["sections"]["complaints"]))
  self.assertTrue(any("отец" in x["text"] for x in r["sections"]["life_history"]))
 def test_prepare_is_idempotent_for_all_ten_cases(self):
  for i in range(1,11):
   value,src=oldcase("t%02d"%i);first=prepare_clinical_draft(value,src)
   second=prepare_clinical_draft(first["draft_result"],src,record=first["clinical_record"])
   self.assertEqual(second["draft_result"],first["draft_result"]);self.assertEqual(second["clinical_record"],first["clinical_record"])
 def test_literally_reported_unknown_cause_recovers_without_inference(self):
  src=source("Причину головной боли не знаю.")
  r=prepare_clinical_draft(raw(),src)["draft_result"]
  self.assertEqual(r["sections"]["illness_history"][0]["text"],src["segments"][-1]["text"])
 def test_quoted_unknown_is_not_auto_recovered_as_patient_fact(self):
  src=source("Цитирую выписку: не помню название препарата.")
  r=prepare_clinical_draft(raw(),src)["draft_result"]
  self.assertTrue(all(not rows for rows in r["sections"].values()))

class DraftBoundaryTests(unittest.TestCase):
 def controls(self):
  return json.loads((ROOT/"examples/draft-safety-boundaries-v1/controls.json").read_text(encoding="utf-8"))["controls"]
 def test_unknown_attributes_survive_known_states(self):
  for c in self.controls()[:3]:
   with self.subTest(case=c["id"]):
    src=source(c["source"]);value=raw(gaps=[dict(topic=c["topic"],status=c["status"],evidence=[dict(segment_id="a",quote=c["source"])])])
    self.assertEqual(prepare_clinical_draft(value,src)["draft_result"]["gaps"],value["gaps"])
 def test_unqualified_state_contradiction_is_still_removed(self):
  c=self.controls()[5];src=source(c["source"]);value=raw(gaps=[dict(topic=c["topic"],status=c["status"],evidence=[dict(segment_id="a",quote=c["source"])])])
  self.assertEqual(prepare_clinical_draft(value,src)["draft_result"]["gaps"],[])
 def test_recognized_following_answer_and_unrecognized_reply_are_distinct(self):
  for c in self.controls()[6:]:
   with self.subTest(case=c["id"]):
    src=source(c["source"],c["question"]);value=raw(gaps=[dict(topic=c["topic"],status=c["status"],evidence=[dict(segment_id="q",quote=c["question"])])])
    p=prepare_clinical_draft(value,src)
    self.assertEqual(bool(p["draft_result"]["gaps"]),c["id"]=="b08")
    self.assertEqual(any(a["code"]=="quarantine_answered_question_gap" for a in p["normalization_actions"]),c["id"]=="b07")
 def test_same_historical_source_is_canonical_in_all_three_sections(self):
  c=self.controls()[3];src=source(c["source"])
  src["segments"].append(dict(id="now",speaker_id="patient1",role="patient",text=c["current"]))
  value=raw(complaints=[row("Осенью снижено настроение.",c["source"])],illness=[row("Три недели осенью снижается настроение.",c["source"])],life=[row("Эпизоды с2022года.",c["source"])])
  p=prepare_clinical_draft(value,src);r=p["draft_result"]
  self.assertEqual(r["sections"]["complaints"],[]);self.assertEqual(r["sections"]["life_history"],[])
  self.assertEqual(sum(x["text"]==c["source"] for x in r["sections"]["illness_history"]),1)
  self.assertEqual(prepare_clinical_draft(r,src,record=p["clinical_record"])["draft_result"],r)
 def test_family_historical_course_is_not_rewritten_as_patient(self):
  c=self.controls()[4];src=source(c["source"])
  src["segments"].append(dict(id="now",speaker_id="patient1",role="patient",text=c["current"]))
  value=raw(life=[row(c["source"],c["source"])])
  r=prepare_clinical_draft(value,src)["draft_result"]
  self.assertEqual(r["sections"]["life_history"],value["sections"]["life_history"])
  self.assertTrue(all("брата" not in x["text"] for x in r["sections"]["illness_history"]))

 def test_answer_about_another_drug_does_not_close_question(self):
  src=source("После кларитромицина была сыпь пять месяцев назад.","Какая была реакция после доксициклина?")
  value=raw(gaps=[dict(topic="реакция после доксициклина",status="question_without_answer",evidence=[dict(segment_id="q",quote=src["segments"][0]["text"])])])
  self.assertEqual(prepare_clinical_draft(value,src)["draft_result"]["gaps"],value["gaps"])

 def test_partial_gap_has_explicit_review_without_inventing_attribute_state(self):
  src=source("Раньше были голоса, последние 24 дня их нет.")
  value=raw(gaps=[dict(topic="содержание, частота и длительность голосов",status="not_discussed",evidence=[])])
  p=prepare_clinical_draft(value,src)
  self.assertEqual(p["draft_result"]["gaps"],value["gaps"])
  self.assertTrue(any(f["concept"]=="voices" for f in p["clinical_view"]["active"]))
  self.assertEqual(p["draft_gap_reviews"][0]["code"],"gap_scope_requires_review")
  self.assertFalse(p["export_ready"])

 def test_english_state_key_cannot_use_another_concept_as_contradiction(self):
  for answer,removed in (("Сейчас панических атак нет.",False),("Сейчас у меня есть голоса.",True)):
   with self.subTest(answer=answer):
    src=source(answer);value=raw(gaps=[dict(topic="voices",status="patient_does_not_know",evidence=[dict(segment_id="a",quote=answer)])])
    r=prepare_clinical_draft(value,src)["draft_result"]
    self.assertEqual(not r["gaps"],removed)
