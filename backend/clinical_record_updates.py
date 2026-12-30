"""Atomic append-only clinical updates with explicit permissions and no missing-field erasure."""
import copy
import json
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from backend.clinical_semantics import (
    ClinicalContractError,canonical,digest,require_schema,normalize_source,source_ref,
    _validate_fact_for_source,effective_state,fact_key,cite,
)
from backend.clinical_semantic_extraction import semantic_check,ambiguous_question_subject,later_correction_evidence,support_scope_issue,same_reporter

@dataclass(frozen=True)
class UpdateAuthority:
    actor_id: str="automatic-extractor"
    role: str="automatic"
    allow_reviewed_changes: bool=False
    allow_remove: bool=False

def empty_record():
    return dict(version="clinical-record-v1",revision=0,sources=[],facts=[],assessments=[],
                pending_fact_ids=[],removed_fact_ids=[],events=[],clarifications=[],requests={})

def _source(record,reference):
    return next((s for s in record["sources"] if source_ref(s)==reference),None)

def _register(record,source):
    same=[s for s in record["sources"] if s["id"]==source["id"]]
    existing=next((s for s in same if s["revision"]==source["revision"]),None)
    if existing is not None:
        if existing!=source:raise ClinicalContractError("source_collision","Source revision cannot be rewritten")
        return
    if same:
        latest=max(same,key=lambda s:s["revision"])
        if source["revision"]<=latest["revision"]:
            raise ClinicalContractError("source_order","New source revision must increase")
        versions={(s["id"],s["revision"]):s for old in same for s in old["segments"]}
        latest_segment_revisions={}
        for old in same:
            for segment in old["segments"]:
                latest_segment_revisions[segment["id"]]=max(latest_segment_revisions.get(segment["id"],0),segment["revision"])
        for segment in source["segments"]:
            if segment["revision"]<latest_segment_revisions.get(segment["id"],0):
                raise ClinicalContractError("segment_rollback","Segment revision cannot move backwards")
            old=versions.get((segment["id"],segment["revision"]))
            if old is not None and old!=segment:
                raise ClinicalContractError("segment_collision","Changed text or role requires a new segment revision")
    record["sources"].append(copy.deepcopy(source))

def provenance_current(record,fact):
    versions=[s for s in record["sources"] if s["id"]==fact["source"]["id"]]
    if not versions:return False
    latest=max(versions,key=lambda s:s["revision"])
    index={s["id"]:s for s in latest["segments"]}
    return all(e["segment_id"] in index and digest(index[e["segment_id"]])==e["segment_sha256"] for e in fact["evidence"])

def _scope_issue(fact,source):
    if ambiguous_question_subject(fact,source):return "ambiguous_question_subject"
    return support_scope_issue(fact,source)


def active_facts(record,*,include_conflicted=False):
    pending=set(record["pending_fact_ids"])
    superseded={f["supersedes_fact_id"] for f in record["facts"]
                if f["state"]=="CORRECTED" and f["id"] not in pending }
    blocked=set()
    if not include_conflicted:
        for f in record["facts"]:
            versions=[s for s in record["sources"] if s["id"]==f["source"]["id"]]
            latest=max(versions,key=lambda s:s["revision"]) if versions else None
            if _scope_issue(f,latest) or later_correction_evidence(f,latest,record["facts"]):
                blocked.add(f["id"])
        for c in record["clarifications"]:
            if not c.get("resolved",False):blocked.update(c.get("fact_ids",[]))
    excluded=pending|superseded|set(record["removed_fact_ids"])|blocked
    return [copy.deepcopy(f) for f in record["facts"] if f["id"] not in excluded
            and provenance_current(record,f)]

def _same_object(left,right):
    return left["subject"]==right["subject"] and left["concept"]==right["concept"] and (
        (left["qualifier"] or "").casefold()==(right["qualifier"] or "").casefold()
        or not left["qualifier"] or not right["qualifier"])

