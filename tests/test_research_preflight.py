"""Preflight and spending controls use synthetic fixtures and mocked clients."""
import json
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from backend.nightly_research import run, score
from backend.research_preflight import MODEL, REVISION, prepare_cases, reject_pending, verified_usage
from scripts.run_manual_dialogue_suite import run_suite
from tests import test_text_only_source_links as fixtures


class PreflightTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.fixture = fixtures.TextOnlySourceLinksTests()
        self.args = self.fixture.corpus(self.root, self.fixture.source())

    def manifest(self, *changes):
        path = self.root / "manifest.json"
        data = json.loads(path.read_bytes())
        data["cases"] = [dict(data["cases"][0], **fields) for fields in changes]
        path.write_text(json.dumps(data), encoding="utf-8")

    def test_reserved_final_is_excluded_even_without_split(self):
        self.manifest(dict(id="final", split="final", source="never-open.json"), dict(id="ok"))
        selected, hashes = prepare_cases(self.root, None)
        self.assertEqual([case["id"] for case, _ in selected], ["ok"])
        self.assertFalse(any("never-open" in path for path in hashes))

    def test_invalid_or_duplicate_ids_fail_before_dispatch(self):
        for name in ("../escape", "a/b", "X", "C:outside", ".."):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.manifest(dict(id="x"), dict(id=name))
                prepare_cases(self.root, None)

    def test_manual_rejects_bad_source_before_any_client(self):
        self.root.joinpath("source.json").write_text(json.dumps(dict(self.fixture.source(), text_revision=9)))
        with patch("scripts.run_manual_dialogue_suite.GigaChatClient") as client, self.assertRaises(ValueError):
            run_suite(self.root, self.args.output, 1, 100000, 500)
        client.assert_not_called()
        self.assertFalse(self.args.output.exists())

    def test_invalid_receipts_do_not_create_spending_credit(self):
        for usage in (dict(total_tokens=-5), dict(total_tokens=True), dict(total_tokens=0),
                      dict(total_tokens=5, prompt_tokens=4, completion_tokens=2),
                      dict(total_tokens=5, prompt_tokens=5)):
            with self.subTest(usage=usage), self.assertRaises(RuntimeError):
                verified_usage(usage)
        self.assertEqual(verified_usage(dict(total_tokens=5, prompt_tokens=3, completion_tokens=2)), 5)

    def test_nightly_default_cannot_fall_back_to_another_model(self):
        self.args.expected_model = self.args.expected_model_revision = None
        with patch("backend.nightly_research.exclusive_lock", return_value=nullcontext()), \
                patch("backend.gigachat.GigaChatClient") as client:
            client.return_value.models.return_value = dict(selected_model="other")
            self.assertEqual(run(self.args), 1)
            client.return_value.generate_structured.assert_not_called()
            self.assertFalse(list(self.args.output.rglob("attempt.json")))

    def test_manual_stops_on_bad_receipt_even_if_a_second_case_is_available(self):
        self.manifest(dict(id="a"), dict(id="b"))
        with patch("scripts.run_manual_dialogue_suite.exclusive_lock", return_value=nullcontext()), \
                patch("scripts.run_manual_dialogue_suite.GigaChatClient") as client:
            api = client.return_value
            api.models.return_value = dict(selected_model=MODEL)
            api.generate_structured.return_value = dict(
                response=dict(model=REVISION, usage=dict(total_tokens=-1)),
                validation_errors=[], parsed=self.fixture.result(), seconds=0)
            out = run_suite(self.root, self.args.output, 2, 100000, 500)
            self.assertEqual((out["status"], out["calls"], out["tokens"]), ("stopped", 1, 0))
            self.assertTrue((self.args.output / "a/response.json").is_file())
            self.assertFalse((self.args.output / "b").exists())

    def test_input_change_after_preflight_stops_before_generation(self):
        def change():
            (self.root / "source.json").write_text("{}")
            return dict(selected_model=MODEL)
        with patch("backend.nightly_research.exclusive_lock", return_value=nullcontext()), \
                patch("backend.gigachat.GigaChatClient") as client:
            client.return_value.models.side_effect = change
            self.assertEqual(run(self.args), 1)
            client.return_value.generate_structured.assert_not_called()

    def test_duplicate_gold_cannot_improve_recall(self):
        row = dict(id="same", required_sections=["complaints"])
        with self.assertRaises(ValueError):
            score(dict(facts=[row, row]), self.fixture.result(), dict(reviewer="audit", rows=[dict(
                row_id="illness_history:0", complete_fact_ids=["same"], unsupported_atoms=0,
                temporal_errors=0, polarity_errors=0, source_errors=0)]))

    def test_pending_blocks_only_unreceipted_matching_inputs(self):
        cases, hashes = prepare_cases(self.root, None)
        attempt = self.root / "attempt.json"
        sha = hashes[str((self.root / "source.json").resolve())]
        for receipt, fingerprint in (("pending", "unrelated"), ("offline", sha), ("pending", sha)):
            attempt.write_text(json.dumps(dict(receipt=receipt, source_sha256=fingerprint)))
            if receipt == "pending" and fingerprint == sha:
                with self.assertRaises(RuntimeError):
                    reject_pending(self.root, self.root, cases, hashes)
            else:
                reject_pending(self.root, self.root, cases, hashes)
        attempt.with_name("response.json").write_text("{}")
        reject_pending(self.root, self.root, cases, hashes)
