"""Duration and recurrence must not silently become symptom onset."""
import copy
import json
import unittest
from pathlib import Path
from backend.clinical_draft import prepare_clinical_draft
ROOT=Path(__file__).resolve().parents[1]
class DurationQuotePreservationTests(unittest.TestCase):
 def cases(self):return json.loads((ROOT/"examples/duration-without-onset-v1/cases.json").read_text(encoding="utf-8"))["cases"]
 def values(self,c):
  source=dict(id=c["id"],synthetic=True,revision=1,segments=[dict(id="q",speaker_id="doctor1",role="doctor",text=c.get("question","Что вас беспокоит?")),dict(id="a",speaker_id="patient1",role="patient",text=c["source"])])
  raw=dict(sections=dict(complaints=[],illness_history=[],life_history=[]),gaps=[])
  raw["sections"][c.get("section","illness_history")]=[dict(text=c["text"],evidence=[dict(segment_id="a",quote=c["quote"])])]
  return source,raw
 def test_full_explicit_duration_preserves_all_literal_attributes(self):
  for c in self.cases():
   if not c["literal"]:continue
   with self.subTest(case=c["id"]):
    src,raw=self.values(c);before=copy.deepcopy((src,raw));p=prepare_clinical_draft(raw,src)
    self.assertEqual(p["draft_result"]["sections"]["illness_history"][0]["text"],c["source"])
    self.assertEqual((src,raw),before);self.assertEqual(p["extraction_result"],raw)
 def test_partial_quotes_family_context_and_reported_text_are_not_rewritten(self):
  for c in self.cases():
   if c["literal"]:continue
   with self.subTest(case=c["id"]):
    src,raw=self.values(c);self.assertEqual(prepare_clinical_draft(raw,src)["draft_result"],raw)
 def test_duration_restatement_is_idempotent_and_does_not_change_facts(self):
  for c in self.cases():
   if not c["literal"]:continue
   with self.subTest(case=c["id"]):
    src,raw=self.values(c);p=prepare_clinical_draft(raw,src);again=prepare_clinical_draft(p["draft_result"],src,record=p["clinical_record"])
    self.assertEqual(again["draft_result"],p["draft_result"]);self.assertEqual(again["clinical_record"],p["clinical_record"])
