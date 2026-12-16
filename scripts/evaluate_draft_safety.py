"""Recompute source-grounded draft comparisons from frozen synthetic receipts, no API."""
import argparse
import hashlib
from pathlib import Path
from backend.nightly_research import read,save,digest,score
from backend.clinical_draft import prepare_clinical_draft
from backend.three_sections import provenance_errors
ROOT=Path(__file__).resolve().parents[1]
KEYS=("gold_facts","tp","fp","fn","required_placements","covered_placements","correct_placements","predicted_placements","unsupported_atoms","duplicate_placements","polarity_errors","temporal_errors","source_errors")

def text_digest(path):
 return hashlib.sha256(Path(path).read_bytes().replace(b"\r\n",b"\n")).hexdigest()

def evaluate(evidence,output):
 if output.exists():raise FileExistsError("Output must be new")
 manifest=read(evidence/"manifest.json");rows=[]
 for item in manifest["cases"]:
  source_path=ROOT/item["source"];gold_path=ROOT/item["gold"];response_path=ROOT/item["response"]
  source=read(source_path);gold=read(gold_path);response=read(response_path)
  if source.get("synthetic") is not True:raise ValueError("Synthetic source required")
  if response["response"]["model"]!="GigaChat-3-Ultra:32.9.16.9":raise ValueError("Model revision mismatch")
  folder=evidence/item["evidence"];prepared=prepare_clinical_draft(response["parsed"],source)
  if prepared["draft_result"]!=read(folder/"prepared.json"):raise ValueError("Prepared output mismatch")
  audit=read(folder/"audit.json")
  for key in ("normalization_actions","original_provenance_errors","draft_provenance_errors","semantic_warnings","draft_semantic_warnings","draft_gap_reviews","requires_clinician_review","export_ready"):
   if audit[key]!=prepared[key]:raise ValueError("Audit mismatch")
  if audit["clinical_active"]!=prepared["clinical_view"]["active"] or audit["clinical_history"]!=prepared["clinical_view"]["history"]:raise ValueError("Clinical view mismatch")
  result={"id":item["id"],"group":item["group"]}
  for stage in ("raw","prepared"):
   value=response["parsed"] if stage=="raw" else prepared["draft_result"]
   review=read(folder/("review-"+stage+".json"))
   expected=dict(response_canonical_sha256=text_digest(response_path),gold_canonical_sha256=text_digest(gold_path),source_canonical_sha256=text_digest(source_path))
   if stage=="prepared":expected["prepared_canonical_sha256"]=text_digest(folder/"prepared.json")
   if any(review.get(k)!=v for k,v in expected.items()):raise ValueError("Review hash mismatch")
   if any(j["text"]!=value["sections"][j["row_id"].split(":")[0]][int(j["row_id"].split(":")[1])]["text"] for j in review["rows"]):raise ValueError("Reviewed row mismatch")
   metrics=score(gold,value,review)
   if metrics!=read(folder/("metrics-"+stage+".json")):raise ValueError("Metric mismatch")
   result[stage]=dict(metrics=metrics,provenance_passed=not provenance_errors(value,source))
  result["export_ready"]=prepared["export_ready"];rows.append(result)
 groups={}
 for group in sorted({r["group"] for r in rows}):
  chosen=[r for r in rows if r["group"]==group]
  groups[group]={stage:{k:sum(r[stage]["metrics"][k] for r in chosen) for k in KEYS} for stage in ("raw","prepared")}
  groups[group]["dialogues"]=len(chosen)
 receipts=[read(evidence/("receipt-"+v+"-"+split+".json")) for v in ("v2","v3") for split in ("diagnostic","validation")]
 if any(r["status"]!="completed_for_independent_review" for r in receipts):raise ValueError("Incomplete collection")
 fresh=[read(ROOT/i["response"]) for i in manifest["cases"] if i["group"] in {"v2","v3"}]
 status=read(evidence/"status.json")
 if len(fresh)!=sum(r["calls"] for r in receipts) or len(fresh)!=status["calls"]:raise ValueError("Call ledger mismatch")
 for key in ("prompt_tokens","completion_tokens","total_tokens","precached_prompt_tokens"):
  if sum(r["response"]["usage"].get(key,0) for r in fresh)!=status["usage"][key]:raise ValueError("Token ledger mismatch")
 actual=dict(groups=groups,cases=rows,api_calls=0,physician_reviewed=False)
 if actual!=read(evidence/"expected.json"):raise ValueError("Summary mismatch")
 output.mkdir(parents=True,exist_ok=False);save(output/"summary.json",actual)
 print({g:{k:v for k,v in x.items() if k!="cases"} for g,x in groups.items()})
 return actual
if __name__=="__main__":
 p=argparse.ArgumentParser();p.add_argument("--evidence",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
 a=p.parse_args();evaluate(a.evidence,a.output)
