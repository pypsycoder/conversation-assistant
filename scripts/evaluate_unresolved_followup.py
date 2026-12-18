"""Offline A/B comparison for the frozen December 18 interview follow-up."""
import json
from collections import Counter

from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_semantics import cite, digest, normalize_source
from backend.clinical_unresolved import UNANSWERED, UNKNOWN
from backend.nightly_research import read
from scripts.verify_project_regressions import ACCEPTANCE, ROOT, SAFETY, reviewed_inputs


def evidence_ids(groups):
    return {k: [[e["segment_id"] for e in row["evidence"]] for row in rows]
            for k, rows in groups.items()}


def restore(source, groups):
    """Check verbatim evidence and the speaker of each question/answer."""
    normalized = normalize_source(source)
    turns = {s["id"]: s for s in normalized["segments"]}
    out = {UNANSWERED: [], UNKNOWN: []}
    for key, entries in groups.items():
        for ids in entries:
            roles = [turns[i]["role"] for i in ids]
            if roles != (["doctor"] if key == UNANSWERED else ["doctor", "patient"]):
                raise ValueError(f"Unexpected evidence roles: {ids}")
            out[key].append(dict(evidence=[
                cite(normalized, i, turns[i]["text"], kind="context" if role == "doctor" else "support")
                for i, role in zip(ids, roles)]))
    return out


def evaluate():
    audit = read(ROOT / "reports/evidence/unresolved-followup-2026-12-18/comparison.json")
    references = audit["cases"]
    prior = [*reviewed_inputs(SAFETY), *reviewed_inputs(ACCEPTANCE)]
    for index, (raw, source) in enumerate(prior):
        result = prepare_clinical_draft(raw, source)
        groups = result["clinical_view"].pop("unresolved_information")
        ref = references[f"reg-{index}"]
        if (digest(result) != ref["identical_other_fields_sha256"]
                or digest(groups) != ref["old_groups_sha256"]):
            raise ValueError(f"Regression in archived result {index}")
    if len(prior) != 31 or len(references) != 43:
        raise ValueError("Incomplete comparison")
    summary = {"prior_responses_unchanged": len(prior), "generation_calls": 0}
    for cohort, folder in (("ua", "unresolved-ultra-v1"), ("ub", "unresolved-followup-v1")):
        path = ROOT / "examples" / folder
        counts = {"before": Counter(), "after": Counter()}
        for number in range(1, 7):
            case = f"{cohort}{number:02}"
            ref = references[case]
            source = read(path / f"{case}.source.json")
            gold = read(path / f"{case}.gold.json")
            if (source["synthetic"] is not True or digest(source) != ref["source_sha256"]
                    or digest(gold) != ref["gold_sha256"]):
                raise ValueError(f"Inputs changed: {case}")
            if cohort == "ua":
                raw = read(ROOT / f"reports/evidence/unresolved-ultra-2026-12-17/{case}.response.json")
                result = prepare_clinical_draft(raw["parsed"], source)
                current = result["clinical_view"].pop("unresolved_information")
            else:
                result = process_dialogue(source)
                current = result["view"].pop("unresolved_information")
            if (digest(result) != ref["identical_other_fields_sha256"]
                    or digest(restore(source, ref["old_groups"])) != ref["old_groups_sha256"]
                    or restore(source, evidence_ids(current)) != current):
                raise ValueError(f"Record or evidence mismatch: {case}")
            for version, items in (("before", ref["old_groups"]), ("after", evidence_ids(current))):
                exact = True
                for key, label in ((UNANSWERED, "A"), (UNKNOWN, "B")):
                    observed = Counter(ids[-1] for ids in items[key])
                    expected = Counter(gold["unresolved"][key])
                    counts[version][label + "_tp"] += sum((observed & expected).values())
                    counts[version][label + "_fp"] += sum((observed - expected).values())
                    counts[version][label + "_fn"] += sum((expected - observed).values())
                    exact &= expected == observed
                counts[version]["exact"] += int(exact)
        summary[cohort] = counts
    return summary


if __name__ == "__main__":
    print(json.dumps(evaluate(), indent=2))
