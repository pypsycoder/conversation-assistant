"""Offline replay of a partially collected fresh synthetic control, without API calls."""
import argparse
from pathlib import Path
from backend.nightly_research import read,save,score
from backend.three_sections import link_sources,SYSTEM_V2
from backend.clinical_draft import prepare_clinical_draft
from scripts.evaluate_draft_safety import text_digest
ROOT=Path(__file__).resolve().parents[1]

def evaluate(evidence,output):
 if output.exists():raise FileExistsError("Output must be new")
 corpus=ROOT/"examples/draft-fresh-control-v1";manifest=read(corpus/"manifest.json");rows=[];unsent=[]
 for case in manifest["cases"]:
  folder=evidence/case["id"];response_path=folder/"response.json"
  if not response_path.exists():
   if (folder/"attempt.json").exists():raise ValueError("Unknown receipt is not an unsent case")
   unsent.append(case["id"]);continue
  response=read(response_path);source=read(corpus/case["source"]);gold=read(corpus/case["gold"])
  if response["response"]["model"]!="GigaChat-3-Ultra:32.9.16.9":raise ValueError("Model mismatch")
  p=prepare_clinical_draft(response["parsed"],source)
  if p["draft_result"]!=read(folder/"prepared.json"):raise ValueError("Draft mismatch")
  if link_sources(response["parsed"],source)!=read(folder/"linked-replayed.json"):raise ValueError("Source link mismatch")
  audit=read(folder/"audit.json")
  if p["clinical_view"]["active"]!=audit["active"] or p["clinical_view"]["history"]!=audit["history"]:raise ValueError("Clinical view mismatch")
  metrics={}
  for stage in ("raw","prepared"):
   review=read(folder/("review-"+stage+".json"));value=response["parsed"] if stage=="raw" else p["draft_result"]
   checks=dict(response_canonical_sha256=text_digest(response_path),source_canonical_sha256=text_digest(corpus/case["source"]),gold_canonical_sha256=text_digest(corpus/case["gold"]))
   if stage=="prepared":checks["prepared_canonical_sha256"]=text_digest(folder/"prepared.json")
   if any(review.get(k)!=v for k,v in checks.items()):raise ValueError("Review hash mismatch")
   for j in review["rows"]:
    sec,i=j["row_id"].split(":")
    if j["text"]!=value["sections"][sec][int(i)]["text"]:raise ValueError("Reviewed row mismatch")
   metrics[stage]=score(gold,value,review)
   if metrics[stage]!=read(folder/("metrics-"+stage+".json")):raise ValueError("Metrics mismatch")
  current=[f["attributes"]["dose"] for f in p["clinical_view"]["active"] if f["concept"]=="medication_use" and f["temporal"]["scope"]=="CURRENT"]
  past=[f for f in p["clinical_view"]["active"] if f["concept"]=="medication_use" and f["temporal"]["scope"]=="PAST"]
  if current!=["5 мг"] or len(past)!=1 or past[0]["temporal"]["text"]!="В 2017 году" or past[0]["attributes"]!={"dose":"5 мг","regimen":"утром"}:raise ValueError("Dose/history regression")
  if not any(f["concept"]=="persecutory_concern" and f["state"]=="NOT_ASSESSED" for f in p["clinical_view"]["assessments"]):raise ValueError("Unasked became a clinical assertion")
  rows.append(dict(id=case["id"],metrics=metrics,provider_total_tokens=response["response"]["usage"]["total_tokens"]))
 status=dict(evaluated=len(rows),unqueried=unsent,cases=rows,new_api_calls=0)
 if status!=read(evidence/"expected.json"):raise ValueError("Summary mismatch")
 output.mkdir(parents=True,exist_ok=False);save(output/"summary.json",status);print(status)
 return status
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("--evidence",type=Path,required=True);p.add_argument("--output",type=Path,required=True);a=p.parse_args();evaluate(a.evidence,a.output)
