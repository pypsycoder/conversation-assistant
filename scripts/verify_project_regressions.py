"""Recheck published synthetic outputs on current code, without calling a model."""
import argparse
import contextlib
import io
import statistics
import time
from pathlib import Path

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_record_updates import record_view
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantics import digest
from backend.nightly_research import read, save
from scripts import evaluate_clinical_acceptance, evaluate_draft_fresh_control, evaluate_draft_safety
from scripts.evaluate_draft_safety import text_digest

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "reports/evidence"
ACCEPTANCE = EVIDENCE / "clinical-acceptance-2026-12-17"
SAFETY = EVIDENCE / "draft-safety-2026-12-16"


def reviewed_inputs(folder):
    for item in read(folder / "manifest.json")["cases"]:
        response = (ROOT / item["response"] if "response" in item
                    else folder / item["folder"] / "response.json")
        source = read(ROOT / item["source"])
        if source.get("synthetic") is not True:
            raise ValueError("Synthetic inputs only")
        yield read(response)["parsed"], source


def measure(fn, repetitions):
    expected = fn()
    samples = []
    for _ in range(repetitions):
        start = time.perf_counter()
        actual = fn()
        samples.append(time.perf_counter() - start)
        if actual != expected:
            raise ValueError("Non-deterministic offline result")
    return dict(seconds=samples, median_seconds=statistics.median(samples),
                result_sha256=digest(expected))


def benchmark(repetitions):
    """Time processing alone, excluding imports and reading JSON."""
    cases = list(reviewed_inputs(ACCEPTANCE))
    record = process_dialogue(dict(id="audit", synthetic=True, segments=[
        dict(id=str(i), role="patient", text="Голосов нет.") for i in range(24)
    ]))["record"]
    return dict(
        nine_drafts=measure(lambda: [prepare_clinical_draft(raw, src) for raw, src in cases], repetitions),
        view_24=measure(lambda: record_view(record), repetitions),
    )


def verify(output, repetitions):
    output.mkdir(parents=True, exist_ok=False)
    frozen = read(ACCEPTANCE / "candidate-final.json")
    differences = {}
    for name, old in frozen["files"].items():
        current = text_digest(ROOT / name)
        if current == old["canonical_sha256"]:
            continue
        if not name.startswith(("backend/", "scripts/")) or not name.endswith(".py"):
            raise ValueError("Frozen non-code file changed: " + name)
        differences[name] = dict(original=old["canonical_sha256"], current=current)

    # Reuse every output, review, source and metric check. The original
    # historical evaluator separately requires the exact original code.
    with contextlib.redirect_stdout(io.StringIO()):
        safety = evaluate_draft_safety.evaluate(SAFETY, output / "safety")
        evaluate_draft_fresh_control.evaluate(
            EVIDENCE / "draft-fresh-control-2026-12-16", output / "initial-nf01")
        acceptance = evaluate_clinical_acceptance.compare_outputs(ACCEPTANCE)
    save(output / "acceptance.json", acceptance)
    inputs = [*reviewed_inputs(SAFETY), *reviewed_inputs(ACCEPTANCE)]
    for raw, source in inputs:
        first = prepare_clinical_draft(raw, source)
        again = prepare_clinical_draft(first["draft_result"], source, record=first["clinical_record"])
        if (first["export_ready"] or not first["requires_clinician_review"] or
                first["extraction_result"] != raw or first["draft_row_reviews"] or
                first["draft_result"] != again["draft_result"] or
                first["clinical_record"] != again["clinical_record"] or not again["replayed"]):
            raise ValueError("Review or replay changed: " + source["id"])
    summary = dict(mode="output_regression", original_candidate=frozen["commit"],
                   changed_candidate_files=differences, calls=0,
                   responses=len(inputs), unique_sources=len({digest(s) for _, s in inputs}),
                   safety=safety["groups"], acceptance=acceptance["groups"],
                   clinician_validated=False)
    if repetitions:
        summary["benchmark"] = benchmark(repetitions)
    save(output / "summary.json", summary)
    print(f"Verified {summary['responses']} responses on {summary['unique_sources']} synthetic inputs. "
          f"Code changes vs original candidate: {len(differences)}. No API calls.")
    if repetitions:
        for name, values in summary["benchmark"].items():
            print(name, "median seconds", round(values["median_seconds"], 4))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--repetitions", type=int, default=0, help="Optional offline benchmark")
    args = parser.parse_args()
    if args.repetitions < 0:
        parser.error("Use a nonnegative repetition count")
    verify(args.output, args.repetitions)