def _conflict(left,right):
    if not _same_object(left,right):return False
    a,b=effective_state(left),effective_state(right)
    ta,tb=left["temporal"],right["temporal"]
    if ta["scope"]=="LIFETIME" and a=="NEGATED":
        return b in {"PRESENT","RESOLVED"}
    if tb["scope"]=="LIFETIME" and b=="NEGATED":
        return a in {"PRESENT","RESOLVED"}
    if {ta["scope"],tb["scope"]}=={"CURRENT","PAST_TO_CURRENT"}:
        return (a=="PRESENT" and b=="RESOLVED") or (b=="PRESENT" and a=="RESOLVED")
    if ta["scope"]!=tb["scope"]:
        return False
    if ta["scope"]=="PAST" and ta["text"] and tb["text"] and ta["text"]!=tb["text"]:
        return False
    return a!=b or left["attributes"]!=right["attributes"]

def validate_record(record):
    required=set(empty_record())
    if not isinstance(record,dict) or set(record)!=required or record["version"]!="clinical-record-v1":
        raise ClinicalContractError("record","Invalid clinical record envelope")
    if type(record["revision"]) is not int or record["revision"]<0:
        raise ClinicalContractError("record_revision","Revision must be a nonnegative integer")
    for name in ["sources","facts","assessments","events","clarifications","pending_fact_ids","removed_fact_ids"]:
        if not isinstance(record[name],list):
            raise ClinicalContractError("record",name+" must be an array")
    if not isinstance(record["requests"],dict):
        raise ClinicalContractError("record","requests must be an object")
    if len({(s["id"],s["revision"]) for s in record["sources"]})!=len(record["sources"]):
        raise ClinicalContractError("duplicate_source","Source versions must be unique")
    if len({e["id"] for e in record["events"]})!=len(record["events"]):
        raise ClinicalContractError("duplicate_event","Audit event ids must be unique")
    sources=[]
    for source in record["sources"]:
        if normalize_source(source)!=source:raise ClinicalContractError("source","Source is not canonical")
        _register(dict(sources=sources),source)
    ids=set()
    for f in record["facts"]+record["assessments"]:
        if f["id"] in ids:raise ClinicalContractError("duplicate_fact","Fact ids must be unique")
        ids.add(f["id"])
        source=_source(record,f["source"])
        if source is None:raise ClinicalContractError("source","Unknown fact source")
        _validate_fact_for_source(f,source)
        # Stored coverage records what was established by the earlier pass.
        # Its source/schema stay verifiable; today's grammar must not rewrite
        # that audit observation. New coverage is checked in apply_updates.
        semantic="recognized" if f["state"]=="NOT_ASSESSED" and f in record["assessments"] else semantic_check(f,source)
        authorized_correction=(f["state"]=="CORRECTED" and semantic=="correction_mismatch" and any(
            e["operation"]=="CORRECT" and e["actor_role"]=="clinician" and
            e.get("permissions",{}).get("allow_reviewed_changes") and
            e["request"].get("fact",{}).get("id")==f["id"] for e in record["events"]))
        if semantic.endswith("_mismatch") and not authorized_correction:
            raise ClinicalContractError(semantic,"Stored clinical value differs from its source")
    fact_ids={f["id"] for f in record["facts"]}
    if not set(record["pending_fact_ids"])<=fact_ids or not set(record["removed_fact_ids"])<=fact_ids:
        raise ClinicalContractError("record_reference","Pending/removed ids must exist")
    for f in record["facts"]:
        target=f["supersedes_fact_id"]
        if f["state"]=="CORRECTED" and not target:
            raise ClinicalContractError("correction_target","Stored correction needs a predecessor")
        if target and target not in fact_ids:raise ClinicalContractError("correction_target","Unknown predecessor")
        if target:
            predecessor=next(x for x in record["facts"] if x["id"]==target)
            if (f["subject"],f["concept"],f["domain"])!=(predecessor["subject"],predecessor["concept"],predecessor["domain"]):
                raise ClinicalContractError("correction_scope","Stored correction crosses subject or concept")
            if fact_key(f)!=fact_key(predecessor) and not any(
                e["operation"]=="CORRECT" and e["actor_role"]=="clinician" and
                e.get("permissions",{}).get("allow_reviewed_changes") and
                e["request"].get("fact",{}).get("id")==f["id"] for e in record["events"]):
                raise ClinicalContractError("correction_object","Changed drug/object needs explicit clinician authorization")
    for f in record["facts"]:
        seen={f["id"]};target=f["supersedes_fact_id"]
        while target:
            if target in seen:raise ClinicalContractError("correction_cycle","Correction graph must be acyclic")
            seen.add(target);target=next(x["supersedes_fact_id"] for x in record["facts"] if x["id"]==target)
    return record

