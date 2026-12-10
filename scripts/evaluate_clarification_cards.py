"""Full stored-request partitions, with clinical metrics kept separate."""
import argparse,collections,copy,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_record_updates import record_view,validate_record
from backend.clinical_semantics import digest,canonical,validate_fact,source_ref
from scripts.evaluate_self_negation import signature,metrics
def evaluate(fixtures,records,split,max_seconds):
    assert fixtures["synthetic"]is True and records["fixture_canonical_sha256"]==digest(fixtures)
    start=time.monotonic();rows=[];counts={k:0 for k in ("complaints","illness_history","life_history")}
    for c in fixtures["cases"]:
        if c["split"]!=split:continue
        if time.monotonic()-start>=max_seconds:raise TimeoutError("Remaining budget exhausted")
        record=copy.deepcopy(records["records"][c["id"]]);before=copy.deepcopy(record);validate_record(record)
        view=record_view(record);raw=[x for x in record["clarifications"]if not x.get("resolved",False)]
        projection=view.get("clarification_cards");native=projection is not None
        cards=projection["cards"]if native else[dict(request_ids=[x["id"]],requests=[copy.deepcopy(x)])for x in raw]
        expected=[sorted(raw[i]["id"]for i in g)for g in c["expected_groups"]]
        actual=[sorted(x["request_ids"])for x in cards]
        counter=lambda xs:collections.Counter(canonical(x)for x in xs)
        a,e=counter(actual),counter(expected)
        membership=dict(TP=sum((a&e).values()),FP=sum((a-e).values()),FN=sum((e-a).values()))
        flattened=[x for card in cards for x in card["requests"]]
        assert counter(flattened)==counter(raw)and len(flattened)==len(raw),c["id"]
        kinds_ok=0
        if native:
            for card in cards:
                ix=next((i for i,g in enumerate(expected)if g==sorted(card["request_ids"])),None)
                if ix is not None and card["kind"]==c["expected_kinds"][ix]:kinds_ok+=1
                if card["kind"]=="untyped_attacks":assert card["question"]=="Какие именно приступы имеются в виду?"
        for f in record["facts"]+record["assessments"]:
            s=next(s for s in record["sources"]if source_ref(s)==f["source"]);validate_fact(f,s)
        sections=view["three_sections"]["sections"];covered=0
        for g in c["active_expected"]:
            for section in g["sections"]:
                for f in view["active"]:
                    ev=[dict(segment_id=e["segment_id"],quote=e["quote"])for e in f["evidence"]]
                    if signature(f)=={k:g[k]for k in signature(f)}and any(x["text"]==f["text"]and x["evidence"]==ev for x in sections[section]):covered+=1;break
        assert record==before
        assert record_view(record)==view
        for k in counts:counts[k]+=len(sections[k])
        rows.append(dict(id=c["id"],before_record=before,after_record=record,cards=cards,raw_requests=raw,
            expected_groups=expected,expected_kinds=c["expected_kinds"],group_metrics=membership,kind_matches=kinds_ok,native=native,
            clinical_metrics=metrics([signature(f)for f in record["facts"]],c["expected"]),
            active_metrics=metrics([signature(f)for f in view["active"]],c["active_expected"]),
            covered_required_sections=covered,required_sections=sum(len(g["sections"])for g in c["active_expected"]),
            pure=True,repeat_stable=True,view=view))
    total=lambda f:{k:sum(r[f][k]for r in rows)for k in ("TP","FP","FN")}
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",split=split,sample_size=len(rows),
        fixture_canonical_sha256=digest(fixtures),records_canonical_sha256=digest(records),group_metrics=total("group_metrics"),
        clinical_metrics=total("clinical_metrics"),active_metrics=total("active_metrics"),raw_requests=sum(len(x["raw_requests"])for x in rows),
        cards=sum(len(x["cards"])for x in rows),expected_cards=sum(len(x["expected_groups"])for x in rows),kind_matches=sum(x["kind_matches"]for x in rows),
        section_rows=counts,covered_required_sections=sum(x["covered_required_sections"]for x in rows),required_sections=sum(x["required_sections"]for x in rows),
        pure=len(rows),repeat_stable=len(rows),model_calls=0,model_tokens=0,rubles=None,fresh_model_metrics=None,
        elapsed_seconds=time.monotonic()-start,cases=rows)
def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--fixtures",type=Path,default=Path("examples/clinical-clarification-cards-v1/cases.json"))
    p.add_argument("--records",type=Path,default=Path("examples/clinical-clarification-cards-v1/legacy-records.json"))
    p.add_argument("--split",choices=("diagnostic","validation"),required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args()
    if a.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        r=evaluate(read(a.fixtures),read(a.records),a.split,a.max_seconds);save(a.output,r)
    print({k:r[k]for k in ("split","sample_size","group_metrics","clinical_metrics","active_metrics","raw_requests","cards","expected_cards","kind_matches","covered_required_sections","required_sections")})
if __name__=="__main__":main()
