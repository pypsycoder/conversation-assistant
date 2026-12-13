"""Bounded review warnings for unknown gaps; never rewrite model output."""
import copy
from backend.clinical_semantics import source_ref,effective_state
from backend.clinical_semantic_extraction import semantic_check

# Exact topic labels only. Modifiers can change person, object or time scope.
TOPICS={
    "голоса":"voices","слуховые галлюцинации":"voices",
    "мысли о самоубийстве":"suicidal_thoughts","суицидальные мысли":"suicidal_thoughts",
    "план самоубийства":"suicidal_plan","попытки самоубийства":"suicide_attempts",
    "панические атаки":"panic_attacks","приступы паники":"panic_attacks",
    "сниженное настроение":"low_mood","подавленное настроение":"low_mood",
    "повышенное настроение":"elevated_mood",
}

def gap_state_warnings(gaps,source,active_facts):
    """Flag one complete, confirmed patient utterance with a known cited state.

    This is evidence inconsistency review, not a global clinical assertion.
    Unknown topic labels, partial quotes, other subjects/roles and historical
    record versions deliberately abstain. Clinical state/history are untouched.
    """
    warnings=[]
    segments={s["id"]:s for s in source["segments"]}
    ref=source_ref(source)
    for index,gap in enumerate(gaps):
        concept=TOPICS.get(gap["topic"].strip().casefold())
        if gap["status"]!="patient_does_not_know" or concept is None:continue
        patient=[];eligible=True
        for evidence in gap["evidence"]:
            segment=segments.get(evidence["segment_id"])
            if not segment or not segment["role_confirmed"]:
                eligible=False;break
            if segment["role"]=="doctor":continue
            if segment["role"]!="patient" or evidence["quote"]!=segment["text"]:
                eligible=False;break
            patient.append(evidence)
        if not eligible or len({e["segment_id"] for e in patient})!=1:continue
        facts=[]
        for evidence in patient:
            matched=[f for f in active_facts if f["source"]==ref and
                f["concept"]==concept and f["subject"]=="patient" and
                f["speaker"]==dict(id=segments[evidence["segment_id"]]["speaker_id"],role="patient") and
                effective_state(f) in {"NEGATED","RESOLVED"} and semantic_check(f,source)=="recognized" and
                any(e["kind"]=="support" and e["role_confirmed"] and
                    e["segment_id"]==evidence["segment_id"] and e["quote"]==evidence["quote"]
                    for e in f["evidence"])]
            if not matched:
                eligible=False;break
            facts.extend(matched)
        if not eligible:continue
        facts=list({f["id"]:f for f in facts}.values())
        warnings.append(dict(code="gap_unknown_contradicts_cited_state",row_id="gaps:"+str(index),
            concept=concept,fact_ids=[f["id"] for f in facts],
            cited_states=[dict(fact_id=f["id"],state=effective_state(f),temporal=copy.deepcopy(f["temporal"])) for f in facts],
            evidence=copy.deepcopy([e for f in facts for e in f["evidence"]])))
    return warnings