def apply_updates(record,request,*,source=None,authority=None):
    """Return a new record, or raise without changing the caller's record."""
    validate_record(record);require_schema("request",request)
    authority=authority or UpdateAuthority()
    if authority.role not in {"automatic","clinician"} or not authority.actor_id.strip():
        raise ClinicalContractError("authority","Trusted caller must provide a valid actor")
    operations=request.get("operations",[])
    if not operations:
        return copy.deepcopy(record)
    if not request.get("request_id") or "expected_revision" not in request:
        raise ClinicalContractError("concurrency","Mutations require request_id and expected_revision")
    canonical_source=normalize_source(source) if source is not None else None
    fingerprint=digest(dict(request=request,source=canonical_source,actor=authority.actor_id,role=authority.role))
    prior=record["requests"].get(request["request_id"])
    if prior:
        if prior["digest"]!=fingerprint:raise ClinicalContractError("request_collision","Request id reused with different content")
        return copy.deepcopy(record)
    if request["expected_revision"]!=record["revision"]:
        raise ClinicalContractError("stale_revision","Record changed; reload before applying updates")
    result=copy.deepcopy(record)
    if canonical_source is not None:_register(result,canonical_source)
    def clarify(code,fact_ids,message,proposal=None,evidence=None):
        value=dict(id=request["request_id"]+":clarification:"+str(len(result["clarifications"])),
                   code=code,fact_ids=fact_ids,message=message,resolved=False)
        if proposal is not None:value["proposal"]=copy.deepcopy(proposal)
        if evidence is not None:value["evidence"]=copy.deepcopy(evidence)
        result["clarifications"].append(value)
    for i,op in enumerate(operations):
        kind=op["operation"];target=next((f for f in result["facts"] if f["id"]==op.get("target_id")),None)
        if kind in {"SET","APPEND_EVENT"} and "target_id" in op:
            raise ClinicalContractError("operation_target","Use CORRECT to change a specific existing fact")
        if kind=="REQUEST_CLARIFICATION" and "target_id" in op and target is None:
            raise ClinicalContractError("target","Unknown clarification target")
        if op.get("fact",{}).get("review_status")=="CONFIRMED" and authority.role!="clinician":
            raise ClinicalContractError("review_authority","Automatic proposals cannot claim clinician confirmation")
        outcome="APPLIED"
        if kind=="KEEP":
            if set(op)-{"operation","target_id","reason"}:raise ClinicalContractError("keep","KEEP cannot carry replacement values")
            if op.get("target_id") and target is None:raise ClinicalContractError("target","Unknown KEEP target")
            outcome="KEPT"
        elif kind=="REQUEST_CLARIFICATION":
            if not op.get("reason","").strip():raise ClinicalContractError("reason","Clarification needs a reason")
            if op.get("fact"):
                supporting=_source(result,op["fact"]["source"])
                if supporting is None:raise ClinicalContractError("source","Unknown proposal source")
                _validate_fact_for_source(op["fact"],supporting)
            for e in op.get("evidence",[]):
                sources=[s for s in result["sources"] if s["id"]==e["source_id"] and s["revision"]==e["source_revision"]]
                if not sources or cite(sources[0],e["segment_id"],e["quote"],kind=e["kind"],start=e["start_char"])!=e:
                    raise ClinicalContractError("evidence","Invalid clarification evidence")
            clarify("requested",[target["id"]] if target else [],op["reason"],op.get("fact"),op.get("evidence"))
            outcome="CLARIFICATION"
        elif kind=="REMOVE":
            if set(op)-{"operation","target_id","reason"}:raise ClinicalContractError("remove","REMOVE cannot carry a clinical replacement")
            if target is None:raise ClinicalContractError("target","Unknown REMOVE target")
            if authority.role!="clinician" or not authority.allow_remove or not op.get("reason","").strip():
                raise ClinicalContractError("remove_authorization","Removal requires trusted clinician approval and reason")
            if target["review_status"]=="CONFIRMED" and not authority.allow_reviewed_changes:
                raise ClinicalContractError("protected_review","Confirmed fact requires explicit reviewed-change approval")
            if target["id"] in result["removed_fact_ids"]:raise ClinicalContractError("removed_target","Fact already removed")
            result["removed_fact_ids"].append(target["id"]);outcome="REMOVED"
        else:
            if set(op)-{"operation","fact","target_id","reason"}:raise ClinicalContractError("operation","Unexpected operation field")
            if "fact" not in op:raise ClinicalContractError("fact","Explicit clinical fact required")
            fact=copy.deepcopy(op["fact"])
            supporting=_source(result,fact["source"])
            if supporting is None:raise ClinicalContractError("source","Register the supplied fact source")
            _validate_fact_for_source(fact,supporting)
            if fact["state"]!="NOT_ASSESSED" and not provenance_current(result,fact):
                raise ClinicalContractError("stale_source","Cannot apply a new fact from changed evidence")
            if fact["review_status"]=="CONFIRMED" and authority.role!="clinician":
                raise ClinicalContractError("review_authority","Automatic input cannot confirm a fact")
            check=semantic_check(fact,supporting)
            authorized_correction=(kind=="CORRECT" and fact["state"]=="CORRECTED" and
                check=="correction_mismatch" and authority.role=="clinician" and authority.allow_reviewed_changes)
            if check.endswith("_mismatch") and not authorized_correction:
                raise ClinicalContractError(check,"Clinical meaning differs from literal evidence")
            if authorized_correction:check="recognized"
            if fact["state"]=="NOT_ASSESSED":
                if kind!="SET":raise ClinicalContractError("assessment_operation","Coverage can only be recorded with SET")
                if not any(a["id"]==fact["id"] for a in result["assessments"]):result["assessments"].append(fact)
                outcome="COVERAGE_ONLY"
            else:
                existing=next((f for f in result["facts"] if f["id"]==fact["id"]),None)
                if existing and existing!=fact:raise ClinicalContractError("fact_collision","Immutable fact id reused")
                if kind=="CORRECT":
                    if target is None or fact["state"]!="CORRECTED" or fact["supersedes_fact_id"]!=target["id"]:
                        raise ClinicalContractError("correction_target","CORRECT requires its explicit existing predecessor")
                    if (fact["subject"],fact["concept"],fact["domain"])!=(target["subject"],target["concept"],target["domain"]):
                        raise ClinicalContractError("correction_scope","Cannot correct another subject or concept")
                    if not same_reporter(target,fact["source"]["id"],fact["speaker"]) and not (
                            authority.role=="clinician" and authority.allow_reviewed_changes):
                        raise ClinicalContractError("correction_source","Unverified reporter identity needs clinician approval")
                    if fact_key(fact)!=fact_key(target) and not (authority.role=="clinician" and authority.allow_reviewed_changes):
                        raise ClinicalContractError("correction_object","Changing a drug/object needs explicit clinician approval")
                    if target["id"] not in {f["id"] for f in active_facts(result,include_conflicted=True)}:
                        raise ClinicalContractError("stale_target","Correct the active successor, not an archived fact")
                    if not op.get("reason","").strip():raise ClinicalContractError("reason","Correction needs a reason")
                    if target["review_status"]=="CONFIRMED" and not (authority.role=="clinician" and authority.allow_reviewed_changes):
                        clarify("protected_review",[target["id"]],"Clinician-confirmed fact preserved",fact)
                        outcome="CLARIFICATION"
                    elif check!="recognized" and authority.role!="clinician":
                        clarify("unrecognized_semantics",[target["id"]],"Correction needs semantic review",fact);outcome="CLARIFICATION"
                    else:
                        if not existing:result["facts"].append(fact)
                        if fact["id"] in result["pending_fact_ids"]:result["pending_fact_ids"].remove(fact["id"])
                        for c in result["clarifications"]:
                            if target["id"] in c["fact_ids"]:
                                if authority.role=="clinician" and authority.allow_reviewed_changes:
                                    c["resolved"]=True
                                    c["resolved_by_request"]=request["request_id"]
                                elif fact["id"] not in c["fact_ids"]:
                                    c["fact_ids"].append(fact["id"])
                else:
                    if fact["state"]=="CORRECTED" or fact["supersedes_fact_id"]:
                        raise ClinicalContractError("correction_operation","Correction requires CORRECT")
                    if kind=="APPEND_EVENT" and fact["temporal"]["scope"] not in {"PAST","PAST_TO_CURRENT","LIFETIME"}:
                        raise ClinicalContractError("event_time","Chronology event needs explicit historical scope")
                    if existing:outcome="KEPT"
                    else:
                        conflicts=[f for f in active_facts(result,include_conflicted=True) if _conflict(f,fact)]
                        result["facts"].append(fact)
                        if (check!="recognized" and authority.role!="clinician") or fact["reliability"]=="UNCERTAIN" or conflicts:
                            result["pending_fact_ids"].append(fact["id"])
                            clarify("contradiction" if conflicts else "unrecognized_semantics",
                                    [f["id"] for f in conflicts]+[fact["id"]],"Preserve both statements; request clarification")
                            outcome="CLARIFICATION"
        result["events"].append(dict(id=request["request_id"]+":"+str(i),operation=kind,
            actor_id=authority.actor_id,actor_role=authority.role,record_revision=record["revision"]+1,
            outcome=outcome,permissions=dict(allow_reviewed_changes=authority.allow_reviewed_changes,
                allow_remove=authority.allow_remove),request=copy.deepcopy(op)))
    result["revision"]+=1
    result["requests"][request["request_id"]]=dict(digest=fingerprint,revision=result["revision"],
        source=source_ref(canonical_source) if canonical_source else None)
    validate_record(result)
    return result

