"""Strict quote-level clarification metrics, separate from clinical facts."""
import argparse,collections,copy,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantics import digest,canonical,cite,normalize_source,source_ref,validate_fact
from backend.clinical_semantic_pipeline import process_dialogue
from scripts.evaluate_self_negation import signature,metrics
def count(actual,expected):
    a=collections.Counter(canonical(x)for x in actual);e=collections.Counter(canonical(x)for x in expected)
    return dict(TP=sum((a&e).values()),FP=sum((a-e).values()),FN=sum((e-a).values()))
def evaluate(fixtures,snapshots,split,mode,max_seconds):
    assert fixtures["synthetic"]is True and snapshots["fixture_canonical_sha256"]==digest(fixtures)
    start=time.monotonic();rows=[];counts={k:0 for k in ("complaints","illness_history","life_history")};code=fixtures["clarification_code"]
    for c in fixtures["cases"]:
        if c["split"]!=split or(mode=="persisted"and c["group"]!="untyped"):continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Remaining budget exhausted")
        before=copy.deepcopy(snapshots["records"][c["id"]])if mode=="persisted"else None;original=copy.deepcopy(before)
        r=process_dialogue(c["source"],record=before,concepts=c["concepts"]);assert before==original
        after=r["record"];facts=after["facts"];active=r["view"]["active"];sections=r["view"]["three_sections"]["sections"]
        for f in facts+after["assessments"]:
            src=next(s for s in after["sources"]if source_ref(s)==f["source"]);validate_fact(f,src)
        assert before is None or all(old in facts for old in before["facts"])
        src=normalize_source(c["source"]);expected=[dict(code=code,evidence=[cite(src,"a",q,kind="context")],fact_ids=[],has_proposal=False)for q in c["clarification_quotes"]]
        actual=[dict(code=x["message"],evidence=x.get("evidence",[]),fact_ids=x["fact_ids"],has_proposal=bool(x.get("proposal")))for x in after["clarifications"]if x["code"]=="requested"and x["message"]==code]
        if r["extraction"]is not None:
            assert all(x["concepts"]==[]for x in r["extraction"]["clarifications"]if x["code"]==code)
        for x in actual:
            for e in x["evidence"]:assert cite(src,e["segment_id"],e["quote"],kind=e["kind"],start=e["start_char"])==e
        covered=0
        for g in c["expected"]:
            for section in g["sections"]:
                for f in active:
                    ev=[dict(segment_id=e["segment_id"],quote=e["quote"])for e in f["evidence"]]
                    if signature(f)=={k:g[k]for k in signature(f)}and any(x["text"]==f["text"]and x["evidence"]==ev for x in sections[section]):covered+=1;break
        again=process_dialogue(c["source"],record=after,concepts=c["concepts"])
        stable=again["replayed"]and again["record"]==after
        for k in counts:counts[k]+=len(sections[k])
        rows.append(dict(id=c["id"],group=c["group"],source=c["source"],expected_clarifications=expected,actual_clarifications=actual,
            clarification_metrics=count(actual,expected),expected=c["expected"],clinical_metrics=metrics([signature(f)for f in facts],c["expected"]),
            active_metrics=metrics([signature(f)for f in active],c["expected"]),covered_required_sections=covered,required_sections=sum(len(g["sections"])for g in c["expected"]),
            repeat_stable=stable,before_record=original,after_record=after,sections=sections,old_facts_preserved=True))
    total=lambda field:{k:sum(r[field][k]for r in rows)for k in ("TP","FP","FN")}
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",split=split,mode=mode,
        fixture_canonical_sha256=digest(fixtures),snapshots_canonical_sha256=digest(snapshots),sample_size=len(rows),untyped_sources=sum(c["group"]=="untyped"for c in rows),
        clarification_metrics=total("clarification_metrics"),clinical_metrics=total("clinical_metrics"),active_metrics=total("active_metrics"),
        clinical_gold_criteria=sum(len(c["expected"])for c in rows),section_rows=counts,covered_required_sections=sum(c["covered_required_sections"]for c in rows),
        required_sections=sum(c["required_sections"]for c in rows),repeated_stable=sum(c["repeat_stable"]for c in rows),model_calls=0,model_tokens=0,
        rubles=None,fresh_model_metrics=None,elapsed_seconds=time.monotonic()-start,cases=rows)
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-untyped-attacks-v1/cases.json"))
    p.add_argument("--snapshots",type=Path,default=Path("examples/clinical-untyped-attacks-v1/legacy-snapshots.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True);p.add_argument("--mode",choices=("fresh","persisted"),required=True)
    p.add_argument("--output",type=Path,required=True);p.add_argument("--max-seconds",type=float,required=True);a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        r=evaluate(read(a.fixtures),read(a.snapshots),a.split,a.mode,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","mode","sample_size","clarification_metrics","clinical_metrics","active_metrics","covered_required_sections","required_sections","repeated_stable")})
if __name__=="__main__":main()
