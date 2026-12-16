import contextlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock,patch
from scripts.run_manual_dialogue_suite import run_suite
ROOT=Path(__file__).resolve().parents[1]
class ManualDialogueSuiteTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
  cases=[dict(id="a",source=str(ROOT/"examples/manual-ten-v1/t01.source.json"),gold=str(ROOT/"examples/manual-ten-v1/t01.gold.json")),dict(id="b",source=str(ROOT/"examples/manual-ten-v1/t02.source.json"),gold=str(ROOT/"examples/manual-ten-v1/t02.gold.json"))]
  (self.root/"manifest.json").write_text(json.dumps(dict(synthetic=True,cases=cases)),encoding="utf-8")
  self.client=MagicMock();self.client.models.return_value=dict(selected_model="GigaChat-3-Ultra")
 def answer(self,invalid=False,model="GigaChat-3-Ultra:32.9.16.9"):
  rows=[dict(text="Synthetic",evidence=[dict(segment_id="missing",quote="x")])] if invalid else []
  return dict(parsed=dict(sections=dict(complaints=rows,illness_history=[],life_history=[]),gaps=[]),validation_errors=[],response=dict(model=model,usage=dict(total_tokens=5)),seconds=0)
 def run_fake(self,answers):
  self.client.generate_structured.side_effect=answers
  with patch("scripts.run_manual_dialogue_suite.GigaChatClient",return_value=self.client),patch("scripts.run_manual_dialogue_suite.exclusive_lock",return_value=contextlib.nullcontext()),patch("scripts.run_manual_dialogue_suite.time.sleep"):
   return run_suite(self.root,self.root/"output",2,100000,500)
 def test_content_failure_is_recorded_and_independent_next_test_runs(self):
  s=self.run_fake([self.answer(True),self.answer()])
  self.assertEqual(s["status"],"completed_for_independent_review");self.assertEqual(s["calls"],2)
  self.assertEqual([x["content_gate_passed"] for x in s["cases"]],[False,True])
  self.assertFalse(json.loads((self.root/"output/a/content-check.json").read_text())["export_ready"])
 def test_transport_failure_stops_and_keeps_unknown_receipt(self):
  s=self.run_fake([RuntimeError("synthetic transport"),self.answer()])
  self.assertEqual(s["calls"],1);self.assertEqual(s["status"],"stopped")
  self.assertTrue((self.root/"output/a/attempt.json").exists());self.assertFalse((self.root/"output/a/response.json").exists());self.assertEqual(self.client.generate_structured.call_count,1)
 def test_revision_change_stops_before_next_test(self):
  s=self.run_fake([self.answer(model="different-revision"),self.answer()])
  self.assertEqual(s["calls"],1);self.assertEqual(s["status"],"stopped");self.assertEqual(self.client.generate_structured.call_count,1)
 def test_existing_output_cannot_trigger_any_client(self):
  (self.root/"output").mkdir()
  with patch("scripts.run_manual_dialogue_suite.GigaChatClient") as client,self.assertRaises(FileExistsError):run_suite(self.root,self.root/"output",2,100000,500)
  client.assert_not_called()

 def test_default_prompt_keeps_reference_after_experimental_v3_regression(self):
  from backend.three_sections import SYSTEM_V2
  self.run_fake([self.answer(),self.answer()])
  self.assertTrue(all(call.args[0]==SYSTEM_V2 for call in self.client.generate_structured.call_args_list))
