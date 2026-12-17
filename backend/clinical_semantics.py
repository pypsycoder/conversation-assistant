"""Versioned clinical assertions and literal, speaker-bound text provenance."""
import copy
import hashlib
import json
from enum import StrEnum
from pathlib import Path
from jsonschema import Draft202012Validator

ROOT=Path(__file__).resolve().parents[1]
CONTRACT=json.loads((ROOT/"contracts/clinical-semantics-v1.schema.json").read_text(encoding="utf-8"))
class ClinicalState(StrEnum):
    PRESENT="PRESENT"
    NEGATED="NEGATED"
    UNKNOWN="UNKNOWN"
    NOT_ASSESSED="NOT_ASSESSED"
    RESOLVED="RESOLVED"
    CORRECTED="CORRECTED"
class UpdateOperation(StrEnum):
    SET="SET"
    KEEP="KEEP"
    APPEND_EVENT="APPEND_EVENT"
    CORRECT="CORRECT"
    REMOVE="REMOVE"
    REQUEST_CLARIFICATION="REQUEST_CLARIFICATION"
class ClinicalContractError(ValueError):
    def __init__(self,code,message):
        self.code=code
        super().__init__(code+": "+message)

def canonical(value):
    return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()
_VALIDATORS={name:Draft202012Validator({"$schema":CONTRACT["$schema"],
    "$ref":"#/$defs/"+name,"$defs":CONTRACT["$defs"]}) for name in CONTRACT["$defs"]}

def require_schema(name,value):
    error=next(_VALIDATORS[name].iter_errors(value),None)
    if error is not None:
        raise ClinicalContractError("schema",str(list(error.absolute_path))+": "+error.message)

def normalize_source(raw):
    if not isinstance(raw,dict) or not isinstance(raw.get("id"),str):
        raise ClinicalContractError("source","Source id is required")
    if "revision" in raw and "text_revision" in raw and raw["revision"]!=raw["text_revision"]:
        raise ClinicalContractError("source_revision","Conflicting source revision aliases")
    if not isinstance(raw.get("segments"),list) or not isinstance(raw.get("speakers",[]),list):
        raise ClinicalContractError("source","Source segments/speakers must be arrays")
    if any(not isinstance(s,dict) for s in raw["segments"]):
        raise ClinicalContractError("source","Every segment must be an object")
    if any(not isinstance(s,dict) or not isinstance(s.get("id"),str) or not s["id"].strip()
           or type(s.get("role_confirmed",True)) is not bool for s in raw.get("speakers",[])):
        raise ClinicalContractError("source","Invalid speaker registry")
    speaker_map={s["id"]:s for s in raw.get("speakers",[])}
    if len(speaker_map)!=len(raw.get("speakers",[])):
        raise ClinicalContractError("duplicate_speaker","Speaker ids must be unique")
    segments=[]
    for s in raw.get("segments",[]):
        sid=s.get("speaker_id",s.get("role","unknown"))
        if not isinstance(sid,str) or not sid.strip():
            raise ClinicalContractError("source","Invalid speaker id")
        declared=speaker_map.get(sid,{})
        if declared.get("role_confirmed") is False and s.get("role_confirmed") is True:
            raise ClinicalContractError("speaker_mismatch","Unconfirmed registry role cannot be promoted in a segment")
        role=s.get("role",declared.get("role","unknown"))
        if declared and s.get("role",role)!=declared.get("role"):
            raise ClinicalContractError("speaker_mismatch","Segment role differs from speaker registry")
        segments.append(dict(id=s.get("id"),revision=s.get("revision",1),speaker_id=sid,
            role=role,role_confirmed=s.get("role_confirmed",declared.get("role_confirmed",True)),
            kind=s.get("kind","utterance"),text=s.get("text")))
    source=dict(id=raw["id"],revision=raw.get("revision",raw.get("text_revision",1)),
                synthetic=raw.get("synthetic",False),segments=segments)
    require_schema("source",source)
    if len({s["id"] for s in segments})!=len(segments):
        raise ClinicalContractError("duplicate_segment","Segment ids must be unique")
    roles={}
    for s in segments:
        if s["speaker_id"] in roles and roles[s["speaker_id"]]!=s["role"]:
            raise ClinicalContractError("speaker_mismatch","One speaker has different roles in one source revision")
        roles[s["speaker_id"]]=s["role"]
    return source

def source_ref(source):
    return dict(id=source["id"],revision=source["revision"],sha256=digest(source))

def cite(source,segment_id,quote,*,kind="support",start=None):
    segment=next((s for s in source["segments"] if s["id"]==segment_id),None)
    if not segment or not quote:
        raise ClinicalContractError("evidence","Existing segment and nonempty quotation required")
    if start is None:
        if segment["text"].count(quote)!=1:
            raise ClinicalContractError("ambiguous_quote","Specify an offset for repeated quotations")
        start=segment["text"].index(quote)
    if segment["text"][start:start+len(quote)]!=quote:
        raise ClinicalContractError("quote_mismatch","Quotation is not verbatim at this offset")
    return dict(source_id=source["id"],source_revision=source["revision"],
        segment_id=segment_id,segment_revision=segment["revision"],speaker_id=segment["speaker_id"],
        speaker_role=segment["role"],role_confirmed=segment["role_confirmed"],
        start_char=start,end_char=start+len(quote),quote=quote,kind=kind,segment_sha256=digest(segment))

