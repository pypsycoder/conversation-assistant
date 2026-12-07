"""Capture fixed synthetic fresh-record outputs for exact paired regression."""
import argparse,time
from pathlib import Path
from backend.nightly_research import read,save,exclusive_lock,ROOT
from backend.clinical_semantic_pipeline import process_dialogue
PATHS=("examples/clinical-semantics-v1/cases.json","examples/clinical-semantic-reporting-v1/cases.json",
       "examples/clinical-allergy-object-v1/cases.json","examples/clinical-allergy-course-v1/cases.json",
       "examples/clinical-resolved-pronoun-v1/cases.json","examples/clinical-self-report-v1/cases.json")
def capture(max_seconds):
    start=time.monotonic();rows=[]
    for path in PATHS:
        data=read(Path(path))
        for group in ("cases","controls"):
            for c in data.get(group,[]):
                if time.monotonic()-start>=max_seconds:raise TimeoutError("Remaining budget exhausted")
                concepts=c.get("concepts")
                if concepts is None and c.get("concept"):concepts=[c["concept"]]
                rows.append(dict(path=path,id=c.get("id"),result=process_dialogue(c["source"],concepts=concepts)))
    return rows
def main():
    parser=argparse.ArgumentParser(__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--max-seconds",type=float,required=True)
    args=parser.parse_args()
    if args.max_seconds<=0:raise ValueError("No remaining budget")
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        rows=capture(args.max_seconds);save(args.output,rows)
    print(dict(sample_size=len(rows),model_calls=0))
if __name__=="__main__":main()
