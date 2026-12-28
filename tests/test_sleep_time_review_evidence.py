"""Keep fresh negative cases separate from the archived temporal error."""
from unittest import TestCase

from scripts.evaluate_sleep_time_review import INPUT, EVIDENCE, pair, read, replay


class SleepTimeEvidenceTests(TestCase):
    def test_six_reviewed_replies_have_no_positive_temporal_cases(self):
        result = replay()
        self.assertEqual(result["replay_calls"], 0)
        self.assertEqual(result["changed"], [])
        self.assertEqual(result["annotated"], [])
        totals = result["totals"]
        self.assertEqual(totals["baseline"], totals["candidate"])
        self.assertEqual(totals["raw"]["complaints_misplaced"], 4)
        self.assertEqual(totals["candidate"]["complaints_misplaced"], 2)
        for version in ("baseline", "candidate"):
            self.assertEqual(result["time_review"][version],
                             dict(tp=0, fp=0, fn=0, general=4, general_without_time_error=4))
            self.assertEqual([totals[version][key] for key in
                              ("tp", "fp", "fn", "covered_placements", "partial_rows",
                               "source_errors", "clean_cases")], [17, 2, 1, 19, 1, 1, 4])

    def test_spt02_explains_the_warning_without_rewriting_the_complaint(self):
        src = read(INPUT.parent / "sleep-partial-v1/spt02.source.json")
        raw = read(EVIDENCE.parent / "sleep-partial-2026-12-26/spt02.response.json")["parsed"]
        views = pair(raw, src)
        self.assertEqual(views["baseline"]["draft"], views["candidate"]["draft"])
        warning, = views["candidate_warnings"]
        detail = warning.pop("time_review")
        self.assertEqual([warning], views["baseline_warnings"])
        self.assertEqual(warning["row_id"], "complaints:0")
        self.assertEqual(detail["period"], "прошлым летом")
        answer = next(s for s in src["segments"] if s["id"] == detail["segment_id"])
        self.assertEqual(detail["quote"], answer["text"])
