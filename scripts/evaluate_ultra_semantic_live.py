"""Recompute paired synthetic live evidence; no API or credential access."""
import argparse
from pathlib import Path
from backend.nightly_research import read,save,digest,score,section_result
from backend.three_sections import provenance_errors
from backend.clinical_semantics import normalize_source,validate_fact

ROOT=Path(__file__).resolve().parents[1]

def evaluate(evidence,output):
    if output.exists():raise ValueError("Output must be new")
    output.mkdir(parents=True)
    ledger=read(evidence/"ledger.json")
    if ledger.get("synthetic") is not True:raise ValueError("Synthetic evidence required")
    cases=[]
    for case in ledger["cases"]:
        source=read(ROOT/case["source_path"]);gold=read(ROOT/case["gold_path"])
        if source.get("synthetic") is not True or gold.get("synthetic") is not True:raise ValueError("Synthetic source/gold required")
        if digest(ROOT/case["source_path"])!=case["source_sha256"]:raise ValueError("Source changed")
        for name in ["response","review","before_attached","after_attached","metrics_raw"]:
            if digest(evidence/case[name+"_file"])!=case[name+"_sha256"]:raise ValueError("Evidence changed")
        response=read(evidence/case["response_file"]);raw=section_result(response)
        review=read(evidence/case["review_file"])
        if review["response_sha256"]!=case["response_sha256"] or review["gold_sha256"]!=digest(ROOT/case["gold_path"]):raise ValueError("Review receipt mismatch")
        if review["reviewer"]=="TODO" or any(r.get("reason")=="TODO" for r in review["rows"]):raise ValueError("Review incomplete")
        if response["response"]["model"]!="GigaChat-3-Ultra:32.9.16.9":raise ValueError("Model revision mismatch")
        metrics=score(gold,raw,review)
        if metrics!=read(evidence/case["metrics_raw_file"]):raise ValueError("Stored metrics changed")
        before=read(evidence/case["before_attached_file"]);after=read(evidence/case["after_attached_file"])
        errors=provenance_errors(raw,source)
        row=dict(id=case["id"],split=case["split"],provenance_errors=errors,raw_narrative_metrics=metrics,
                 accepted_pair=not errors,metrics_after=None)
        if errors:
            if before.get("error")!="invalid_input" or after.get("error")!="invalid_input":raise AssertionError("Invalid source not refused by both versions")
            row["both_versions_refused"]=True
        else:
            if before["extraction_result"]!=raw or after["extraction_result"]!=raw:raise AssertionError("Model narrative rewritten")
            if after["export_ready"] or not after["requires_clinician_review"]:raise AssertionError("Unreviewed export")
            for fact in after["clinical_view"]["active"]:validate_fact(fact,normalize_source(source))
            row.update(metrics_after=score(gold,after["extraction_result"],review),raw_output_unchanged=True,
                warnings_before=before["semantic_warnings"],warnings_after=after["semantic_warnings"])
            if case["id"]=="ha01":
                def wrong(f):return f["subject"]=="patient" and f["concept"]=="voices" and f["state"]=="NEGATED" and any(e["kind"]=="support" and e["segment_id"]=="a1" for e in f["evidence"])
                ba=before["clinical_view"]["active"];aa=after["clinical_view"]["active"]
                if sum(wrong(f) for f in ba)!=1 or any(wrong(f) for f in aa):raise AssertionError("Family assignment not removed from active")
                if [f for f in ba if not wrong(f)]!=aa:raise AssertionError("Supported own facts or time changed")
                legacy=read(evidence/case["legacy_replay_file"])
                if legacy["clinical_record"]!=before["clinical_record"] or not legacy["replayed"]:raise AssertionError("Historical record rewritten")
                if any(wrong(f) for f in legacy["clinical_view"]["active"]):raise AssertionError("Old assignment still active")
                row.update(unsafe_patient_assignment_before=1,unsafe_patient_assignment_after=0,
                    other_supported_facts_unchanged=True,legacy_record_unchanged=True,legacy_replayed=True)
        cases.append(row);save(output/(case["id"]+"-paired-review.json"),row)
    keys=["gold_facts","output_rows","tp","fp","fn","required_placements","covered_placements","correct_placements","predicted_placements","unsupported_atoms","duplicate_placements","polarity_errors","temporal_errors","source_errors"]
    accepted=[r for r in cases if r["accepted_pair"]]
    aggregate={k:sum(r["raw_narrative_metrics"][k] for r in accepted) for k in keys}
    ds=read(evidence/"diagnostic-summary.json");vs=read(evidence/"validation-summary.json")
    responses=[read(evidence/c["response_file"]) for c in ledger["cases"]]
    audit=read(evidence/"gap-status-audit.json")
    summary=dict(status="fresh_ultra_partial_validation_rejected_not_promoted",observed_cases=len(cases),
        planned_cases=6,planned_gold_criteria=21,accepted_pairs=len(accepted),source_rejected_cases=[r["id"] for r in cases if not r["accepted_pair"]],
        unexecuted_cases=["g04","ha02"],unexecuted_gold_criteria=8,model="GigaChat-3-Ultra:32.9.16.9",
        diagnostic_narrative_before=aggregate,diagnostic_narrative_after=aggregate,
        validation_observed_cases=1,validation_raw_metrics=[r["raw_narrative_metrics"] for r in cases if r["split"]=="validation"],
        validation_accepted=False,diagnostic_runner_status=ds["status"],validation_runner_status=vs["status"],
        generation_calls=ds["calls"]+vs["calls"],
        prompt_tokens=sum(r["response"]["usage"]["prompt_tokens"] for r in responses),
        completion_tokens=sum(r["response"]["usage"]["completion_tokens"] for r in responses),
        total_tokens=sum(r["response"]["usage"]["total_tokens"] for r in responses),
        api_generation_seconds=sum(r["seconds"] for r in responses),
        incorrect_unknown_gap_statuses=sum(r["incorrect_unknown_states"] for r in audit["cases"]),
        gap_warning_live_sensitivity=None,family_unsafe_patient_assignment_before=1,family_unsafe_patient_assignment_after=0,
        family_legacy_history_unchanged=True,raw_text_unchanged_in_all_accepted_pairs=True,
        wrong_section_placements=aggregate["predicted_placements"]-aggregate["correct_placements"],
        insufficient_standalone_short_answer_citations=2,physician_approved=False,independent_blinded_review=False,
        requires_clinician_review=True,export_ready=False,rubles=None,cases=cases)
    if summary["generation_calls"]!=4 or summary["total_tokens"]!=ds["tokens"]+vs["tokens"]:raise AssertionError("Spending receipt mismatch")
    save(output/"summary.json",summary)
    print({k:v for k,v in summary.items() if k not in {"cases","validation_raw_metrics"}})

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--evidence",required=True,type=Path);p.add_argument("--output",required=True,type=Path)
    args=p.parse_args();evaluate(args.evidence,args.output)
