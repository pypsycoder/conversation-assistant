"""Limited pronoun safety/history controls, separate from clinical TP."""
import argparse,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantics import digest,effective_state,validate_fact
from backend.clinical_semantic_pipeline import process_dialogue
def evaluate(fixtures,split,max_seconds):
    start=time.monotonic();cases=[]
    for c in fixtures["controls"]:
        if c["split"]!=split:continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Offline budget exhausted")
        r=process_dialogue(c["source"],concepts=c["concepts"])
        facts=r["extraction"]["facts"];active=r["view"]["active"];history=r["view"]["history"]
        for f in facts:validate_fact(f,r["extraction"]["source"])
        kind=c["check"]
        if kind=="abstain":passed=not facts and bool(r["view"]["clarifications"])
        elif kind=="no_allergy":passed=not any(f["concept"]=="drug_allergy"for f in facts)
        elif kind=="past_only":passed=len(facts)==1 and effective_state(facts[0])=="PRESENT" and facts[0]["temporal"]["scope"]=="PAST"
        elif kind=="corrected_current":
            passed=(len(active)==1 and active[0]["state"]=="CORRECTED" and effective_state(active[0])=="PRESENT" and
                active[0]["temporal"]["scope"]=="CURRENT" and len(history)==2 and history[0]["state"]=="RESOLVED" and
                active[0]["supersedes_fact_id"]==history[0]["id"])
        elif kind=="separate_subjects":
            passed=(len(active)==2 and {(f["subject"],effective_state(f),f["temporal"]["scope"])for f in active}==
                {("relative:mother","RESOLVED","PAST_TO_CURRENT"),("patient","PRESENT","CURRENT")})
        else:raise ValueError("Unknown frozen control")
        cases.append(dict(id=c["id"],check=kind,passed=passed,source=c["source"],facts=facts,
            active=active,history=history,sections=r["view"]["three_sections"],
            clarifications=r["view"]["clarifications"],provenance_valid=True))
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",
        fixture_canonical_sha256=digest(fixtures),split=split,sample_size=len(cases),passed=sum(c["passed"]for c in cases),
        clinical_TP_FP_FN=None,note="Limited safety/history checks, not full clinical labels or clinical TP.",
        elapsed_seconds=time.monotonic()-start,model_calls=0,model_tokens=0,cases=cases)
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-resolved-pronoun-v1/cases.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        r=evaluate(read(a.fixtures),a.split,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","sample_size","passed","clinical_TP_FP_FN","elapsed_seconds")})
if __name__=="__main__":main()
