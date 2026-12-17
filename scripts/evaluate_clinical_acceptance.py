"""Recompute frozen synthetic clinical acceptance evidence; no API or credentials."""
import argparse
from pathlib import Path
from backend.nightly_research import read,save,score
from backend.clinical_draft import prepare_clinical_draft
from backend.three_sections import provenance_errors
from scripts.evaluate_draft_safety import text_digest,KEYS
ROOT=Path(__file__).resolve().parents[1]

def compare_outputs(evidence):
 manifest=read(evidence/"manifest.json");rows=[];fresh_usage={k:0 for k in ("prompt_tokens","completion_tokens","total_tokens","precached_prompt_tokens")};fresh_calls=0
 for item in manifest["cases"]:
  source_path=ROOT/item["source"];gold_path=ROOT/item["gold"];folder=evidence/item["folder"];response_path=folder/"response.json"
  source=read(source_path);gold=read(gold_path);response=read(response_path)
  if source.get("synthetic")is not True or response["response"]["model"]!="GigaChat-3-Ultra:32.9.16.9":raise ValueError("Source/model mismatch")
  p=prepare_clinical_draft(response["parsed"],source)
  if p["extraction_result"]!=response["parsed"] or p["draft_result"]!=read(folder/"prepared.json"):raise ValueError("Draft/raw mismatch")
  audit=read(folder/"audit.json")
  for key in ("normalization_actions","draft_gap_reviews","original_provenance_errors","draft_provenance_errors"):
   if audit[key]!=p[key]:raise ValueError("Audit mismatch")
  if audit["active"]!=p["clinical_view"]["active"] or audit["history"]!=p["clinical_view"]["history"]:raise ValueError("Clinical view mismatch")
  metrics={}
  for stage in ("raw","prepared"):
   value=response["parsed"]if stage=="raw"else p["draft_result"];review=read(folder/("review-"+stage+".json"))
   hashes=dict(response_canonical_sha256=text_digest(response_path),source_canonical_sha256=text_digest(source_path),gold_canonical_sha256=text_digest(gold_path))
   if stage=="prepared":hashes["prepared_canonical_sha256"]=text_digest(folder/"prepared.json")
   if any(review.get(k)!=v for k,v in hashes.items()):raise ValueError("Review hash mismatch")
   for row in review["rows"]:
    sec,i=row["row_id"].split(":")
    if row["text"]!=value["sections"][sec][int(i)]["text"]:raise ValueError("Reviewed row mismatch")
   metrics[stage]=score(gold,value,review)
   if metrics[stage]!=read(folder/("metrics-"+stage+".json")):raise ValueError("Metric mismatch")
  if provenance_errors(p["draft_result"],source) or p["export_ready"]:raise ValueError("Prepared gate mismatch")
  if item["fresh"]:
   fresh_calls+=1
   for k in fresh_usage:fresh_usage[k]+=response["response"]["usage"].get(k,0)
  rows.append(dict(id=item["id"],group=item["group"],metrics=metrics))
 groups={}
 for group in ("diagnostic_ac","nf_remaining","final_control","nf_complete"):
  chosen=[r for r in rows if r["id"].startswith("nf")]if group=="nf_complete"else[r for r in rows if r["group"]==group]
  groups[group]=dict(cases=len(chosen),**{stage:{k:sum(r["metrics"][stage][k]for r in chosen)for k in KEYS}for stage in ("raw","prepared")})
 result=dict(groups=groups,cases=rows,fresh_calls=fresh_calls,fresh_usage=fresh_usage,new_api_calls=0)
 if result!=read(evidence/"expected.json"):raise ValueError("Summary/ledger mismatch")
 return result

def evaluate(evidence,output):
 if output.exists():raise FileExistsError("Output must be new")
 result=compare_outputs(evidence)
 for name,h in read(evidence/"candidate-final.json")["files"].items():
  if text_digest(ROOT/name)!=h["canonical_sha256"]:raise ValueError("Frozen candidate/source changed")
 output.mkdir(parents=True,exist_ok=False);save(output/"summary.json",result);print(result["groups"])
 return result
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("--evidence",type=Path,required=True);p.add_argument("--output",type=Path,required=True);a=p.parse_args();evaluate(a.evidence,a.output)
