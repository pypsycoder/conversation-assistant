"""Identify superseded automatic requests in the current view, without mutating storage."""
from backend.clinical_semantics import cite, digest, source_ref
from backend.medication_recall import active_recall


def _automatic_batch(record, source):
    """Match the original full extractor and its audit entries, not a reason alone."""
    from backend.clinical_semantic_extraction import DEFAULT_CONCEPTS

    ref = source_ref(source)
    rid = "extract-" + digest(dict(source=ref, concepts=tuple(DEFAULT_CONCEPTS)))[:32]
    request = record["requests"].get(rid)
    if not request or request.get("source") != ref:
        return None, []
    events = [event for event in record["events"] if event.get("record_revision") == request["revision"]]
    if not events or any(
        event.get("actor_role") != "automatic" or event.get("actor_id") != "automatic-extractor"
        or event["id"] != f"{rid}:{i}" for i, event in enumerate(events)
    ):
        return None, []
    return rid, events


def superseded_recall_items(record, sources, active):
    """A later, active patient statement may supersede a machine prompt in this visit.

    Keep manual requests, decisions, proposed changes, other visits, old source
    versions and the dose. If evidence becomes stale or withheld, show the prompt again.
    """
    hidden, coverage = set(), set()
    for source in sources:
        match = active_recall(source, active)
        if not match:
            continue
        ref = source_ref(source)
        if any(f["source"] == ref and f["review_status"] != "PROPOSED"
               and any(e["segment_id"] == match.initial["id"] for e in f["evidence"])
               for f in record["facts"]):
            continue
        rid, events = _automatic_batch(record, source)
        if not events:
            continue

        def context(turn):
            return [cite(source, turn["id"], turn["text"], kind="context", start=0)]

        question = context(match.followup)
        allowed = [("unanswered_question", question),
                   ("ambiguous_or_unsupported_statement", context(match.initial)),
                   ("ambiguous_or_unsupported_statement", context(match.reply))]
        issued = [e["request"] for e in events if e["operation"] == "REQUEST_CLARIFICATION"
                  and e["outcome"] == "CLARIFICATION"]
        for item in record["clarifications"]:
            if (item["id"].rpartition(":clarification:")[0] != rid or item.get("resolved")
                    or item["code"] != "requested" or item["fact_ids"] or item.get("proposal")):
                continue
            reason, evidence = item["message"], item.get("evidence")
            if ((reason, evidence) in allowed and
                    dict(operation="REQUEST_CLARIFICATION", reason=reason, evidence=evidence) in issued):
                hidden.add(item["id"])

        for event in events:
            fact = event["request"].get("fact")
            if (event["outcome"] == "COVERAGE_ONLY" and fact and fact["source"] == ref
                    and fact["concept"] == "medication_name" and fact["state"] == "NOT_ASSESSED"
                    and fact["assessment_reason"] == "QUESTION_UNANSWERED"
                    and fact["evidence"] == question and fact in record["assessments"]):
                coverage.add(fact["id"])
    return hidden, coverage
