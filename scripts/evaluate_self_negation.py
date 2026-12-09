"""Strict complete negation criteria, active history and persisted refresh."""
import argparse,collections,copy,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantics import digest,canonical,effective_state,validate_fact,source_ref
from backend.clinical_semantic_pipeline import process_dialogue
from scripts.evaluate_clinical_objects import FIELDS as BASE_FIELDS,signature as base_signature
FIELDS=BASE_FIELDS+("effective_state",)
def signature(f):
    return dict(base_signature(f),effective_state=effective_state(f))
def metrics(actual,gold):
    a=collections.Counter(canonical(x)for x in actual)
    e=collections.Counter(canonical({k:x[k]for k in FIELDS})for x in gold)
    return dict(TP=sum((a&e).values()),FP=sum((a-e).values()),FN=sum((e-a).values()))
def evaluate(fixtures,snapshots,split,group,mode,max_seconds):
    assert fixtures["synthetic"]is True
    assert snapshots["fixture_canonical_sha256"]==digest(fixtures)
    start=time.monotonic();rows=[];counts={k:0 for k in ("complaints","illness_history","life_history")}
    for c in fixtures["cases"if group=="clinical"else"controls"]:
        if c["split"]!=split:continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Remaining budget exhausted")
        before=copy.deepcopy(snapshots["records"][c["id"]])if mode=="persisted"else None
        original=copy.deepcopy(before)
        r=process_dialogue(c["source"],record=before,concepts=c["concepts"])
        assert before==original
        after=r["record"];facts=after["facts"];active=r["view"]["active"];sections=r["view"]["three_sections"]["sections"]
        for f in facts+after["assessments"]:
            src=next(s for s in after["sources"]if source_ref(s)==f["source"]);validate_fact(f,src)
        preserved=before is None or all(old in facts for old in before["facts"])
        assert preserved,c["id"]
        again=process_dialogue(c["source"],record=after,concepts=c["concepts"])
        stable=again["replayed"]and again["record"]==after
        for k in counts:counts[k]+=len(sections[k])
        row=dict(id=c["id"],source=c["source"],facts=facts,active=active,sections=sections,
            clarifications=r["view"]["clarifications"],before_record=original,after_record=after,
            old_facts_preserved=preserved,repeat_stable=stable,provenance_valid=True)
        if group=="clinical":
            gold=c["expected"];ag=c["active_expected"];covered=0
            for g in ag:
                for section in g["sections"]:
                    for f in active:
                        ev=[dict(segment_id=e["segment_id"],quote=e["quote"])for e in f["evidence"]]
                        if signature(f)=={k:g[k]for k in FIELDS}and any(x["text"]==f["text"]and x["evidence"]==ev for x in sections[section]):covered+=1;break
            row.update(expected=gold,active_expected=ag,raw_metrics=metrics([signature(f)for f in facts],gold),
                active_metrics=metrics([signature(f)for f in active],ag),covered_required_sections=covered,
                required_sections=sum(len(g["sections"])for g in ag),complaint_rows=len(sections["complaints"]))
        else:
            kind=c["check"]
            if kind=="abstain":passed=not facts and bool(r["view"]["clarifications"])
            elif kind=="unknown":passed=len(facts)==1 and effective_state(facts[0])=="UNKNOWN"and facts[0]["temporal"]["scope"]=="CURRENT"
            elif kind=="not_assessed":passed=not facts and bool(after["assessments"])and all(f["state"]=="NOT_ASSESSED"for f in after["assessments"])
            else:raise ValueError("Unknown frozen control")
            row.update(check=kind,passed=passed and not sections["complaints"]and stable)
        rows.append(row)
    result=dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",fields_version=fixtures["fields_version"],
        fixture_canonical_sha256=digest(fixtures),snapshots_canonical_sha256=digest(snapshots),split=split,group=group,mode=mode,
        sample_size=len(rows),section_rows=counts,elapsed_seconds=time.monotonic()-start,model_calls=0,model_tokens=0,
        rubles=None,fresh_model_metrics=None,repeated_stable=sum(r["repeat_stable"]for r in rows),cases=rows)
    if group=="clinical":
        total=lambda f:{k:sum(r[f][k]for r in rows)for k in ("TP","FP","FN")}
        result.update(gold_criteria=sum(len(r["expected"])for r in rows),active_gold_criteria=sum(len(r["active_expected"])for r in rows),
            raw_metrics=total("raw_metrics"),active_metrics=total("active_metrics"),
            covered_required_sections=sum(r["covered_required_sections"]for r in rows),required_sections=sum(r["required_sections"]for r in rows))
    else:result.update(passed=sum(r["passed"]for r in rows),clinical_TP_FP_FN=None)
    return result
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-self-negation-v1/cases.json"))
    p.add_argument("--snapshots",type=Path,default=Path("examples/clinical-self-negation-v1/legacy-snapshots.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True)
    p.add_argument("--group",choices=("clinical","controls"),required=True)
    p.add_argument("--mode",choices=("fresh","persisted"),default="fresh")
    p.add_argument("--output",type=Path,required=True);p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    if a.mode=="persisted"and a.group=="controls":raise ValueError("Persisted gold covers clinical cases only")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        result=evaluate(read(a.fixtures),read(a.snapshots),a.split,a.group,a.mode,a.max_seconds);save(a.output,result)
    print({k:result[k]for k in ("split","group","mode","sample_size","raw_metrics","active_metrics","covered_required_sections","required_sections","passed","repeated_stable")if k in result})
if __name__=="__main__":main()
