"""Offline checks for synthetic interviews and their independently reviewed evidence."""
from copy import deepcopy
from unittest import TestCase

from scripts.check_synthetic_age import age_form, issues
from scripts.evaluate_sleep_routing import INPUT, replay
from backend.research_preflight import prepare_cases


class RoutingEvidenceTests(TestCase):
    def test_age_agreement_and_exceptions(self):
        for word, ages in (("год", (1, 21, 101)), ("года", (2, 3, 4, 34, 42, 54, 103)),
                           ("лет", (0, 5, 10, 11, 12, 13, 14, 15, 20, 45, 49, 111, 114))):
            for age in ages:
                self.assertEqual(age_form(age), word)
        cases, _ = prepare_cases(INPUT, "validation")
        frozen = deepcopy(cases)
        self.assertEqual(list(issues(cases)),
                         [("srt01", "a3", "года"), ("srt03", "a3", "года"), ("srt05", "a3", "года")])
        self.assertEqual(frozen, cases)
        for _, source in cases:
            source["segments"][-1]["text"] = "Мне 42 года."
        self.assertFalse(list(issues(cases)))

    def test_reviewed_routing_on_frozen_replies(self):
        metrics = replay()
        self.assertEqual(metrics["replay_calls"], 0)
        self.assertEqual([cid for cid, rows in metrics["removed"].items() if rows],
                         ["srt01", "srt02", "srt05"])
        for version, totals in metrics["totals"].items():
            self.assertEqual((totals["tp"], totals["fp"], totals["fn"]), (18, 0, 0))
            self.assertEqual(totals["covered_placements"], 20)
            self.assertEqual(totals["correct_placements"], 20)
            self.assertEqual(totals["predicted_placements"], 21 if version == "candidate" else 24)
            self.assertEqual(totals["exact_AB"], 6)