def register_source(record,source,*,expected_revision):
    validate_record(record)
    if expected_revision!=record["revision"]:raise ClinicalContractError("stale_revision","Record changed")
    result=copy.deepcopy(record);_register(result,normalize_source(source))
    if result!=record:result["revision"]+=1
    return validate_record(result)

def proposals(batch,record,request_id):
    operations=[]
    for fact in batch["facts"]:
        if fact["state"]=="CORRECTED":
            if fact["supersedes_fact_id"]:
                operations.append(dict(operation="CORRECT",target_id=fact["supersedes_fact_id"],fact=fact,reason="Explicit source correction"))
            else:operations.append(dict(operation="REQUEST_CLARIFICATION",fact=fact,reason="Correction target is not unique"))
        else:operations.append(dict(operation="APPEND_EVENT" if fact["temporal"]["scope"] in {"PAST","PAST_TO_CURRENT","LIFETIME"} else "SET",fact=fact))
    operations.extend(dict(operation="SET",fact=f) for f in batch["assessments"])
    for c in batch["clarifications"]:
        for target in c.get("fact_ids") or [None]:
            op=dict(operation="REQUEST_CLARIFICATION",reason=c["code"],evidence=c["evidence"])
            if target:op["target_id"]=target
            operations.append(op)
    return dict(request_id=request_id,expected_revision=record["revision"],operations=operations)

