"""Allergy object/predicate safety on synthetic text."""
import copy
import unittest
from backend.nightly_research import read
from backend.clinical_semantics import normalize_source,cite,make_fact,effective_state,ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates
from scripts.evaluate_clinical_objects import signature,FIELDS

class ClinicalAllergyObjectTests(unittest.TestCase):
    def cases(self):
        return {c["id"]:c for c in read("examples/clinical-allergy-object-v1/cases.json")["cases"] if c["split"]=="diagnostic"}
    def test_terminal_predicate_keeps_name_polarity_and_family_subject(self):
        for id in ("od01","od13","od14"):
            c=self.cases()[id]
            with self.subTest(case=id):
                r=process_dialogue(c["source"],concepts=c["concepts"])
                self.assertEqual([signature(f) for f in r["view"]["active"]],
                    [{k:g[k]for k in FIELDS}for g in c["expected"]])
                self.assertEqual(r["view"]["three_sections"]["sections"]["complaints"],[])

    def test_two_word_drug_is_preserved_before_copula(self):
        c=copy.deepcopy(self.cases()["od01"])
        c["source"]["segments"][1]["text"]="Аллергия на ацетилсалициловую кислоту есть."
        r=process_dialogue(c["source"],concepts=c["concepts"])
        self.assertEqual(r["view"]["active"][0]["qualifier"],"ацетилсалициловую кислоту")

    def test_resolution_and_unknown_preserve_the_frozen_clinical_state(self):
        # The frozen clinical gold already required these states; the earlier
        # abstention was a temporary grammar limit, not a clinical gold change.
        for id in ("od15","od16"):
            c=self.cases()[id]
            with self.subTest(case=id):
                r=process_dialogue(c["source"],concepts=c["concepts"])
                self.assertEqual([signature(f) for f in r["view"]["active"]],
                    [{k:g[k]for k in FIELDS}for g in c["expected"]])
                self.assertFalse(any(f["state"]=="PRESENT" for f in r["view"]["active"]))

    def forged(self,quote,qualifier,state="PRESENT"):
        src=copy.deepcopy(self.cases()["od01"]["source"])
        src["segments"][1]["text"]=quote;src=normalize_source(src)
        f=make_fact(src,concept="drug_allergy",domain="allergy",text=quote,
            state=state,evidence=[cite(src,"a",quote)],qualifier=qualifier,temporal_scope="CURRENT")
        return src,f
    def test_update_rejects_predicate_smuggled_into_name_atomically(self):
        src,f=self.forged("Аллергия на пенициллин есть.","пенициллин есть")
        record=empty_record();snapshot=copy.deepcopy(record)
        request=dict(request_id="bad-object",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(record,request,source=src)
        self.assertEqual(caught.exception.code,"object_mismatch")
        self.assertEqual(record,snapshot)

    def test_update_cannot_hide_a_resolution_predicate_in_the_drug_name(self):
        src,f=self.forged("Аллергия на амоксициллин прошла.","амоксициллин прошла")
        request=dict(request_id="bad-resolution-object",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),request,source=src)
        self.assertEqual(caught.exception.code,"object_mismatch")

    def test_update_cannot_turn_absent_allergy_into_positive(self):
        src,f=self.forged("Аллергия на пенициллин отсутствует.","пенициллин")
        request=dict(request_id="bad-state",expected_revision=0,operations=[dict(operation="SET",fact=f)])
        with self.assertRaises(ClinicalContractError)as caught:apply_updates(empty_record(),request,source=src)
        self.assertEqual(caught.exception.code,"polarity_mismatch")

    def test_explicit_correction_targets_same_drug_and_preserves_history(self):
        src=copy.deepcopy(self.cases()["od01"]["source"])
        src["segments"][1]["text"]="Есть аллергия на пенициллин."
        before=process_dialogue(src,concepts=["drug_allergy"])
        src=copy.deepcopy(src);src["revision"]=2
        src["segments"]+=[
            dict(id="q2",speaker_id="doctor1",role="doctor",text="Хотите уточнить аллергию на пенициллин?"),
            dict(id="a2",speaker_id="patient1",role="patient",text="Исправляю: аллергия на пенициллин отсутствует.")]
        after=process_dialogue(src,concepts=["drug_allergy"],record=before["record"])
        self.assertEqual(len(after["view"]["history"]),2)
        f=after["view"]["active"][0]
        self.assertEqual((f["state"],effective_state(f),f["qualifier"]),("CORRECTED","NEGATED","пенициллин"))
        self.assertEqual(after["view"]["history"][0]["state"],"PRESENT")
        self.assertEqual(f["supersedes_fact_id"],before["view"]["active"][0]["id"])

    def test_past_context_is_not_promoted_to_current(self):
        c=copy.deepcopy(self.cases()["od01"])
        c["source"]["segments"][1]["text"]="В 2019 году аллергия на пенициллин отсутствует."
        r=process_dialogue(c["source"],concepts=c["concepts"])
        f=r["view"]["active"][0]
        self.assertEqual((f["state"],f["temporal"]["scope"],f["temporal"]["text"]),("NEGATED","PAST","В 2019 году"))

    def test_reported_text_guard_still_precedes_new_predicate(self):
        c=copy.deepcopy(self.cases()["od08"])
        c["source"]["segments"][1]["text"]="Я прочту запись врача. Аллергия на пенициллин отсутствует."
        r=process_dialogue(c["source"],concepts=c["concepts"])
        self.assertEqual(r["view"]["active"],[])
        self.assertTrue(r["view"]["clarifications"])
if __name__=="__main__":unittest.main()
