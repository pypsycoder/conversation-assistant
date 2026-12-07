"""Build synthetic snapshots with the old runtime through its actual API."""
import argparse,copy,time
from pathlib import Path
from backend.nightly_research import read,save
from backend.clinical_semantics import normalize_source,cite,make_fact,digest
from backend.clinical_semantic_extraction import extract_clinical_facts,CATALOG
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_record_updates import empty_record,apply_updates,UpdateAuthority
MD=UpdateAuthority(actor_id="synthetic-reviewer",role="clinician",allow_reviewed_changes=True,allow_remove=True)
def build(c):
    src=normalize_source(c["source"]);batch=extract_clinical_facts(src,concepts=c["concepts"])
    record=empty_record()
    if c.get("confirm"):
        choices=batch["facts"]
        f=next(f for f in choices if f["subject"]=="patient"and f["state"]=="NEGATED")if c["confirm"]=="own_negated"else choices[0]
        f=copy.deepcopy(f);f["review_status"]="CONFIRMED"
        record=apply_updates(record,dict(request_id=c["id"]+"-review",expected_revision=0,operations=[dict(operation="SET",fact=f)]),source=src,authority=MD)
    record=process_dialogue(src,concepts=c["concepts"],record=record)["record"]
    kind=c.get("check")
    if c.get("manual"):
        m=c["manual"]
        f=make_fact(src,concept=m["concept"],domain=CATALOG[m["concept"]]["domain"],text=m["quote"],state=m["state"],
            temporal_scope=m["scope"],evidence=[cite(src,"a",m["quote"])],
            review_status="CONFIRMED"if kind in {"removed_id","corrected"}else"PROPOSED")
        op=dict(operation="REQUEST_CLARIFICATION",fact=f,reason="synthetic held proposal")if kind=="held_proposal"else dict(operation="SET",fact=f)
        record=apply_updates(record,dict(request_id=c["id"]+"-manual",expected_revision=record["revision"],operations=[op]),
            source=src,authority=None if kind=="pending_fact"else MD)
        if kind=="removed_id":
            record=apply_updates(record,dict(request_id=c["id"]+"-remove",expected_revision=record["revision"],
                operations=[dict(operation="REMOVE",target_id=f["id"],reason="synthetic authorized removal")]),authority=MD)
        if kind=="corrected":
            q=c["correction"]
            correction=make_fact(src,concept=m["concept"],domain=CATALOG[m["concept"]]["domain"],text=q,state="CORRECTED",corrected_state="NEGATED",
                temporal_scope="CURRENT",evidence=[cite(src,"a",q)],supersedes_fact_id=f["id"],review_status="CONFIRMED")
            record=apply_updates(record,dict(request_id=c["id"]+"-correct",expected_revision=record["revision"],
                operations=[dict(operation="CORRECT",target_id=f["id"],fact=correction,reason="synthetic reviewed correction")]),source=src,authority=MD)
    if kind=="removed_equivalent":
        f=record["facts"][0]
        record=apply_updates(record,dict(request_id=c["id"]+"-remove",expected_revision=record["revision"],
            operations=[dict(operation="REMOVE",target_id=f["id"],reason="synthetic reviewed removal")]),authority=MD)
    if "expected"in c:assert len(record["facts"])==1 and not record["assessments"],c["id"]
    return record
def main():
    p=argparse.ArgumentParser(__doc__);p.add_argument("--fixtures",type=Path,required=True);p.add_argument("--output",type=Path,required=True);p.add_argument("--max-seconds",type=float,required=True)
    a=p.parse_args();start=time.monotonic();f=read(a.fixtures);records={}
    for c in f["cases"]+f["controls"]:
        if time.monotonic()-start>=a.max_seconds:raise TimeoutError("Snapshot budget exhausted")
        assert c["source"]["synthetic"]is True
        records[c["id"]]=build(c)
    save(a.output,dict(synthetic=True,builder_commit="d2e91f4",fixture_canonical_sha256=digest(f),records=records))
    print(dict(snapshots=len(records),elapsed_seconds=time.monotonic()-start))
if __name__=="__main__":main()