def project_three_sections(record):
    """New explicit projection; never turns negatives or gaps into complaints."""
    validate_record(record)
    return _project_active(active_facts(record))


def _project_active(active):
    sections={name:[] for name in ("complaints","illness_history","life_history")}
    for fact in active:
        state=effective_state(fact)
        targets=["life_history"] if fact["subject"]!="patient" or fact["domain"]=="allergy" else ["illness_history"]
        if fact["subject"]=="patient" and state=="PRESENT" and fact["temporal"]["scope"]=="CURRENT" and fact["domain"] not in {"medication","allergy"}:
            targets.insert(0,"complaints")
        row=dict(text=fact["text"],evidence=[dict(segment_id=e["segment_id"],quote=e["quote"]) for e in fact["evidence"]])
        for section in targets:
            if row not in sections[section]:sections[section].append(copy.deepcopy(row))
    gaps=[]
    for f in active:
        if effective_state(f)=="UNKNOWN":
            gaps.append(dict(topic=f["concept"],status="patient_does_not_know",
                             evidence=[dict(segment_id=e["segment_id"],quote=e["quote"]) for e in f["evidence"]]))
    return dict(sections=sections,gaps=gaps)

def record_view(record, *, distinguish_sleep_duration=False):
    from backend.clinical_clarification_view import _cards_for_validated_record
    from backend.clinical_unresolved import unresolved_information
    from backend.clinical_recall_view import superseded_recall_items
    validate_record(record)
    active=active_facts(record)
    active_ids={f["id"] for f in active}
    ambiguous=[]
    latest={}
    for source in record["sources"]:
        if source["revision"]>latest.get(source["id"],{}).get("revision",0):latest[source["id"]]=source
    held_corrections=[]
    targeted={fid for c in record["clarifications"] if not c.get("resolved",False) for fid in c.get("fact_ids",[])}
    for f in active_facts(record,include_conflicted=True):
        current=latest.get(f["source"]["id"])
        issue=_scope_issue(f,current)
        if issue:
            ambiguous.append(dict(code=issue,fact_ids=[f["id"]],evidence=copy.deepcopy(f["evidence"]),
                message="Statement or question scope needs clinician review"))
        evidence=later_correction_evidence(f,current,record["facts"])
        if evidence and f["id"] not in targeted:held_corrections.append(dict(code="source_correction_requires_review",fact_ids=[f["id"]],message="Later source correction disputes the historical value",evidence=evidence))
    hidden, covered = superseded_recall_items(record, latest.values(), active)
    known={(f["subject"],f["concept"]) for f in active}
    assessments=[copy.deepcopy(f) for f in record["assessments"]
        if f["id"] not in covered and f["source"]==source_ref(latest[f["source"]["id"]]) and (f["subject"],f["concept"]) not in known]
    stale_assessments=[f for f in assessments if semantic_check(f,_source(record,f["source"]))=="assessment_mismatch"]
    assessments=[f for f in assessments if f not in stale_assessments]
    return dict(revision=record["revision"],active=active,history=copy.deepcopy(record["facts"]),
        assessments=assessments,assessment_history=copy.deepcopy(record["assessments"]),
        audit=copy.deepcopy(record["events"]),clarification_cards=_cards_for_validated_record(record, hidden),
        removed_fact_ids=list(record["removed_fact_ids"]),
        clarifications=copy.deepcopy([c for c in record["clarifications"] if c["id"] not in hidden and not c.get("resolved",False)])+held_corrections+
            ambiguous+
            [dict(code="outdated_coverage",fact_ids=[],assessment_ids=[f["id"]],
                  message="Earlier coverage needs re-evaluation; its audit history is preserved")
             for f in stale_assessments]+
            [dict(code="stale_source",fact_ids=[f["id"]],message="Source text or speaker changed; historical assertion preserved")
             for f in record["facts"] if f["id"] not in active_ids and not provenance_current(record,f)],
        unresolved_information=unresolved_information(latest.values(),record,active_ids,
            distinguish_sleep_duration=distinguish_sleep_duration and not (held_corrections or ambiguous
                or stale_assessments or record["removed_fact_ids"] or record["clarifications"])
                and all(f["review_status"] == "PROPOSED" and f["id"] in active_ids for f in record["facts"])),
        three_sections=_project_active(active))

class SQLiteClinicalRecord:
    """Durable local transaction boundary. Authority comes from the authenticated caller."""
    def __init__(self,path):
        self.path=str(Path(path))
        with closing(sqlite3.connect(self.path)) as db:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS clinical_record (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, payload TEXT NOT NULL)")
                db.execute("INSERT OR IGNORE INTO clinical_record VALUES(1,0,?)",(canonical(empty_record()),))
    def read(self):
        with closing(sqlite3.connect(self.path)) as db:
            record=json.loads(db.execute("SELECT payload FROM clinical_record WHERE id=1").fetchone()[0])
        return validate_record(record)
    def apply(self,request,*,source=None,authority=None):
        db=sqlite3.connect(self.path,isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            before=json.loads(db.execute("SELECT payload FROM clinical_record WHERE id=1").fetchone()[0])
            after=apply_updates(before,request,source=source,authority=authority)
            db.execute("UPDATE clinical_record SET revision=?,payload=? WHERE id=1",(after["revision"],canonical(after)))
            db.execute("COMMIT");return after
        except Exception:
            if db.in_transaction:db.execute("ROLLBACK")
            raise
        finally:db.close()
