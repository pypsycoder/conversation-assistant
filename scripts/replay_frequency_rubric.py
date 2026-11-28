"""Explicit paired reanalysis with a separate version of an existing gold corpus."""
import argparse
import copy
import subprocess
import sys
from pathlib import Path
from backend.nightly_research import read,save,digest,score
from scripts.evaluate_complaint_quote_repair import section_metrics

def replay(evidence_path,gold_dir,output_dir):
    old=read(evidence_path);cases=[]
    for case in old["cases"]:
        cid=case["id"];gp=gold_dir/(cid+".gold.json");gold=read(gp)
        assert gold["parent_gold_sha256"]==case["gold_sha256"]
        item=dict(id=cid,parent_gold_sha256=case["gold_sha256"],gold_sha256=digest(gp))
        for side in ["control","candidate"]:
            result=case[side]["result"]
            wrapper=dict(parsed=result,origin="rubric-v2 paired reanalysis "+side,original_response_sha256=case["raw_response_sha256"])
            folder=output_dir/cid/side;save(folder/"answer.json",wrapper)
            review=copy.deepcopy(case[side]["review"])
            review.update(response_sha256=digest(folder/"answer.json"),gold_sha256=digest(gp))
            save(folder/"review.json",review)
            command=[sys.executable,"-B","-m","backend.nightly_research","score","--gold",str(gp),"--response",str(folder/"answer.json"),"--review",str(folder/"review.json"),"--output",str(folder/"metrics.json")]
            subprocess.run(command,check=True,capture_output=True,text=True,encoding="utf-8")
            metrics=read(folder/"metrics.json")
            assert metrics==score(gold,result,review)
            for key in ["tp","fp","fn","gold_facts","covered_placements","required_placements","unsupported_atoms","temporal_errors","source_errors","polarity_errors","duplicate_placements"]:
                assert metrics[key]==case[side]["metrics"][key],(cid,side,key)
            item[side]=dict(previous_metrics=case[side]["metrics"],metrics=metrics,sections=section_metrics(gold,review),review=review)
        cases.append(item)
    keys=["tp","fp","fn","gold_facts","covered_placements","required_placements","correct_placements","predicted_placements","unsupported_atoms","temporal_errors","source_errors","polarity_errors","duplicate_placements"]
    totals={side:{k:sum(c[side]["metrics"][k] for c in cases) for k in keys} for side in ["control","candidate"]}
    return dict(evaluation="development paired rubric reanalysis, not a new API experiment",source_evidence_sha256=digest(evidence_path),rubric_version="symptom-frequency-v2",sample_size=len(cases),calls=0,tokens=0,cost_rub=None,assessment="original open manual Codex judgments unchanged; no physician",cases=cases,totals=totals,cli_scores=8)

def main():
    p=argparse.ArgumentParser(__doc__)
    p.add_argument("--evidence",type=Path,required=True);p.add_argument("--gold-dir",type=Path,required=True)
    p.add_argument("--output-dir",type=Path,required=True);p.add_argument("--summary",type=Path,required=True)
    a=p.parse_args();r=replay(a.evidence,a.gold_dir,a.output_dir);save(a.summary,r);print(r["totals"])
if __name__=="__main__":main()
