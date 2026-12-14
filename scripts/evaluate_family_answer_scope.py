"""Frozen synthetic attribution comparison; no model/network calls."""
import argparse
import hashlib
import json
from pathlib import Path
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantics import normalize_source,validate_fact
from backend.nightly_research import read,save

ROOT=Path(__file__).resolve().parents[1]

def evaluate(output):
    if output.exists():raise ValueError("Output must be new")
    output.mkdir(parents=True)
    corpus=ROOT/"examples/family-answer-scope-v2"
    frozen=read(corpus/"cases.json");rows=[]
    for c in frozen["cases"]:
        baseline_path=corpus/c["baseline"];before=read(baseline_path)
        after=process_dialogue(c["source"],concepts=[c["concept"]])
        old=process_dialogue(c["source"],record=before["record"],concepts=[c["concept"]])
        for fact in after["view"]["active"]:validate_fact(fact,normalize_source(c["source"]))
        blocked=c["expected"]["abstain"]
        proper=(not after["view"]["active"] if blocked else len(after["view"]["active"])==1 and
            after["view"]["active"][0]["state"]==c["expected"]["state"] and
            after["view"]["active"][0]["subject"]==c["expected"]["subject"])
        controls_unchanged=(blocked or (before["view"]["active"]==after["view"]["active"] and before["view"]["three_sections"]==after["view"]["three_sections"]))
        prefix=all(old["record"][key][:len(before["record"][key])]==before["record"][key] for key in ["facts","assessments","events"])
        again=process_dialogue(c["source"],record=old["record"],concepts=[c["concept"]])
        if not proper or not controls_unchanged or not prefix or again["record"]!=old["record"]:raise AssertionError(c["id"])
        row=dict(id=c["id"],split=c["split"],expected_abstention=blocked,
            baseline_sha256=hashlib.sha256(baseline_path.read_bytes()).hexdigest(),
            before_patient_assignment=any(f["subject"]=="patient" for f in before["view"]["active"]),
            after_patient_assignment=any(f["subject"]=="patient" for f in after["view"]["active"]),
            control_preserved=not blocked and controls_unchanged,
            legacy_record_unchanged=old["record"]==before["record"],legacy_history_prefix_preserved=prefix,
            legacy_active_withheld=blocked and not old["view"]["active"],
            replay_idempotent=again["record"]==old["record"],
            before_section_rows={k:len(v) for k,v in before["view"]["three_sections"]["sections"].items()},
            after_section_rows={k:len(v) for k,v in after["view"]["three_sections"]["sections"].items()})
        rows.append(row)
        save(output/(c["id"]+".json"),dict(review=row,source=c["source"],before=before,after=after,legacy_after=old))
    splits={}
    for split in ["diagnostic","validation"]:
        selected=[r for r in rows if r["split"]==split]
        splits[split]=dict(samples=len(selected),abstention_cases=sum(r["expected_abstention"] for r in selected),
            unsafe_patient_assignments_before=sum(r["expected_abstention"] and r["before_patient_assignment"] for r in selected),
            unsafe_patient_assignments_after=sum(r["expected_abstention"] and r["after_patient_assignment"] for r in selected),
            control_tp=sum(r["control_preserved"] for r in selected),control_fp=0,control_fn=0,
            controls=sum(not r["expected_abstention"] for r in selected),
            controls_sections_unchanged=True)
    explicit_controls=[]
    for c in read(corpus/"explicit-relative-controls.json")["cases"]:
        src=dict(id=c["id"],synthetic=True,revision=1,segments=[
            dict(id="q",speaker_id="doctor1",role="doctor",text=c["question"]),
            dict(id="a",speaker_id="patient1",role="patient",text=c["answer"])])
        out=process_dialogue(src,concepts=[c["concept"]])
        if len(out["view"]["active"])!=1 or out["view"]["active"][0]["subject"]!=c["subject"] or out["view"]["three_sections"]["sections"]["complaints"]:
            raise AssertionError(c["id"])
        validate_fact(out["view"]["active"][0],normalize_source(src))
        explicit_controls.append(dict(id=c["id"],passed=True,subject=c["subject"]))
        save(output/(c["id"]+".json"),dict(source=src,after=out))
    current_controls=[]
    for c in read(corpus/"current-patient-controls.json")["cases"]:
        src=dict(id=c["id"],synthetic=True,revision=1,segments=[
            dict(id="q",speaker_id="doctor1",role="doctor",text=c["question"]),
            dict(id="a",speaker_id="patient1",role="patient",text=c["answer"])])
        out=process_dialogue(src,concepts=[c["concept"]])
        active=out["view"]["active"]
        if len(active)!=1 or active[0]["subject"]!="patient" or active[0]["state"]!=c["state"] or active[0]["temporal"]!={"scope":c["temporal_scope"],"text":c["temporal_text"]}:
            raise AssertionError(c["id"])
        validate_fact(active[0],normalize_source(src))
        if any(len(out["view"]["three_sections"]["sections"][key])!=1 for key in ["complaints","illness_history"]):raise AssertionError(c["id"])
        current_controls.append(dict(id=c["id"],passed=True,temporal=active[0]["temporal"],complaints=1,illness_history=1))
        save(output/(c["id"]+".json"),dict(source=src,after=out))
    v1={c["id"]:c for c in read(ROOT/"examples/family-answer-scope-v1/cases.json")["cases"]}
    summary=dict(status="offline_attribution_guard_passed_fresh_api_blocked",samples=len(rows),explicit_relative_controls=explicit_controls,current_patient_controls=current_controls,splits=splits,
        rows=rows,rubric_revision=2,baseline_commit=frozen["baseline_commit"],
        v1_expectation_disagreement=dict(case_id="d02",before_nonabstaining_cases=sum(v1[r["id"]]["expected"]["abstain"] and r["before_patient_assignment"] for r in rows),
            after_nonabstaining_cases=sum(v1[r["id"]]["expected"]["abstain"] and r["after_patient_assignment"] for r in rows),
            explanation="Explicit patient question retained; v1 overly conservative expectation was versioned before code"),
        legacy_error_records_unchanged=sum(r["expected_abstention"] and r["before_patient_assignment"] and r["legacy_record_unchanged"] for r in rows),
        all_legacy_history_prefixes_preserved=True,fresh_generations=0,physician_approved=False,
        independent_blinded_review=False,export_ready=False)
    save(output/"summary.json",summary)
    print(json.dumps({k:v for k,v in summary.items() if k!="rows"},ensure_ascii=False))

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--output",required=True,type=Path);evaluate(p.parse_args().output)
