"""Text-only provenance must not invent audio timing or spend before source validation."""
import contextlib
import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock,patch
from backend.three_sections import link_sources
from backend.nightly_research import run

class TextOnlySourceLinksTests(unittest.TestCase):
 def source(self):
  return dict(id="untimed-synthetic",synthetic=True,revision=3,segments=[dict(id="a",role="patient",speaker_id="patient1",text="Сейчас голосов нет.")])
 def result(self):
  return dict(sections=dict(complaints=[],illness_history=[dict(text="Сейчас голосов нет.",evidence=[dict(segment_id="a",quote="Сейчас голосов нет.")])],life_history=[]),gaps=[])
 def test_revision_alias_and_missing_times_keep_quotes_without_audio_invention(self):
  source=self.source();result=self.result();before=copy.deepcopy((source,result));linked=link_sources(result,source)
  e=linked["result"]["sections"]["illness_history"][0]["evidence"][0]
  self.assertEqual((e["text_revision"],e["role"],e["start"],e["end"]),(3,"patient",None,None))
  self.assertEqual(linked["timing_origin"],"not_available_text_only")
  self.assertEqual((source,result),before)
 def test_existing_timing_is_preserved(self):
  source=self.source();source["text_revision"]=source.pop("revision");source["timing_origin"]="synthetic_order_not_audio";source["segments"][0].update(start=7,end=8)
  e=link_sources(self.result(),source)["result"]["sections"]["illness_history"][0]["evidence"][0]
  self.assertEqual((e["text_revision"],e["start"],e["end"]),(3,7,8))
 def test_partial_or_invalid_timing_is_rejected(self):
  for values in (dict(start=1),dict(end=2),dict(start=3,end=2),dict(start=True,end=2),dict(start=0,end=float("nan"))):
   with self.subTest(values=values):
    s=self.source();s["segments"][0].update(values)
    with self.assertRaises(ValueError):link_sources(self.result(),s)
 def test_revision_alias_conflict_is_rejected(self):
  s=self.source();s["text_revision"]=4
  with self.assertRaises(ValueError):link_sources(self.result(),s)
 def corpus(self,tmp,source):
  for name,value in (("source.json",source),("gold.json",dict(facts=[])),("manifest.json",dict(synthetic=True,cases=[dict(id="x",split="validation",source="source.json",gold="gold.json")]))):
   (tmp/name).write_text(json.dumps(value),encoding="utf-8")
  return SimpleNamespace(iterations=1,corpus=tmp,split="validation",prompt=None,source_first=False,expected_model_revision="GigaChat-3-Ultra:32.9.16.9",expected_model="GigaChat-3-Ultra",output=tmp/"output",max_calls=1,max_tokens=100000,max_seconds=300,live=True,direct=True,api_proxy=None)
 def test_invalid_source_stops_before_client_or_attempt(self):
  cases=[self.source() for _ in range(3)];cases[0]["text_revision"]=4;cases[1]["segments"][0].update(start=5,end=2);cases[2]["synthetic"]=False
  for source in cases:
   with self.subTest(source=source),tempfile.TemporaryDirectory() as name:
    tmp=Path(name);args=self.corpus(tmp,source)
    with patch("backend.gigachat.GigaChatClient") as client,self.assertRaises(ValueError):run(args)
    client.assert_not_called();self.assertFalse(args.output.exists())
 def test_valid_untimed_mock_run_has_one_known_receipt_and_finishes(self):
  with tempfile.TemporaryDirectory() as name:
   tmp=Path(name);args=self.corpus(tmp,self.source());client=MagicMock();client.models.return_value=dict(selected_model="GigaChat-3-Ultra")
   client.generate_structured.return_value=dict(parsed=self.result(),validation_errors=[],response=dict(model="GigaChat-3-Ultra:32.9.16.9",usage=dict(total_tokens=5)),seconds=0)
   with patch("backend.gigachat.GigaChatClient",return_value=client),patch("backend.nightly_research.exclusive_lock",return_value=contextlib.nullcontext()),patch("backend.nightly_research.time.sleep"):
    self.assertEqual(run(args),0)
   self.assertEqual(client.generate_structured.call_count,1)
   self.assertTrue((args.output/"iteration-01/x/response.json").exists())
   linked=json.loads((args.output/"iteration-01/x/linked-result.json").read_text(encoding="utf-8"))
   self.assertIsNone(linked["result"]["sections"]["illness_history"][0]["evidence"][0]["start"])
