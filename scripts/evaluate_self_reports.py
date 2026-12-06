"""Strict self-report criteria with all required sections and separate controls."""
import argparse,collections,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantics import digest,effective_state,validate_fact
from backend.clinical_semantic_pipeline import process_dialogue
from scripts.evaluate_clinical_objects import signature,FIELDS,metrics

def evaluate(fixtures,split,group,max_seconds):
    start=time.monotonic();cases=[];section_rows=collections.Counter()
    for c in fixtures["cases"if group=="clinical"else"controls"]:
        if c["split"]!=split:continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Offline budget exhausted")
        r=process_dialogue(c["source"],concepts=c["concepts"])
        facts=r["extraction"]["facts"];active=r["view"]["active"];history=r["view"]["history"]
        for f in facts:validate_fact(f,r["extraction"]["source"])
        sections=r["view"]["three_sections"]["sections"]
        for section,rows in sections.items():section_rows[section]+=len(rows)
        row=dict(id=c["id"],source=c["source"],facts=facts,active=active,history=history,
            sections=sections,clarifications=r["view"]["clarifications"],provenance_valid=True)
        if group=="clinical":
            actual=[signature(f)for f in facts]
            covered=0
            for g in c["expected"]:
                for section in g["sections"]:
                    for f in facts:
                        ev=[dict(segment_id=e["segment_id"],quote=e["quote"])for e in f["evidence"]]
                        if signature(f)=={k:g[k]for k in FIELDS}and any(x["text"]==f["text"]and x["evidence"]==ev for x in sections[section]):
                            covered+=1;break
            row.update(expected=c["expected"],actual=actual,raw_metrics=metrics(actual,c["expected"]),
                active_metrics=metrics([signature(f)for f in active],c["expected"]),
                covered_required_sections=covered,required_sections=sum(len(g["sections"])for g in c["expected"]))
        else:
            kind=c["check"]
            if kind=="abstain":passed=not facts and bool(r["view"]["clarifications"])
            elif kind=="no_positive":passed=not any(effective_state(f)=="PRESENT"for f in facts)
            elif kind=="negated":passed=bool(facts)and all(effective_state(f)=="NEGATED"for f in facts)
            elif kind=="history_current":
                passed=len(active)==2 and {(f["concept"],f["temporal"]["scope"],effective_state(f))for f in active}=={
                    ("low_mood","PAST","PRESENT"),("elevated_mood","CURRENT","PRESENT")}
            elif kind=="corrected_negation":
                passed=len(active)==1 and active[0]["state"]=="CORRECTED"and effective_state(active[0])=="NEGATED"and len(history)==2 and history[0]["state"]=="PRESENT"and active[0]["supersedes_fact_id"]==history[0]["id"]and not sections["complaints"]
            else:raise ValueError("Unknown frozen control")
            row.update(check=kind,passed=passed)
        cases.append(row)
    result=dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",fixture_canonical_sha256=digest(fixtures),
        split=split,group=group,sample_size=len(cases),section_rows=dict(section_rows),
        elapsed_seconds=time.monotonic()-start,model_calls=0,model_tokens=0,rubles=None,fresh_model_metrics=None,cases=cases)
    if group=="clinical":
        sums=lambda field:{k:sum(c[field][k]for c in cases)for k in ("TP","FP","FN")}
        result.update(gold_criteria=sum(len(c["expected"])for c in cases),raw_metrics=sums("raw_metrics"),active_metrics=sums("active_metrics"),
            covered_required_sections=sum(c["covered_required_sections"]for c in cases),required_sections=sum(c["required_sections"]for c in cases))
    else:result.update(passed=sum(c["passed"]for c in cases),clinical_TP_FP_FN=None,note="Limited controls are not clinical TP; no_positive is not proof of negation extraction.")
    return result
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-self-report-v1/cases.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True)
    p.add_argument("--group",choices=("clinical","controls"),required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        r=evaluate(read(a.fixtures),a.split,a.group,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","group","sample_size","raw_metrics","covered_required_sections","required_sections","passed","elapsed_seconds")if k in r})
if __name__=="__main__":main()
