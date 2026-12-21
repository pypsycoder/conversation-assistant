"""Replay the three new mdr controls offline, on the selected historical checkout."""
import argparse
import json
import runpy
from collections import Counter
from pathlib import Path

from backend.clinical_semantics import digest
from backend.nightly_research import read
from backend.research_preflight import REVISION, verified_usage
from backend.three_sections import SCHEMA, SYSTEM_V2, provenance_errors
from scripts.evaluate_unresolved_ultra import checked

# The old checkouts predate the comparison script. Load the common evaluator
# alongside this file, but import the backend from the checkout being tested.
shared = runpy.run_path(str(Path(__file__).with_name("evaluate_medication_reconcile.py")))
INPUT, VARIANTS = shared["INPUT"], shared["VARIANTS"]
EVIDENCE = shared["ROOT"] / "reports/evidence/medication-continuation-2026-12-21"
IDS = ["mdr04", "mdr05", "mdr06"]


def replay_series(variant, records, *, corpus, evidence, views, ids, cases, measure):
    """Check receipt, active facts and history against the selected backend."""
    audit = read(evidence / "audit.json")
    if (variant not in views or list(audit["versions"]) != list(views)
            or [c["id"] for c in cases] != ids or list(audit["cases"]) != ids
            or audit["model"] != REVISION or not audit["tls"] or audit["calls"] != len(cases)
            or audit["status"] != "awaiting_independent_review"):
        raise ValueError("Unexpected continuation")
    if records and variant == "baseline":
        records.mkdir(exist_ok=False)
    totals = {k: Counter() for k in ("raw", *views)}
    usage = Counter()
    seconds = 0
    for case in cases:
        cid = case["id"]
        hashes = audit["cases"][cid]
        source = checked(corpus / case["source"], hashes["source_sha256"])
        gold = checked(corpus / case["gold"], hashes["gold_sha256"])
        review = checked(evidence / f"{cid}.review.json", hashes["review_sha256"])
        receipt = checked(evidence / f"{cid}.response.json", hashes["receipt_lf_sha256"])
        response, raw = receipt["response"], receipt["parsed"]
        choice, = response["choices"]
        system, user = receipt["request"]["messages"]
        if (source["synthetic"] is not True or gold["synthetic"] is not True
                or case["split"] != "validation" or system["content"] != SYSTEM_V2
                or receipt["request"]["response_format"]["schema"] != SCHEMA
                or json.loads(user["content"]) != {"segments": source["segments"]}
                or response["model"] != REVISION or choice["finish_reason"] != "stop"
                or json.loads(choice["message"]["content"]) != raw or receipt["validation_errors"]
                or provenance_errors(raw, source) or hashes["provenance_errors"] or not hashes["eligible"]):
            raise ValueError(f"Invalid Ultra receipt for {cid}")
        verified_usage(response["usage"])
        usage.update(response["usage"])
        seconds += receipt["seconds"]
        path = records / (cid + ".json") if records else None
        if path and variant != "baseline":
            if digest(read(path)) != review["outputs"]["baseline"]["record_sha"]:
                raise ValueError(f"Unexpected baseline record for {cid}")
        actual = shared["evaluate_variant"](variant, raw, source, path)
        expected = dict(review["outputs"][variant])
        if path is None:
            expected.pop("migration", None)
        if actual != expected:
            raise ValueError(f"Changed {variant} output for {cid}")
        if "migration" in actual:
            updated = actual["migration"]
            if (not updated["draft_matches_new"] or updated["groups"] != actual["groups"]
                    or sorted(updated["active"], key=digest) != sorted(actual["active"], key=digest)):
                raise ValueError(f"Upgrade changed content for {cid}")
        measure(totals, review, raw, source, gold, hashes)
    if usage["total_tokens"] != audit["tokens"]:
        raise ValueError("Inconsistent original usage")
    return dict(checked_version=variant, checked_migration=bool(records and variant != "baseline"),
                totals=totals, original_usage=usage, original_generation_seconds=round(seconds, 3),
                replay_calls=0)


def replay(variant="candidate", records=None):
    cases = read(INPUT / "manifest.json")["cases"][3:]
    return replay_series(variant, records, corpus=INPUT, evidence=EVIDENCE,
                         views=VARIANTS, ids=IDS, cases=cases, measure=shared["measure"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="candidate")
    parser.add_argument("--records", type=Path,
                        help="New directory for baseline, same directory for both upgrades")
    args = parser.parse_args()
    print(json.dumps(replay(args.variant, args.records), ensure_ascii=False, indent=2))
