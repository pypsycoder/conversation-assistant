"""Strict synthetic clinical object criteria; no API or ASR."""
import argparse,collections,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantics import digest,validate_fact,canonical
from backend.clinical_semantic_pipeline import process_dialogue

FIELDS=("concept","state","temporal_scope","temporal_text","subject","qualifier","attributes")
def signature(f):
    return dict(concept=f["concept"],state=f["state"],temporal_scope=f["temporal"]["scope"],
        temporal_text=f["temporal"]["text"],subject=f["subject"],qualifier=f["qualifier"],attributes=f["attributes"])
def metrics(actual,gold):
    a=collections.Counter(canonical(x) for x in actual)
    e=collections.Counter(canonical({k:x[k] for k in FIELDS}) for x in gold)
    return dict(TP=sum((a&e).values()),FP=sum((a-e).values()),FN=sum((e-a).values()))
def evaluate(fixtures,split,max_seconds):
    start=time.monotonic();cases=[];section_rows=collections.Counter()
    for c in fixtures["cases"]:
        if c["split"]!=split:continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Offline budget exhausted")
        r=process_dialogue(c["source"],concepts=c["concepts"])
        facts=r["extraction"]["facts"]
        for f in facts:validate_fact(f,r["extraction"]["source"])
        actual=[signature(f) for f in facts]
        active=[signature(f) for f in r["view"]["active"]]
        sections=r["view"]["three_sections"]["sections"]
        for section,rows in sections.items():section_rows[section]+=len(rows)
        covered=0
        for g in c["expected"]:
            for f in facts:
                if signature(f)=={k:g[k] for k in FIELDS} and any(row["text"]==f["text"] and row["evidence"]==[
                    dict(segment_id=e["segment_id"],quote=e["quote"])for e in f["evidence"]] for row in sections[g["section"]]):
                    covered+=1;break
        cases.append(dict(id=c["id"],expected=c["expected"],actual=actual,
            raw_metrics=metrics(actual,c["expected"]),active=active,active_metrics=metrics(active,c["expected"]),
            covered_required_sections=covered,required_sections=len(c["expected"]),
            sections=sections,facts=facts,source=c["source"],clarifications=r["view"]["clarifications"],
            clarification_required=c["requires_clarification"],provenance_valid=True))
    sums=lambda field:{k:sum(c[field][k]for c in cases)for k in ("TP","FP","FN")}
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",
        fixture_canonical_sha256=digest(fixtures),split=split,sample_size=len(cases),
        gold_criteria=sum(len(c["expected"]) for c in cases),
        raw_metrics=sums("raw_metrics"),active_metrics=sums("active_metrics"),
        covered_required_sections=sum(c["covered_required_sections"]for c in cases),
        required_sections=sum(c["required_sections"]for c in cases),section_rows=dict(section_rows),
        required_clarifications=sum(c["clarification_required"]for c in cases),
        required_clarifications_present=sum(c["clarification_required"] and bool(c["clarifications"])for c in cases),
        elapsed_seconds=time.monotonic()-start,model_calls=0,model_tokens=0,rubles=None,
        fresh_model_metrics=None,cases=cases)
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-allergy-object-v1/cases.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        r=evaluate(read(a.fixtures),a.split,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","sample_size","gold_criteria","raw_metrics","active_metrics","covered_required_sections","required_sections","section_rows","elapsed_seconds")})
if __name__=="__main__":main()
