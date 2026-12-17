"""Opaque gap keys cannot silently contradict an answered source question."""
import copy
import json
import unittest
from pathlib import Path
from backend.clinical_draft import prepare_clinical_draft
ROOT=Path(__file__).resolve().parents[1]
class GapAnswerScopeTests(unittest.TestCase):
 def cases(self):return json.loads((ROOT/"examples/gap-answer-scope-v1/cases.json").read_text(encoding="utf-8"))["cases"]
 def values(self,c):
  source=dict(id=c["id"],synthetic=True,revision=1,segments=[dict(id="q",speaker_id="doctor1",role="doctor",text=c["question"]),dict(id="a",speaker_id="patient1",role="patient",role_confirmed=c.get("confirmed",True),text=c["answer"])])
  raw=dict(sections=dict(complaints=[],illness_history=[],life_history=[]),gaps=[dict(topic=c["topic"],status="not_discussed",evidence=[]if c.get("no_evidence")else[dict(segment_id="q",quote=c.get("partial_question",c["question"]))])])
  if c.get("section"):raw["sections"][c["section"]]=[dict(text=c["answer"],evidence=[dict(segment_id="a",quote=c["answer"])])]
  return source,raw
 def test_known_answers_are_quarantined_for_scope_review_without_new_states(self):
  for c in self.cases():
   if not c["quarantine"]:continue
   with self.subTest(case=c["id"]):
    src,raw=self.values(c);before=copy.deepcopy((src,raw));p=prepare_clinical_draft(raw,src)
    self.assertEqual(p["draft_result"]["gaps"],[])
    review=next(x for x in p["draft_gap_reviews"]if x["code"]=="answered_gap_scope_requires_review")
    self.assertEqual(review["original_gap"],raw["gaps"][0]);self.assertEqual((src,raw),before)
    no_gap=copy.deepcopy(raw);no_gap["gaps"]=[]
    self.assertEqual(p["clinical_record"],prepare_clinical_draft(no_gap,src)["clinical_record"])
 def test_partial_refused_unasked_other_person_and_other_topic_abstain(self):
  for c in self.cases():
   if c["quarantine"]:continue
   with self.subTest(case=c["id"]):
    src,raw=self.values(c);p=prepare_clinical_draft(raw,src)
    self.assertEqual(p["draft_result"]["gaps"],raw["gaps"])
    self.assertFalse(any(x["code"]=="answered_gap_scope_requires_review" for x in p["draft_gap_reviews"]))
 def test_unknown_allergy_is_preserved_in_the_clinical_record(self):
  c=next(x for x in self.cases()if x["id"]=="gs04");src,raw=self.values(c);p=prepare_clinical_draft(raw,src)
  self.assertTrue(any(f["concept"]=="drug_allergy" and f["state"]=="UNKNOWN" for f in p["clinical_view"]["active"]))
  self.assertTrue(any("Не знаю" in r["text"]for r in p["draft_result"]["sections"]["life_history"]))

 def test_other_time_or_other_drug_does_not_count_as_answer_to_this_question(self):
  controls=[dict(id="gs11",topic="current_mood",question="Какое было настроение в 2018 году?",answer="Сейчас сниженного настроения нет.",quarantine=False),dict(id="gs12",topic="allergy_articaine",question="Есть ли аллергия на артикаин?",answer="Аллергии на лидокаин нет.",quarantine=False)]
  for c in controls:
   with self.subTest(case=c["id"]):
    src,raw=self.values(c);self.assertEqual(prepare_clinical_draft(raw,src)["draft_result"]["gaps"],raw["gaps"])
