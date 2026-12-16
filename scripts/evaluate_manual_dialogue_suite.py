"""Recompute the ten manual synthetic tests without API calls."""
import argparse
from pathlib import Path
from backend.nightly_research import read,save,digest,score
from backend.three_sections import provenance_errors
ROOT=Path(__file__).resolve().parents[1]

def evaluate(evidence,output):
 if output.exists():raise FileExistsError("Output must be new")
 output.mkdir(parents=True);rows=[]
 for case in read(ROOT/"examples/manual-ten-v1/manifest.json")["cases"]:
  cid=case["id"];response_path=evidence/(cid+"-response.json");gold_path=ROOT/"examples/manual-ten-v1"/case["gold"]
  response=read(response_path);review=read(evidence/(cid+"-review.json"));audit=read(evidence/(cid+"-audit.json"))
  if review["response_sha256"]!=digest(response_path) or review["gold_sha256"]!=digest(gold_path):raise ValueError("Receipt mismatch")
  if response["response"]["model"]!="GigaChat-3-Ultra:32.9.16.9":raise ValueError("Model mismatch")
  raw=response["parsed"];source=read(ROOT/"examples/manual-ten-v1"/case["source"])
  gate=not(response["validation_errors"] or provenance_errors(raw,source))
  if gate!=read(evidence/(cid+"-content-check.json"))["passed"]:raise ValueError("Gate mismatch")
  m=score(read(gold_path),raw,review)
  if m!=read(evidence/(cid+"-metrics.json")):raise ValueError("Metrics mismatch")
  passed=(gate and m["fn"]==0 and m["fp"]==0 and m["covered_placements"]==m["required_placements"] and m["correct_placements"]==m["predicted_placements"] and not audit["forbidden_complaint_rows"] and not audit["gap_errors"] and not audit["metadata_rows"] and not audit.get("misplaced_partial_rows"))
  rows.append(dict(id=cid,passed=passed,source_gate_passed=gate,metrics=m))
  save(output/(cid+"-recomputed.json"),rows[-1])
 keys=["gold_facts","tp","fp","fn","required_placements","covered_placements","correct_placements","predicted_placements"]
 summary=dict(tests=len(rows),passed=[r["id"] for r in rows if r["passed"]],failed=[r["id"] for r in rows if not r["passed"]],metrics={k:sum(r["metrics"][k] for r in rows) for k in keys})
 save(output/"summary.json",summary);print(summary)
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("--evidence",required=True,type=Path);p.add_argument("--output",required=True,type=Path);a=p.parse_args();evaluate(a.evidence,a.output)
