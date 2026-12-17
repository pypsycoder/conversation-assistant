"""Independent manual tests: collect content failures, stop on transport/receipt/model errors."""
import argparse
import time
from pathlib import Path
from backend.gigachat import GigaChatClient
from backend.three_sections import SYSTEM_V2,SCHEMA,provenance_errors
from backend.nightly_research import save,digest,exclusive_lock,ROOT
from backend.research_preflight import (
    MODEL, REVISION, prepare_cases, reject_pending, token_reserve, verified_usage,
)

def run_suite(corpus,output,max_calls,max_tokens,max_seconds,prompt_path=None,split=None,api_interface_index=None,api_source_address=None):
    if output.exists():raise FileExistsError("Output must be new")
    selected,hashes=prepare_cases(corpus,split)
    files=[Path(__file__),ROOT/"backend/gigachat.py",ROOT/"backend/three_sections.py",
           ROOT/"backend/research_preflight.py"]
    prompt=prompt_path.read_text(encoding="utf-8") if prompt_path else SYSTEM_V2
    if prompt_path:files.append(prompt_path)
    hashes.update({str(p.resolve()):digest(p) for p in files})
    began=time.monotonic();calls=tokens=0;summary=dict(status="running",cases=[],manual=True)
    with exclusive_lock(ROOT/"data/nightly/research.lock"):
        output.mkdir(parents=True,exist_ok=False)
        save(output/"freeze.json",dict(files=hashes,system_prompt=prompt,max_calls=max_calls,max_tokens=max_tokens,max_seconds=max_seconds,expected_revision=REVISION,api_interface_index=api_interface_index,split=split))
        try:
            reject_pending(ROOT/"data/nightly",corpus,selected,hashes)
            transport=dict(api_interface_index=api_interface_index,api_source_address=api_source_address) if api_interface_index is not None else dict(api_proxy="http://127.0.0.1:10809")
            client=GigaChatClient(use_system_proxy=False,**transport)
            info=client.models()
            if info["selected_model"]!=MODEL:raise RuntimeError("Wrong model")
            for c,source in selected:
                if any(digest(Path(p))!=h for p,h in hashes.items()):raise RuntimeError("Frozen inputs changed")
                data=dict(segments=source["segments"])
                reserve=token_reserve(data,prompt,SCHEMA)
                if calls>=max_calls or tokens+reserve>max_tokens or time.monotonic()-began+120>=max_seconds:raise RuntimeError("Budget exhausted")
                folder=output/c["id"];save(folder/"attempt.json",dict(receipt="pending",source_sha256=hashes[str((corpus/c["source"]).resolve())]))
                calls+=1;answer=client.generate_structured(prompt,data,SCHEMA,max_tokens=3000);save(folder/"response.json",answer)
                usage=answer["response"].get("usage",{})
                tokens+=verified_usage(usage)
                if tokens>max_tokens:raise RuntimeError("Reported usage exceeds budget")
                if answer["response"].get("model")!=REVISION:raise RuntimeError("Changed model revision")
                errors=answer["validation_errors"] or (["unparsed"] if answer["parsed"] is None else provenance_errors(answer["parsed"],source))
                save(folder/"content-check.json",dict(passed=not errors,errors=errors,export_ready=False))
                summary["cases"].append(dict(id=c["id"],content_gate_passed=not errors,usage=usage,seconds=answer["seconds"]))
                if calls<len(selected):time.sleep(2)
            if any(digest(Path(p))!=h for p,h in hashes.items()):raise RuntimeError("Frozen inputs changed")
            summary["status"]="completed_for_independent_review"
        except Exception as error:
            summary.update(status="stopped",error_type=type(error).__name__)
        summary.update(calls=calls,tokens=tokens,seconds=time.monotonic()-began)
        save(output/"summary.json",summary)
    print(summary)
    return summary

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--corpus",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
    p.add_argument("--max-calls",type=int,required=True);p.add_argument("--max-tokens",type=int,required=True);p.add_argument("--max-seconds",type=int,required=True)
    p.add_argument("--prompt",type=Path);p.add_argument("--split",choices=["diagnostic","validation"])
    p.add_argument("--api-interface-index",type=int);p.add_argument("--api-source-address")
    a=p.parse_args();result=run_suite(a.corpus,a.output,a.max_calls,a.max_tokens,a.max_seconds,a.prompt,a.split,a.api_interface_index,a.api_source_address)
    raise SystemExit(0 if result["status"]=="completed_for_independent_review" else 1)
