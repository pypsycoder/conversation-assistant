"""Evaluate frozen synthetic attribution cases without models or ASR."""
import argparse
import collections
import time
from pathlib import Path
from backend.nightly_research import read, save, exclusive_lock, ROOT
from backend.clinical_semantics import digest, validate_fact
from backend.clinical_semantic_pipeline import process_dialogue

def signature(fact):
    return dict(concept=fact["concept"],state=fact["state"],
                temporal_scope=fact["temporal"]["scope"],subject=fact["subject"])

def counter(values):
    return collections.Counter(tuple(sorted(x.items())) for x in values)

def compare(actual,expected):
    a,e=counter(actual),counter(expected)
    tp=sum((a&e).values())
    return dict(TP=tp,FP=sum((a-e).values()),FN=sum((e-a).values()))

def evaluate(fixtures,split,max_seconds):
    started=time.monotonic()
    rows=[]
    for case in fixtures["cases"]:
        if case["split"]!=split:continue
        if time.monotonic()-started>=max_seconds:raise TimeoutError("Offline budget exhausted")
        result=process_dialogue(case["source"],concepts=case["concepts"])
        facts=result["extraction"]["facts"]
        asserted=[f for f in facts if f["state"]!="NOT_ASSESSED"]
        for fact in facts:validate_fact(fact,result["extraction"]["source"])
        actual=[signature(f) for f in asserted]
        active=[signature(f) for f in result["view"]["active"]]
        clarifications=result["view"]["clarifications"]
        assessments=[f["state"] for f in result["view"]["assessments"]]
        rows.append(dict(id=case["id"],expected=case["expected"],actual=actual,
            raw_metrics=compare(actual,case["expected"]),active=active,
            active_metrics=compare(active,case["expected"]),
            clarification_required=case["requires_clarification"],
            clarification_present=bool(clarifications),clarification_codes=[c["code"] for c in clarifications],
            assessment_expected=case["assessment"],assessments=assessments,
            three_sections=result["view"]["three_sections"],
            facts=asserted,source=case["source"],provenance_valid=True))
    sums=lambda field:{k:sum(r[field][k] for r in rows) for k in ("TP","FP","FN")}
    sections=collections.Counter()
    for r in rows:
        for section,items in r["three_sections"]["sections"].items():sections[section]+=len(items)
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",
        fixture_canonical_sha256=digest(fixtures),split=split,sample_size=len(rows),
        raw_metrics=sums("raw_metrics"),active_metrics=sums("active_metrics"),
        clarification_required=sum(r["clarification_required"] for r in rows),
        required_clarifications_present=sum(r["clarification_required"] and r["clarification_present"] for r in rows),
        section_rows=dict(sections),gaps_rows=sum(len(r["three_sections"]["gaps"]) for r in rows),\
        provenance_valid=len(rows),model_calls=0,model_tokens=0,
        fresh_model_metrics=None,rubles=None,elapsed_seconds=time.monotonic()-started,cases=rows)

def main():
    parser=argparse.ArgumentParser(__doc__)
    parser.add_argument("--fixtures",type=Path,default=Path("examples/clinical-semantic-reporting-v1/cases.json"))
    parser.add_argument("--split",choices=("diagnostic","validation"),required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--max-seconds",type=float,required=True)
    args=parser.parse_args()
    if args.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        result=evaluate(read(args.fixtures),args.split,args.max_seconds)
        save(args.output,result)
    print({k:result[k] for k in ("split","sample_size","raw_metrics","active_metrics","clarification_required","required_clarifications_present","section_rows","elapsed_seconds")})
if __name__=="__main__":main()
