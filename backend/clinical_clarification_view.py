"""Lossless read-only cards for compatible, literally identical clarification evidence."""
import copy
from backend.clinical_semantics import ClinicalContractError,cite,digest
from backend.clinical_semantic_extraction import (
    UNTYPED_ATTACKS_CLARIFICATION,CORRECTION,_subject,reported_frame,untyped_attacks_statement,
)
ALIASES={"ambiguous_or_unsupported_statement",UNTYPED_ATTACKS_CLARIFICATION}
QUESTION="Какие именно приступы имеются в виду?"

def _untyped_evidence(record,request):
    if (request.get("code")!="requested" or request.get("message")not in ALIASES
            or request.get("fact_ids") or request.get("proposal")):return None
    evidence=request.get("evidence",[])
    if not isinstance(evidence,list)or len(evidence)!=1 or not isinstance(evidence[0],dict):return None
    e=evidence[0]
    if e.get("kind")!="context":return None
    try:
        source=next(s for s in record["sources"]if s["id"]==e["source_id"]and s["revision"]==e["source_revision"])
        segment=next(s for s in source["segments"]if s["id"]==e["segment_id"])
        if cite(source,e["segment_id"],e["quote"],kind="context",start=e["start_char"])!=e:return None
        if not segment["role_confirmed"]or segment["role"]not in {"patient","relative"}or reported_frame(segment["text"]):return None
        _,assertion=_subject(segment,e["quote"])
        correction=CORRECTION.fullmatch(assertion.rstrip(".!"))
        if correction:assertion=correction[1]
        if not untyped_attacks_statement(assertion):return None
    except (ClinicalContractError,KeyError,StopIteration,TypeError):
        return None
    return evidence

def clarification_cards(record):
    """Preserve every raw request; no record mutation, resolution or new operation."""
    from backend.clinical_record_updates import validate_record
    validate_record(record)
    cards=[];index={};active=[c for c in record["clarifications"]if not c.get("resolved",False)]
    for request in active:
        evidence=_untyped_evidence(record,request)
        key="untyped:"+digest(evidence)if evidence is not None else "request:"+request["id"]
        if key not in index:
            card=dict(id="clarification-card-"+digest(key)[:32],kind="untyped_attacks"if evidence is not None else"existing",
                      request_ids=[],reasons=[],requests=[])
            if evidence is not None:
                card.update(question=QUESTION,evidence=copy.deepcopy(evidence))
            cards.append(card);index[key]=card
        card=index[key];card["request_ids"].append(request["id"])
        if request["message"]not in card["reasons"]:card["reasons"].append(request["message"])
        card["requests"].append(copy.deepcopy(request))
    return dict(version="clarification-cards-v1",cards=cards,raw_active_requests=len(active),card_count=len(cards),
                clinical_facts_created=0,record_mutated=False)
