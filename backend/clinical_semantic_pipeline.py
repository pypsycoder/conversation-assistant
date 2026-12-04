"""Explicit integration of semantic states with the existing three-section extractor."""
import copy
from backend.clinical_semantics import normalize_source,source_ref,digest,effective_state
from backend.clinical_semantic_extraction import extract_clinical_facts,DEFAULT_CONCEPTS,semantic_check
from backend.clinical_record_updates import empty_record,validate_record,active_facts,proposals,apply_updates,record_view

def process_dialogue(source,*,record=None,concepts=None,authority=None):
    """Analyze supplied text locally; no model, ASR or external API calls."""
    record=empty_record() if record is None else record
    validate_record(record)
    source=normalize_source(source)
    chosen=tuple(DEFAULT_CONCEPTS if concepts is None else concepts)
    request_id="extract-"+digest(dict(source=source_ref(source),concepts=chosen))[:32]
    if request_id in record["requests"]:
        stale=[a for a in record["assessments"] if a["source"]==source_ref(source) and
               a["concept"] in chosen and semantic_check(a,source)=="assessment_mismatch"]
        if stale:
            # Fingerprint an unfiltered recognition pass, independent of stored
            # fact deduplication. Repeating the same refresh remains idempotent.
            recognition=extract_clinical_facts(source,concepts=chosen)
            request_id="extract-refresh-"+digest(dict(source=source_ref(source),concepts=chosen,
                coverage_ids=sorted(a["id"] for a in stale),recognition=recognition))[:32]
        if not stale or request_id in record["requests"]:
            return dict(version="clinical-semantics-v1",record=copy.deepcopy(record),
                        view=record_view(record),extraction=None,request=None,replayed=True)
    batch=extract_clinical_facts(source,concepts=chosen,known_facts=active_facts(record,include_conflicted=True),known_history=record["facts"])
    request=proposals(batch,record,request_id)
    updated=apply_updates(record,request,source=source,authority=authority)
    return dict(version="clinical-semantics-v1",record=updated,view=record_view(updated),
                extraction=batch,request=request,replayed=False)

def attach_to_three_sections(result,source,*,record=None,concepts=None,authority=None):
    from backend.three_sections import provenance_errors
    if provenance_errors(result,source):
        raise ValueError("Existing extraction must have valid provenance")
    analysis=process_dialogue(source,record=record,concepts=concepts,authority=authority)
    warnings=[]
    current_ids={f["id"] for f in analysis["view"]["active"]}
    for index,row in enumerate(result["sections"]["complaints"]):
        referenced=[]
        for fact in analysis["record"]["facts"]:
            for semantic in fact["evidence"]:
                if semantic["kind"]!="support":continue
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
    return dict(extraction_result=copy.deepcopy(result),clinical_record=analysis["record"],
                clinical_view=analysis["view"],semantic_extraction=analysis["extraction"],
                semantic_warnings=warnings,requires_clinician_review=True,export_ready=False,
                replayed=analysis["replayed"])
