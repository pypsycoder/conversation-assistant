"""Read-only diagnostic of draft labels and omissions, independent of clinical scoring."""
import json

from backend.answered_turns import patient_requests
from backend.clinical_draft import prepare_clinical_draft
from backend.clinical_semantics import normalize_source
from backend.clinical_unresolved import UNKNOWN
from scripts.evaluate_patient_requests import INPUT, EVIDENCE, FLAG
from scripts.evaluate_sleep_partial import archive_inputs


def discrepancies(source, result):
    """Report exact links only. Sharing a segment is not proof of semantic agreement."""
    if source.get("synthetic") is not True or result["draft_provenance_errors"]:
        raise ValueError("Unverified synthetic draft")
    src = normalize_source(source)
    requests = patient_requests(src)
    gaps = result["draft_result"]["gaps"]
    labels = []
    cited_unknown = set()
    for gap in gaps:
        if gap["status"] == UNKNOWN:
            cited_unknown.update(e["segment_id"] for e in gap["evidence"])
        if len(gap["evidence"]) == 1:
            ref, = gap["evidence"]
            pair = requests.get(ref["segment_id"])
            if pair and ref["quote"] == pair[1]["text"]:
                labels.append([ref["segment_id"], gap["status"], gap["topic"]])
    missing = []
    for item in result["clinical_view"]["unresolved_information"][UNKNOWN]:
        ref = item["evidence"][-1]
        if (ref["source_id"] == src["id"] and ref["source_revision"] == src["revision"]
                and ref["segment_id"] not in cited_unknown):
            missing.append(ref["segment_id"])
    return dict(request_labels=labels, uncited_unknown=missing)


def scan():
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),
             ("sleep-time-review-v1", "sleep-time-review-2026-12-27"),
             ("sleep-improvement-v1", "sleep-improvement-2026-12-28"),
             ("sleep-past-label-v1", "sleep-past-label-2026-12-29"),
             ("answered-turns-v1", "answered-turns-2026-12-30"),
             (INPUT.name, EVIDENCE.name))
    report = {}
    seen = set()
    for cid, raw, source in archive_inputs(extra):
        if cid in seen:
            raise ValueError("Duplicate case")
        seen.add(cid)
        findings = discrepancies(source, prepare_clinical_draft(raw, source, **FLAG))
        if any(findings.values()):
            report[cid] = findings
    return dict(cases=len(seen), findings=report)


if __name__ == "__main__":
    print(json.dumps(scan(), ensure_ascii=False, indent=2))
