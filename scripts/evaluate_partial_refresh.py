"""Evaluate stored-record refresh with clinical metrics separate from safeguards."""
import argparse,copy,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantics import digest,effective_state,source_ref,validate_fact,ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue
from scripts.evaluate_clinical_objects import signature,FIELDS,metrics
def evaluate(fixtures,snapshots,split,group,max_seconds):
    assert snapshots["synthetic"]is True and snapshots["fixture_canonical_sha256"]==digest(fixtures)
    start=time.monotonic();rows=[];counts={k:0 for k in ("complaints","illness_history","life_history")}
    for c in fixtures["cases"if group=="clinical"else"controls"]:
        if c["split"]!=split:continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Refresh budget exhausted")
        before=copy.deepcopy(snapshots["records"][c["id"]]);original=copy.deepcopy(before)
        source=c.get("update_source",c["source"]);error=None
        try:r=process_dialogue(source,record=before,concepts=c["concepts"])
        except ClinicalContractError as e:
            if c.get("check")!="source_collision":raise
            error=e.code;r=dict(record=before,view=None,replayed=False)
        after=r["record"];assert before==original
        for f in after["facts"]+after["assessments"]:
            s=next(s for s in after["sources"]if source_ref(s)==f["source"]);validate_fact(f,s)
        preserved=all(any(f==old for f in after["facts"])for old in before["facts"])
        assert preserved,c["id"]
        stable=True
        if not error:
            again=process_dialogue(c["source"],record=after,concepts=c["concepts"])
            stable=again["replayed"]and again["record"]==after
        active=r["view"]["active"]if r["view"]else[]
        sections=r["view"]["three_sections"]["sections"]if r["view"]else{k:[]for k in counts}
        for k in counts:counts[k]+=len(sections[k])
        row=dict(id=c["id"],source=source,before_record=original,after_record=after,active=active,sections=sections,
            replayed=r["replayed"],repeat_stable=stable,old_facts_preserved=preserved,error=error)
        if group=="clinical":
            gold=c["expected"];stored=[signature(f)for f in after["facts"]]
            covered=0
            for g in gold:
                for section in g["sections"]:
                    for f in active:
                        ev=[dict(segment_id=e["segment_id"],quote=e["quote"])for e in f["evidence"]]
                        if signature(f)=={k:g[k]for k in FIELDS}and any(x["text"]==f["text"]and x["evidence"]==ev for x in sections[section]):covered+=1;break
            row.update(expected=gold,stored_metrics=metrics(stored,gold),active_metrics=metrics([signature(f)for f in active],gold),
                covered_required_sections=covered,required_sections=sum(len(g["sections"])for g in gold))
        else:
            kind=c["check"];unchanged=after==original
            if kind in {"unchanged","removed_id","corrected","held_proposal","pending_fact","same_value","removed_equivalent","protected_correction","nonfactual_question","held_correction"}:passed=unchanged and r["replayed"]and stable
            elif kind=="refresh_keeps_proposal":
                oldprops=[x["proposal"]for x in before["clarifications"]if x.get("proposal")]
                passed=(not r["replayed"]and stable and any(f["subject"]=="patient"and f["concept"]=="low_mood"and effective_state(f)=="PRESENT"for f in active)
                    and len(before["clarifications"])==len(after["clarifications"])and all(any(x.get("proposal")==p for x in after["clarifications"])for p in oldprops)
                    and not any(f["concept"]=="voices"for f in after["facts"]))
            elif kind=="protected_conflict":
                new=[f for f in after["facts"]if f["id"]not in {x["id"]for x in before["facts"]}]
                passed=stable and bool(new)and all(f["id"]in after["pending_fact_ids"]for f in new)and not any(f["subject"]=="patient"and effective_state(f)=="PRESENT"for f in active)
            elif kind=="source_collision":passed=error=="source_collision"and unchanged
            else:raise ValueError("Unknown frozen control")
            row.update(check=kind,passed=passed)
        rows.append(row)
    result=dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",fixture_canonical_sha256=digest(fixtures),
        snapshots_canonical_sha256=digest(snapshots),split=split,group=group,sample_size=len(rows),section_rows=counts,
        elapsed_seconds=time.monotonic()-start,model_calls=0,model_tokens=0,rubles=None,cases=rows)
    if group=="clinical":
        total=lambda field:{k:sum(r[field][k]for r in rows)for k in ("TP","FP","FN")}
        result.update(gold_criteria=sum(len(r["expected"])for r in rows),stored_metrics=total("stored_metrics"),active_metrics=total("active_metrics"),
            covered_required_sections=sum(r["covered_required_sections"]for r in rows),required_sections=sum(r["required_sections"]for r in rows),
            repeated_stable=sum(r["repeat_stable"]for r in rows))
    else:result.update(passed=sum(r["passed"]for r in rows),clinical_TP_FP_FN=None)
    return result
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-partial-refresh-v1/cases.json"))
    p.add_argument("--snapshots",type=Path,default=Path("examples/clinical-partial-refresh-v1/legacy-snapshots.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True);p.add_argument("--group",choices=("clinical","controls"),required=True)
    p.add_argument("--output",type=Path,required=True);p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):r=evaluate(read(a.fixtures),read(a.snapshots),a.split,a.group,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","group","sample_size","stored_metrics","active_metrics","covered_required_sections","required_sections","passed","elapsed_seconds")if k in r})
if __name__=="__main__":main()
