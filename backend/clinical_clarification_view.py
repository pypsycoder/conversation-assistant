"""Lossless read-only cards for compatible, literally identical clarification evidence."""
import copy
from backend.clinical_semantics import ClinicalContractError,cite,digest,source_ref,require_schema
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
        require_schema("evidence",e)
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


def _request_context(record,requests):
    """Describe request citations only, never clinical truth or proposal evidence."""
    latest={}
    for source in record["sources"]:
        if source["revision"]>latest.get(source["id"],{}).get("revision",0):latest[source["id"]]=source
    evidence=[];invalid=False;older=False;referenced=set()
    for request in requests:
        values=request.get("evidence",[])
        if not isinstance(values,list):
            invalid=True;continue
        evidence.extend(values)
    for e in evidence:
        if not isinstance(e,dict):
            invalid=True;continue
        if isinstance(e.get("source_id"),str):referenced.add(e["source_id"])
        try:
            require_schema("evidence",e)
            if e.get("kind")not in {"support","context"}:raise ClinicalContractError("evidence","Unsupported citation kind")
            source=next(s for s in record["sources"]if s["id"]==e["source_id"]and s["revision"]==e["source_revision"])
            if cite(source,e["segment_id"],e["quote"],kind=e["kind"],start=e["start_char"])!=e:
                invalid=True;continue
            older=older or source["revision"]<latest[source["id"]]["revision"]
        except (ClinicalContractError,KeyError,StopIteration,TypeError):
            invalid=True
    heads=[source_ref(latest[id])for id in sorted(referenced)if id in latest]
    status="unverifiable"if invalid else"no_evidence"if not evidence else"older_source"if older else"current_source"
    return status,heads

def clarification_cards(record):
    """Preserve every raw request; no record mutation, resolution or new operation."""
    from backend.clinical_record_updates import validate_record, active_facts
    from backend.clinical_recall_view import superseded_recall_items
    validate_record(record)
    latest = {}
    for source in record["sources"]:
        if source["revision"] > latest.get(source["id"], {}).get("revision", 0):
            latest[source["id"]] = source
    hidden, _ = superseded_recall_items(record, latest.values(), active_facts(record))
    return _cards_for_validated_record(record, hidden)


def _cards_for_validated_record(record, hidden=frozenset()):
    cards=[];index={};active=[c for c in record["clarifications"]if not c.get("resolved",False)]
    for request in active:
        if request["id"] in hidden:
            continue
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
    for card in cards:
        status,heads=_request_context(record,card["requests"])
        card["request_evidence_status"]=status
        # A stable group id is not a cache version. Keep updates local to this
        # card and its referenced sources; never infer a clinical reopening.
        card["state_token"]=digest(dict(version="clarification-card-state-v1",
            requests=sorted(card["requests"],key=lambda x:x["id"]),source_heads=heads,
            request_evidence_status=status,kind=card["kind"],question=card.get("question")))
    result = dict(version="clarification-cards-v1",cards=cards,raw_active_requests=len(active),card_count=len(cards),
                  clinical_facts_created=0,record_mutated=False)
    if hidden:
        result["superseded_requests"] = copy.deepcopy([c for c in active if c["id"] in hidden])
    return result