def effective_state(fact):
    return fact["corrected_state"] if fact["state"]=="CORRECTED" else fact["state"]

def make_fact(source,**fields):
    require_schema("source",source)
    return _make_fact_for_source(source,**fields)


def _make_fact_for_source(source,*,concept,domain,text,state,evidence=(),subject="patient",qualifier=None,
              temporal_scope="UNSPECIFIED",temporal_text=None,attributes=None,
              corrected_state=None,supersedes_fact_id=None,assessment_reason=None,reliability=None,
              review_status="PROPOSED",fact_id=None):
    support=[e for e in evidence if e["kind"]=="support"]
    speaker=dict(id=support[0]["speaker_id"],role=support[0]["speaker_role"]) if support else None
    if reliability is None:
        reliability="UNASSESSED" if state=="NOT_ASSESSED" else "THIRD_PARTY" if speaker and speaker["role"]=="relative" else "REPORTED"
    fact=dict(id=fact_id or "fact-"+digest(dict(source=source_ref(source),concept=concept,subject=subject,
          qualifier=qualifier,text=text,state=str(state),evidence=list(evidence)))[:24],
        concept=concept,domain=domain,subject=subject,qualifier=qualifier,state=str(state),
        corrected_state=corrected_state,text=text,temporal=dict(scope=temporal_scope,text=temporal_text),
        attributes=attributes or {},speaker=speaker,source=source_ref(source),evidence=copy.deepcopy(list(evidence)),
        reliability=reliability,review_status=review_status,supersedes_fact_id=supersedes_fact_id,
        assessment_reason=assessment_reason)
    return _validate_fact_for_source(fact,source)

def validate_fact(fact,source):
    require_schema("source",source)
    return _validate_fact_for_source(fact,source)


def _validate_fact_for_source(fact,source):
    """Internal use after validating this source in the same operation."""
    require_schema("fact",fact)
    if fact["source"]!=source_ref(source):
        raise ClinicalContractError("source_mismatch","Fact must reference this exact source revision")
    support=[]
    index={s["id"]:s for s in source["segments"]}
    for e in fact["evidence"]:
        s=index.get(e["segment_id"])
        if not s:
            raise ClinicalContractError("evidence","Unknown source segment")
        expected=cite(source,s["id"],e["quote"],kind=e["kind"],start=e["start_char"])
        if e!=expected:
            raise ClinicalContractError("evidence_mismatch","Role, offsets, version or hash differs from source")
        if e["kind"]=="support":
            if not s["role_confirmed"] or s["role"]=="unknown" or (s["role"]=="doctor" and s["kind"]!="observation"):
                raise ClinicalContractError("speaker_support","A question or unconfirmed role cannot support a clinical assertion")
            support.append(e)
    if fact["state"]=="NOT_ASSESSED":
        if support or fact["speaker"] is not None or not fact["assessment_reason"] or fact["reliability"]!="UNASSESSED":
            raise ClinicalContractError("not_assessed","Coverage is not a fabricated patient assertion")
    elif not support or fact["assessment_reason"] is not None:
        raise ClinicalContractError("support","Clinical assertion needs a verbatim support quotation")
    elif fact["text"]!=support[0]["quote"]:
        raise ClinicalContractError("literal_statement","Clinical text must preserve its primary quotation")
    elif fact["speaker"]!=dict(id=support[0]["speaker_id"],role=support[0]["speaker_role"]):
        raise ClinicalContractError("speaker_mismatch","Fact speaker differs from support")
    if fact["state"]!="NOT_ASSESSED" and fact["reliability"]=="UNASSESSED":
        raise ClinicalContractError("reliability","Clinical assertion cannot claim unassessed reliability")
    if fact["speaker"] and fact["speaker"]["role"]=="relative" and fact["reliability"] not in {"THIRD_PARTY","UNCERTAIN"}:
        raise ClinicalContractError("reliability","Relative report must preserve third-party provenance")
    if (fact["state"]=="CORRECTED")!=(fact["corrected_state"] is not None):
        raise ClinicalContractError("corrected_state","Correction must retain its new clinical value")
    if fact["state"]!="CORRECTED" and fact["supersedes_fact_id"] is not None:
        raise ClinicalContractError("correction_target","Only explicit corrections can supersede")
    if effective_state(fact)=="RESOLVED" and fact["temporal"]["scope"]!="PAST_TO_CURRENT":
        raise ClinicalContractError("resolved_time","Resolved must preserve past existence and current absence")
    quotes=" ".join(e["quote"] for e in support)
    if fact["temporal"]["text"] and fact["temporal"]["text"] not in " ".join(e["quote"] for e in fact["evidence"]):
        raise ClinicalContractError("temporal_source","Temporal wording must be literal")
    for value in fact["attributes"].values():
        if value not in quotes:
            raise ClinicalContractError("attribute_source","Attributes must be literal source fragments")
    if fact["qualifier"] and fact["qualifier"].casefold() not in quotes.casefold():
        raise ClinicalContractError("qualifier_source","Drug, allergen or other object needs source support")
    return fact

def fact_key(fact):
    return fact["subject"],fact["concept"],(fact["qualifier"] or "").casefold()
