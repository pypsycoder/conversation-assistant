"""Explicit uncertainty stays in the right section without substring family guesses."""
import copy
import json
import unittest
from pathlib import Path
from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import effective_state
ROOT=Path(__file__).resolve().parents[1]
class UnknownRoutingTests(unittest.TestCase):
 def cases(self):return json.loads((ROOT/"examples/unknown-routing-v2/cases.json").read_text(encoding="utf-8"))["cases"]
 def source(self,c):return dict(id=c["id"],synthetic=True,revision=1,segments=[dict(id="q",speaker_id="doctor1",role="doctor",text=c["question"]),dict(id="a",speaker_id="patient1",role="patient",text=c["answer"])])
 def empty(self):return dict(sections=dict(complaints=[],illness_history=[],life_history=[]),gaps=[])
 def check(self,c,p):
  for section,rows in p["draft_result"]["sections"].items():
   self.assertEqual([x["text"]for x in rows],[c["answer"]]if section==c["section"]else[])
  self.assertTrue(all(effective_state(f)=="UNKNOWN" for f in p["clinical_view"]["active"]))
  self.assertFalse(p["export_ready"])
 def test_literal_unknown_recovery_obeys_frozen_subject_and_word_boundaries(self):
  for c in self.cases():
   with self.subTest(case=c["id"]):self.check(c,prepare_clinical_draft(self.empty(),self.source(c)))
 def test_existing_unknown_row_is_routed_without_mutating_source_or_raw(self):
  for c in self.cases():
   with self.subTest(case=c["id"]):
    src=self.source(c);raw=self.empty();wrong="illness_history"if c["section"]=="life_history"else"life_history"
    raw["sections"][wrong]=[dict(text="Пациент не знает.",evidence=[dict(segment_id="a",quote=c["answer"])])]
    before=copy.deepcopy((src,raw));p=prepare_clinical_draft(raw,src);self.check(c,p);self.assertEqual((src,raw),before)
 def test_repeated_preparation_preserves_the_unknown_record(self):
  for c in self.cases():
   with self.subTest(case=c["id"]):
    src=self.source(c);p=prepare_clinical_draft(self.empty(),src);again=prepare_clinical_draft(p["draft_result"],src,record=p["clinical_record"])
    self.assertEqual(again["draft_result"],p["draft_result"]);self.assertEqual(again["clinical_record"],p["clinical_record"])
