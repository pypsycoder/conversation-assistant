"""Explicit integration of semantic states with the existing three-section extractor."""
import copy
from backend.clinical_semantics import normalize_source,source_ref,digest,effective_state
from backend.clinical_semantic_extraction import extract_clinical_facts,DEFAULT_CONCEPTS,semantic_check,UNTYPED_ATTACKS_CLARIFICATION,UNPARSED_CORRECTION
from backend.clinical_record_updates import empty_record,validate_record,active_facts,proposals,apply_updates,record_view

def process_dialogue(source,*,record=None,concepts=None,authority=None,distinguish_sleep_duration=False):
    """Analyze supplied text locally; no model, ASR or external API calls."""
    record=empty_record() if record is None else record
    validate_record(record)
    source=normalize_source(source)
    chosen=tuple(DEFAULT_CONCEPTS if concepts is None else concepts)
    request_id="extract-"+digest(dict(source=source_ref(source),concepts=chosen))[:32]
    refresh=False
    eligible=None
    if request_id in record["requests"]:
        stale=[a for a in record["assessments"] if a["source"]==source_ref(source) and
               a["concept"] in chosen and semantic_check(a,source)=="assessment_mismatch"]
        # Recognize independently of history, then protect every persisted fact,
        # including removed/pending facts and proposals awaiting a human decision.
        recognition=extract_clinical_facts(source,concepts=chosen)
        held=[c["proposal"] for c in record["clarifications"] if c.get("proposal")]
        known=record["facts"]+held
        known_ids={f["id"] for f in known}
        def value(f):
            return digest(dict(source=f["source"],speaker=f["speaker"],subject=f["subject"],
                concept=f["concept"],domain=f["domain"],state=effective_state(f),
                temporal=f["temporal"],qualifier=(f["qualifier"] or "").casefold(),
                attributes=f["attributes"]))
        known_values={value(f) for f in known}
        # A held correction must not silently acquire a new automatic target.
        blocked={f["supersedes_fact_id"] for f in recognition["facts"]
                 if f["state"]=="CORRECTED" and f["id"] in known_ids and f.get("supersedes_fact_id")}
        eligible={f["id"] for f in recognition["facts"] if f["id"] not in known_ids
                  and value(f) not in known_values and f["id"] not in blocked}
        # Only this new nonclinical clarification can refresh a cached source
        # without facts or stale coverage. Previously resolved decisions count
        # as recorded too; replay must not reopen them.
        new_untyped=[c for c in recognition["clarifications"] if c["code"] in {UNTYPED_ATTACKS_CLARIFICATION,UNPARSED_CORRECTION} and not any(
            old.get("code")=="requested" and old.get("message")==c["code"]
            and old.get("evidence")==c["evidence"] for old in record["clarifications"])]
        if stale or eligible or new_untyped:
            request_id="extract-refresh-"+digest(dict(source=source_ref(source),concepts=chosen,
                coverage_ids=sorted(a["id"] for a in stale),recognition=recognition))[:32]
            refresh=True
        if not refresh or request_id in record["requests"]:
            return dict(version="clinical-semantics-v1",record=copy.deepcopy(record),
                        view=record_view(record, distinguish_sleep_duration=distinguish_sleep_duration),extraction=None,request=None,replayed=True)
    batch=extract_clinical_facts(source,concepts=chosen,known_facts=active_facts(record,include_conflicted=True),known_history=record["facts"])
    if refresh:
        batch["facts"]=[f for f in batch["facts"] if f["id"] in eligible]
        assessment_ids={f["id"] for f in record["assessments"]}
        batch["assessments"]=[f for f in batch["assessments"] if f["id"] not in assessment_ids]
        batch["clarifications"]=[c for c in batch["clarifications"] if not any(
            old.get("code")=="requested" and old.get("message")==c["code"]
            and old.get("evidence")==c["evidence"] for old in record["clarifications"])]
    request=proposals(batch,record,request_id)
    updated=apply_updates(record,request,source=source,authority=authority)
    return dict(version="clinical-semantics-v1",record=updated,view=record_view(updated, distinguish_sleep_duration=distinguish_sleep_duration),
                extraction=batch,request=request,replayed=False)

def attach_to_three_sections(result,source,*,record=None,concepts=None,authority=None):
    from backend.three_sections import provenance_errors
    if provenance_errors(result,source):
        raise ValueError("Existing extraction must have valid provenance")
    analysis=process_dialogue(source,record=record,concepts=concepts,authority=authority)
    warnings=semantic_warnings(result,source,analysis)
    return dict(extraction_result=copy.deepcopy(result),clinical_record=analysis["record"],
                clinical_view=analysis["view"],semantic_extraction=analysis["extraction"],
                semantic_warnings=warnings,requires_clinician_review=True,export_ready=False,
                replayed=analysis["replayed"])


def semantic_warnings(result,source,analysis):
    warnings=[]
    normalized=normalize_source(source)
    segments={s["id"]:digest(s) for s in normalized["segments"]}
    current_ids={f["id"] for f in analysis["view"]["active"]}
    for index,row in enumerate(result["sections"]["complaints"]):
        referenced=[]
        for fact in analysis["record"]["facts"]:
            for semantic in fact["evidence"]:
                if (semantic["kind"]!="support" or semantic["source_id"]!=normalized["id"]
                        or segments.get(semantic["segment_id"])!=semantic["segment_sha256"]):continue
                if any(e["segment_id"]==semantic["segment_id"] and
                       (e["quote"] in semantic["quote"] or semantic["quote"] in e["quote"])
                       for e in row["evidence"]):
                    referenced.append(fact)
                    break
        if not referenced:
            warnings.append(dict(code="unverified_complaint_semantics",row_id="complaints:"+str(index),fact_ids=[]))
        if any(effective_state(f)!="PRESENT" or f["temporal"]["scope"]!="CURRENT" for f in referenced):
            warnings.append(dict(code="non_current_positive_complaint",row_id="complaints:"+str(index),
                                 fact_ids=[f["id"] for f in referenced]))
        if any(f["id"] not in current_ids for f in referenced):
            warnings.append(dict(code="inactive_or_conflicted_complaint",row_id="complaints:"+str(index),
                                 fact_ids=[f["id"] for f in referenced]))
    from backend.clinical_gap_review import gap_state_warnings
    warnings.extend(gap_state_warnings(result["gaps"],normalized,analysis["view"]["active"]))
    return warnings
