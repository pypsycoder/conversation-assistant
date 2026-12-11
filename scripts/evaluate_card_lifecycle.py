"""Lifecycle metadata checks distinct from request groups and clinical metrics."""
import argparse,collections,copy,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_record_updates import record_view,validate_record
from backend.clinical_semantics import canonical,digest
from scripts.evaluate_self_negation import signature,metrics
def grouping(actual,expected):
    a=collections.Counter(canonical(sorted(x))for x in actual);e=collections.Counter(canonical(sorted(x))for x in expected)
    return dict(TP=sum((a&e).values()),FP=sum((a-e).values()),FN=sum((e-a).values()))
def evaluate(fixtures,split,max_seconds):
    assert fixtures["synthetic"]is True
    start=time.monotonic();rows=[];relations=[]
    for c in fixtures["scenarios"]:
        if c["split"]!=split:continue
        views=[]
        for fi,f in enumerate(c["frames"]):
            if time.monotonic()-start>=max_seconds:raise TimeoutError("Remaining budget exhausted")
            rec=copy.deepcopy(f["record"]);before=copy.deepcopy(rec);validate_record(rec)
            view=record_view(rec);projection=view["clarification_cards"];cards=projection["cards"]
            raw=[q for q in rec["clarifications"]if not q.get("resolved",False)]
            flattened=[q for card in cards for q in card["requests"]]
            assert collections.Counter(canonical(x)for x in flattened)==collections.Counter(canonical(x)for x in raw)
            expected=[[rec["clarifications"][i]["id"]for i in g]for g in f["groups"]]
            covered=0
            for g in f["active_expected"]:
                for section in g["sections"]:
                    for fact in view["active"]:
                        ev=[dict(segment_id=e["segment_id"],quote=e["quote"])for e in fact["evidence"]]
                        if signature(fact)=={k:g[k]for k in signature(fact)}and any(x["text"]==fact["text"]and x["evidence"]==ev for x in view["three_sections"]["sections"][section]):covered+=1;break
            assert rec==before and view==record_view(rec)
            row=dict(id=c["id"],frame=fi,before_record=before,after_record=rec,view=view,groups=grouping([x["request_ids"]for x in cards],expected),
                status_matches=sum(card.get("request_evidence_status")==wanted for card,wanted in zip(cards,f["evidence_statuses"])),
                status_required=len(f["evidence_statuses"]),tokens_present=sum(isinstance(x.get("state_token"),str)and len(x["state_token"])==64 for x in cards),
                clinical_metrics=metrics([signature(x)for x in rec["facts"]],f["expected"]),active_metrics=metrics([signature(x)for x in view["active"]],f["active_expected"]),
                covered_required_sections=covered,required_sections=sum(len(g["sections"])for g in f["active_expected"]),pure=True,repeat_stable=True)
            rows.append(row);views.append(cards)
        for rel in c["relations"]:
            left=views[rel["left"]][rel["left_group"]];right=views[rel["right"]][rel["right_group"]]
            same_id=left["id"]==right["id"]
            present=left.get("state_token")is not None and right.get("state_token")is not None
            passed=same_id and present and((left["state_token"]==right["state_token"])==rel["same"])
            relations.append(dict(id=c["id"],relation=rel,same_group_id=same_id,tokens_present=present,passed=passed))
    total=lambda field:{k:sum(r[field][k]for r in rows)for k in ("TP","FP","FN")}
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",fixture_canonical_sha256=digest(fixtures),split=split,
        scenario_count=len({r["id"]for r in rows}),snapshot_count=len(rows),group_metrics=total("groups"),clinical_metrics=total("clinical_metrics"),active_metrics=total("active_metrics"),
        status_matches=sum(r["status_matches"]for r in rows),status_required=sum(r["status_required"]for r in rows),tokens_present=sum(r["tokens_present"]for r in rows),
        token_relations_passed=sum(r["passed"]for r in relations),token_relations_required=len(relations),covered_required_sections=sum(r["covered_required_sections"]for r in rows),
        required_sections=sum(r["required_sections"]for r in rows),pure=len(rows),repeat_stable=len(rows),model_calls=0,model_tokens=0,rubles=None,
        fresh_model_metrics=None,elapsed_seconds=time.monotonic()-start,cases=rows,relations=relations)
def main():
    p=argparse.ArgumentParser(__doc__);p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-card-lifecycle-v1/scenarios.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--max-seconds",type=float,required=True);a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        r=evaluate(read(a.fixtures),a.split,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","scenario_count","snapshot_count","group_metrics","clinical_metrics","active_metrics","status_matches","status_required","tokens_present","token_relations_passed","token_relations_required")})
if __name__=="__main__":main()
