"""Reproduce the frozen synthetic semantic-state checks; no API or ASR."""
import argparse
from collections import Counter
from pathlib import Path
from backend.nightly_research import read,save
from backend.clinical_semantics import digest
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantics import validate_fact

def evaluate(path):
    fixtures=read(path);cases=[];domains=Counter()
    for case in fixtures["cases"]:
        result=process_dialogue(case["source"],concepts=case["concepts"])
        facts=result["view"]["active"]
        assert len(facts)==1,case["id"]
        fact=facts[0]
        expected=case["expected"]
        actual=dict(concept=fact["concept"],state=fact["state"],temporal_scope=fact["temporal"]["scope"],subject=fact["subject"])
        assert actual==expected,case["id"]
        validate_fact(fact,result["extraction"]["source"])
        assert fact["text"]==case["source"]["segments"][1]["text"]
        assert fact["speaker"]==dict(id="patient1",role="patient")
        domains[fact["domain"]]+=1
        cases.append(dict(id=case["id"],expected=expected,actual=actual,
                          citation_and_speaker_valid=True,active_fact=fact))
    return dict(synthetic=True,clinical_review="agent_authored_not_physician_approved",
                fixture_canonical_sha256=digest(fixtures),sample_size=len(cases),passed=len(cases),
                domains=dict(domains),model_calls=0,model_tokens=0,asr_used=False,cases=cases)

def main():
    parser=argparse.ArgumentParser(__doc__)
    parser.add_argument("--fixtures",type=Path,default=Path("examples/clinical-semantics-v1/cases.json"))
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args();result=evaluate(args.fixtures);save(args.output,result)
    print(dict(sample_size=result["sample_size"],passed=result["passed"],domains=result["domains"]))
if __name__=="__main__":main()
