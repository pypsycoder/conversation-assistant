"""Reproducible offline paired check; never contacts GigaChat."""
import argparse
import copy
import hashlib
import json
import subprocess
from pathlib import Path
from backend.clinical_semantic_pipeline import attach_to_three_sections
from backend.clinical_semantics import normalize_source,validate_fact
from backend.nightly_research import save,read,section_result,score

ROOT=Path(__file__).resolve().parents[1]
BASELINE="61bfe8a293ab61f586098db681577e3ed926ede7"
GIT=r"C:\Program Files\Git\cmd\git.exe"
CODE="gap_unknown_contradicts_cited_state"

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def relevant(result):return [w for w in result["semantic_warnings"] if w["code"]==CODE]

def evaluate(output):
    if output.exists():raise ValueError("Output must be new")
    output.mkdir(parents=True)
    code=subprocess.check_output([GIT,"show",BASELINE+":backend/clinical_semantic_pipeline.py"],cwd=ROOT).decode("utf-8")
    namespace={"__name__":"frozen_gap_baseline"}
    exec(compile(code,"frozen_gap_baseline","exec"),namespace)
    baseline=namespace["attach_to_three_sections"]
    frozen=ROOT/"examples/gap-state-v1/offline-cases.json"
    rows=[]
    for case in read(frozen)["cases"]:
        opts=case["options"]
        src=dict(id="gap-offline-"+case["id"],synthetic=True,revision=1,segments=[
            dict(id="q",speaker_id="doctor1",role="doctor",text="Что хотите сообщить?"),
            dict(id="a",speaker_id=opts.get("role","patient")+"2",role=opts.get("role","patient"),
                 role_confirmed=opts.get("role_confirmed",True),text=case["answer"])])
        raw=dict(sections=dict(complaints=[],illness_history=[],life_history=[]),gaps=[
            dict(topic=case["topic"],status=opts.get("status","patient_does_not_know"),evidence=[
                dict(segment_id="a",quote=opts.get("quote",case["answer"]))])])
        snapshot=copy.deepcopy((src,raw))
        before=baseline(raw,src);after=attach_to_three_sections(raw,src)
        immutable={k:before[k]==after[k] for k in before if k!="semantic_warnings"}
        if not all(immutable.values()) or (src,raw)!=snapshot:raise AssertionError("Legacy mutation")
        for warning in relevant(after):
            for fid in warning["fact_ids"]:
                fact=next(f for f in after["clinical_view"]["active"] if f["id"]==fid)
                validate_fact(fact,normalize_source(src))
        row=dict(id=case["id"],expected_warning=case["warning"],before_detected=bool(relevant(before)),
            after_detected=bool(relevant(after)),unchanged_fields=immutable)
        rows.append(row)
        save(output/(case["id"]+".json"),dict(source=src,result=raw,before=before,after=after,review=row))
    def counts(field):
        return dict(tp=sum(r["expected_warning"] and r[field] for r in rows),
            fp=sum(not r["expected_warning"] and r[field] for r in rows),
            fn=sum(r["expected_warning"] and not r[field] for r in rows),
            tn=sum(not r["expected_warning"] and not r[field] for r in rows))
    old=ROOT/"reports/evidence/ultra-live-2026-12-12"
    replays=[]
    for cid in ["u01","u02","u03"]:
        src=read(ROOT/"examples/ultra-live-v1"/(cid+".source.json"))
        answer=read(old/(cid+"-response.json"));raw=section_result(answer)
        before=baseline(raw,src);after=attach_to_three_sections(raw,src)
        immutable={k:before[k]==after[k] for k in before if k!="semantic_warnings"}
        if not all(immutable.values()):raise AssertionError("Legacy replay mutation")
        gold_path=ROOT/"examples/ultra-live-v1"/(cid+".gold.json")
        gold=read(gold_path);review=read(old/(cid+"-review.json"))
        if review["response_sha256"]!=sha(old/(cid+"-response.json")) or review["gold_sha256"]!=sha(gold_path):
            raise AssertionError("Frozen review receipt mismatch")
        row=dict(id=cid,response_sha256=sha(old/(cid+"-response.json")),new_generation=False,
            before_warnings=relevant(before),after_warnings=relevant(after),unchanged_fields=immutable,
            narrative_before=score(gold,before["extraction_result"],review),
            narrative_after=score(gold,after["extraction_result"],review))
        replays.append(row);save(output/(cid+"-replay.json"),dict(review=row,before=before,after=after))
    summary=dict(baseline_commit=BASELINE,corpus_sha256=sha(frozen),
        baseline_code_sha256=hashlib.sha256(code.encode("utf-8")).hexdigest(),
        classification_target="review_warning_not_clinical_fact_or_automatic_repair",
        samples=len(rows),before=counts("before_detected"),after=counts("after_detected"),
        rows=rows,legacy_replays=replays,fresh_generations=0,physician_reviewed=False,
        independent_blinded_review=False,raw_status_errors_repaired=0,
        all_legacy_fields_unchanged=True,requires_clinician_review=True,export_ready=False)
    save(output/"summary.json",summary)
    print(json.dumps({k:v for k,v in summary.items() if k not in {"rows","legacy_replays"}},ensure_ascii=False))

if __name__=="__main__":
    parser=argparse.ArgumentParser();parser.add_argument("--output",required=True,type=Path)
    evaluate(parser.parse_args().output)
