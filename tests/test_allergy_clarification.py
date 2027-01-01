"""Secondary offline experiment on clarification wording after a stated unknown."""
from copy import deepcopy
from unittest import TestCase

from backend.clinical_draft import prepare_clinical_draft
from backend.nightly_research import read, score
from scripts.evaluate_allergy_unknown import INPUT, EVIDENCE, FLAG
from tests.test_allergy_unknown import source
from tests.test_answered_turns import model


class ClarificationTests(TestCase):
    def compare(self, src, raw, should_change):
        frozen = deepcopy(raw)
        before = prepare_clinical_draft(raw, src, **FLAG)
        after = prepare_clinical_draft(raw, src, neutral_allergy_clarification=True, **FLAG)
        self.assertEqual(raw, frozen)
        if not should_change:
            self.assertEqual(before, after)
            return
        for key in ("clinical_record", "clinical_view", "extraction_result", "draft_gap_reviews",
                    "draft_row_reviews", "draft_semantic_warnings", "draft_provenance_errors"):
            self.assertEqual(before[key], after[key])
        expected = deepcopy(before["draft_result"])
        row = expected["sections"]["life_history"][-1]
        first, last = (src["segments"][i]["text"].rstrip(".!") for i in (3, 5))
        self.assertIn("ошибочно", row["text"])
        row["text"] = f"Первоначальный ответ «{first}». Уточнение «{last}»."
        self.assertEqual(expected, after["draft_result"])
        self.assertEqual([e["segment_id"] for e in row["evidence"]], ["a2", "q2", "a3", "q3"])
        replay = prepare_clinical_draft(after["draft_result"], src, record=after["clinical_record"],
                                        neutral_allergy_clarification=True, **FLAG)
        self.assertEqual(replay["clinical_record"], before["clinical_record"])
        self.assertEqual(replay["draft_result"], expected)
        self.assertFalse(after["export_ready"])
        return after

    def test_artificial_unknown_to_denial_or_confirmation(self):
        for drug in ("лидокаин", "амоксициллин"):
            for new in ("Аллергия на {} есть.", "Аллергии на {} нет."):
                with self.subTest(drug=drug, update=new):
                    src = source(6)
                    turns = src["segments"]
                    for turn in turns:
                        turn["text"] = turn["text"].replace("пенициллин", drug)
                    turns[3]["text"] = f"Не помню, есть ли аллергия на {drug}."
                    turns[5]["text"] = "Уточню, " + new.format(drug).lower()
                    self.compare(src, model(), True)

    def test_explicit_error_other_drug_and_non_synthetic_are_excluded(self):
        for mode in ("error", "different", "known", "non_synthetic"):
            with self.subTest(mode=mode):
                src = source(6)
                turns = src["segments"]
                if mode == "error":
                    turns[5]["text"] = "Я ошибся, аллергии на пенициллин нет."
                if mode == "different":
                    turns[5]["text"] = "Уточню, аллергии на лидокаин нет."
                if mode == "known":
                    turns[3]["text"] = "Аллергия на пенициллин есть."
                if mode == "non_synthetic":
                    src["synthetic"] = False
                self.compare(src, model(), False)

    def test_secondary_replay_does_not_replace_primary_judgments(self):
        for n in range(1, 7):
            cid = f"alg{n:02}"
            raw = read(EVIDENCE / f"{cid}.response.json")["parsed"]
            after = self.compare(source(n), raw, n == 6)
            if n == 6:
                review = read(EVIDENCE / f"{cid}.review.json")["judgments"]["candidate"]
                row = review["rows"][-1]
                self.assertEqual(row["unsupported_atoms"], 1)
                row.update(text=after["draft_result"]["sections"]["life_history"][-1]["text"],
                           unsupported_atoms=0, reason="Обе цитаты сохранены без оценки первого ответа.")
                results = score(read(INPUT / f"{cid}.gold.json"), after["draft_result"], review)
                self.assertEqual([results[k] for k in ("tp", "fp", "fn")], [2, 0, 0])
