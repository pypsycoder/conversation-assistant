"""Audited source-grounded clinical draft preparation; original model output is immutable."""
import copy
import re
from jsonschema import Draft202012Validator
from backend.three_sections import SCHEMA,provenance_errors
from backend.clinical_semantic_pipeline import process_dialogue,semantic_warnings
from backend.clinical_semantic_extraction import (
    CATALOG, UNPARSED_CORRECTION, _sentences, _subject, ambiguous_family_question,
    mentions, reported_frame, semantic_check, uncertain_allergy_clause,
)
from backend.clinical_semantics import normalize_source,effective_state,digest
from backend.gap_answer_scope import answered_scope_review
from backend.medication_recall import active_recall, linked_rows

SECTIONS=("complaints","illness_history","life_history")

def norm(text):return re.sub(r"\s+"," ",text).strip().rstrip(".!").casefold()

def metadata(row,source):
    text=row["text"].strip()
    if any(s["role"]=="patient" and text in s["text"] for s in source["segments"]):return False
    absence=re.fullmatch(r"(?:текущие |активные )?жалобы не сообщены[.!]?",text,re.I)
    listed=re.fullmatch(r"(?:сведения о .+|возраст.+|анамнез жизни.+) не обсуждал[аи]сь[.!]?",text,re.I)
    # Pure interview metadata only: do not discard a medical assertion carrying
    # an additional predicate, numerical value, or explicit clinical denial.
    return bool(absence or (listed and not re.search(r"\d|\b(?:есть|были|было|был|нет|принимает|отрицает)\b",text,re.I)))

def targets(f):
    if f["subject"]!="patient" or f["domain"]=="allergy":return ["life_history"]
    result=["illness_history"]
    if effective_state(f)=="PRESENT" and f["temporal"]["scope"]=="CURRENT" and f["domain"] not in {"medication","allergy"}:result.insert(0,"complaints")
    return result

def prepare_clinical_draft(result,source,*,record=None,concepts=None,authority=None,sleep_course=False,
                           skip_covered_sleep=False, route_sleep_duplicates=False,
                           match_sleep_paraphrases=False, allow_partial_sleep_complaint=False,
                           review_sleep_time=False, route_sleep_improvement=False,
                           match_sleep_past_label=False, review_answered_turns=False,
                           distinguish_sleep_duration=False, review_patient_requests=False,
                           restore_allergy_unknown=False, neutral_allergy_clarification=False):
    """Prepare a reviewable note, never a silently approved/exported record.

    Facts/state/history and narrative edits are separate. Only bounded source
    facts replace model paraphrases. Unrecognized medical rows keep provenance
    requirements; unknown facts are never manufactured from missing fields.
    sleep_course enables only the synthetic nightly-frequency experiment.
    skip_covered_sleep opts into the nested complete-history check.
    route_sleep_duplicates tests redundant historical or denied sleep rows on synthetic text.
    match_sleep_paraphrases additionally compares period, symptom and frequency in that experiment.
    allow_partial_sleep_complaint permits only the complaint to omit the frequency.
    match_sleep_past_label permits a redundant past label only on a complete complaint.
    distinguish_sleep_duration tests the separate source-only duration check.
    review_answered_turns moves supported synthetic question/answer pairs to review.
    neutral_allergy_clarification tests neutral language after explicit synthetic uncertainty.
    restore_allergy_unknown adds a missing synthetic B label for a verified final reply.
    review_patient_requests isolates patient-only requests from unanswered doctor questions.
    review_sleep_time explains past-only support in existing synthetic draft warnings.
    route_sleep_improvement extends duplicate routing to fully covered ease of sleep onset.
    """
    if list(Draft202012Validator(SCHEMA).iter_errors(result)):raise ValueError("Invalid narrative schema")
    original=copy.deepcopy(result);src=normalize_source(source);index={s["id"]:s for s in src["segments"]}
    order={s["id"]:i for i,s in enumerate(src["segments"])}
    analysis=process_dialogue(source,record=record,concepts=concepts,authority=authority,
                              distinguish_sleep_duration=distinguish_sleep_duration)
    facts=analysis["record"]["facts"];by_id={f["id"]:f for f in facts}
    def available(e):
        s=index.get(e["segment_id"])
        return s and e["source_id"]==src["id"] and digest(s)==e["segment_sha256"] and e["quote"] in s["text"]
    active=[f for f in analysis["view"]["active"] if f["source"]["id"]==src["id"] and
            all(available(e) for e in f["evidence"]) and semantic_check(f,src)=="recognized"]
    active_ids={f["id"] for f in active};replacement={}
    for f in active:
        previous=f.get("supersedes_fact_id")
        while previous and previous in by_id:
            replacement[previous]=f;previous=by_id[previous].get("supersedes_fact_id")
    def references(e,include_context=False):
        result=[]
        for f in facts:
            if f["id"] not in active_ids and f["id"] not in replacement:continue
            for support in f["evidence"]:
                if (include_context or support["kind"]=="support") and available(support) and support["segment_id"]==e["segment_id"] and (e["quote"] in support["quote"] or support["quote"] in e["quote"]):
                    result.append(replacement.get(f["id"],f));break
        return list({f["id"]:f for f in result}.values())
    # The model's original row is never a fallback for an assertion that
    # the record has explicitly held, removed or superseded without a successor.
    held={}
    for f in facts:
        if f["id"] in active_ids or f["id"] in replacement:continue
        for e in f["evidence"]:
            if e["kind"]=="support" and available(e):
                held.setdefault(e["segment_id"],[]).append((e["quote"],f["id"]))
    for c in analysis["view"]["clarifications"]:
        if c.get("message")==UNPARSED_CORRECTION or c["code"]=="source_correction_requires_review":
            for e in c.get("evidence",[]):
                if available(e):
                    held.setdefault(e["segment_id"],[]).extend((e["quote"],fid) for fid in c["fact_ids"])
        proposal=c.get("proposal",{})
        for e in proposal.get("evidence",[]):
            if e["kind"]=="support" and available(e):
                held.setdefault(e["segment_id"],[]).append((e["quote"],proposal["id"]))

    def held_ids(evidence):
        return sorted({fid for e in evidence for quote,fid in held.get(e["segment_id"],[])
                       if e["quote"] in quote or quote in e["quote"]})

    def unsupported(e,section,row):
        pos=order[e["segment_id"]]
        segment=src["segments"][pos]
        if not segment["role_confirmed"]:return True
        if reported_frame(segment["text"]):
            return not (section!="complaints" and e["quote"]==segment["text"]
                        and re.match(r"^(?:в выписке|в записи|согласно выписке)\b",row["text"],re.I))
        if uncertain_allergy_clause(segment["text"]):return True
        if norm(e["quote"]) not in {"да","нет"} or references(e):return False
        previous=src["segments"][pos-1] if pos else None
        if not previous or previous["role"]!="doctor" or not previous["role_confirmed"]:return True
        # Preserve explicitly attributed family histories for manual review.
        return not (section=="life_history" and ambiguous_family_question(previous["text"])
                    and previous["text"].count("?")==1)

    changes=[];gap_reviews=[];row_reviews=[];draft=dict(sections={s:[] for s in SECTIONS},gaps=[]);covered=set()
    def change(code,row_id,before,after=None,**extra):changes.append(dict(code=code,row_id=row_id,before=copy.deepcopy(before),after=copy.deepcopy(after),**extra))
    def evidence_for(f):
        return [dict(segment_id=e["segment_id"],quote=e["quote"]) for e in f["evidence"] if available(e)]
    def contextual_text(quote,evidence):
        if norm(quote) in {"да","нет","не знаю","не помню"}:
            questions=[e["quote"] for e in evidence if index[e["segment_id"]]["role"]=="doctor"]
            if len(questions)==1:return "На вопрос «"+questions[0]+"» пациент ответил: «"+quote.rstrip(".!")+"»."
        return quote
    def contextual_evidence(evidence):
        result=copy.deepcopy(evidence)
        for e in evidence:
            pos=order.get(e["segment_id"],0)
            if norm(e["quote"]) in {"да","нет","не знаю","не помню"} and pos:
                q=src["segments"][pos-1]
                if q["role"]=="doctor" and q["role_confirmed"] and q["text"].count("?")==1:
                    context=dict(segment_id=q["id"],quote=q["text"])
                    if context not in result:result.append(context)
        return result
    def unknown_statement(quote):return bool(re.search(r"\b(?:не знаю|не помню|неизвестно|неизвестен|неизвестна)\b",quote,re.I))
    def unknown_destination(evidence):
        text=" ".join(e["quote"] for e in contextual_evidence(evidence))
        family=re.search(r"\b(?:мать|матери|матерью|мама|мамы|маме|маму|мамой|отец|отца|отцу|отцом|отце|брат|брата|брату|братом|брате|сестра|сестры|сестре|сестру|сестрой|сестёр)\b",text,re.I)
        return "life_history" if family or re.search(r"аллерги|возраст|сколько вам лет|образован|семейн",text,re.I) else "illness_history"
    def canonical(f):
        evidence=evidence_for(f);text=contextual_text(f["text"],evidence)
        if f["state"]=="CORRECTED" and f.get("supersedes_fact_id") in by_id:
            previous=by_id[f["supersedes_fact_id"]]
            prior=evidence_for(previous)
            if prior:
                if (neutral_allergy_clarification and source.get("synthetic") is True
                        and previous["state"] == "UNKNOWN" and f["corrected_state"] in {"PRESENT", "NEGATED"}
                        and previous["concept"] == f["concept"] == "drug_allergy"
                        and previous["qualifier"] == f["qualifier"] and f["qualifier"]
                        and previous["subject"] == f["subject"] == "patient"
                        and previous["source"] == f["source"] and previous["speaker"] == f["speaker"]
                        and previous["review_status"] == f["review_status"] == "PROPOSED"
                        and f["text"].casefold().startswith("уточню, ")):
                    first, last = previous["text"].rstrip(".!"), f["text"].rstrip(".!")
                    text = f"Первоначальный ответ «{first}». Уточнение «{last}»."
                else:
                    text="Ранее ошибочно сообщено: «"+previous["text"].rstrip(".!")+"». Исправлено: «"+f["text"].rstrip(".!")+"»."
                evidence=prior+evidence
            else:text="Исправление ранее сообщённых сведений: «"+f["text"]+"»."
        return dict(text=text,evidence=[dict(x) for x in { (e["segment_id"],e["quote"]):e for e in evidence}.values()])
    def emit(section,row,row_id):
        signature=(norm(row["text"]),tuple(sorted((e["segment_id"],e["quote"]) for e in row["evidence"])))
        if any((norm(old["text"]),tuple(sorted((e["segment_id"],e["quote"]) for e in old["evidence"])))==signature for old in draft["sections"][section]):
            change("deduplicate",row_id,row,destination=section);return
        draft["sections"][section].append(copy.deepcopy(row))
    plan=None
    if sleep_course and not provenance_errors(original,source):
        from backend.sleep_course import mentions_sleep, plan_sleep_course
        plan,reviews=plan_sleep_course(original,src,active,analysis["record"],held,
                                       skip_covered=skip_covered_sleep)
        row_reviews.extend(copy.deepcopy(reviews))
    for section in SECTIONS:
        for i,row in enumerate(original["sections"][section]):
            rid=section+":"+str(i)
            if metadata(row,src):change("omit_interview_metadata",rid,row);continue
            if any(e["segment_id"] not in index or not e["quote"].strip()
                   or e["quote"] not in index[e["segment_id"]]["text"] for e in row["evidence"]):
                raise ValueError("Invalid clinical citation")
            patient=[e for e in row["evidence"] if index[e["segment_id"]]["role"]=="patient"]
            if plan and rid==plan.row_id and plan.denial_id:
                # The normal uncovered-fact pass below renders an active denial
                # in history exactly once. Removed facts are never reintroduced.
                emit("complaints",plan.sleep,rid)
                change("split_sleep_complaint",rid,row,plan.sleep,
                       destination="complaints",fact_ids=[plan.denial_id])
                continue
            blocked=held_ids(patient)
            if blocked or any(unsupported(e,section,row) for e in patient):
                row_reviews.append(dict(code="hold_unsupported_row",row_id=rid,
                    evidence=copy.deepcopy(row["evidence"]),fact_ids=blocked))
                change("hold_unsupported_row",rid,row,fact_ids=blocked)
                continue
            matched=[references(e) for e in patient];refs=list({f["id"]:f for fs in matched for f in fs}.values())
            covered.update(f["id"] for f in refs)
            if patient and all(matched):
                rendered=[]
                for f in refs:
                    value=canonical(f)
                    for target in targets(f):emit(target,value,rid);rendered.append(dict(section=target,row=value))
                change("render_verified_source_facts",rid,row,rendered,fact_ids=[f["id"] for f in refs])
                # A single broad citation can cover both a known assertion
                # and a second sentence outside the concept dictionary.
                for e in patient:
                    segment=index[e["segment_id"]]
                    if e["quote"]!=segment["text"]:continue
                    for sentence,_ in _sentences(e["quote"]):
                        part=dict(segment_id=segment["id"],quote=sentence)
                        if references(part):continue
                        if (section=="illness_history" and sentence in row["text"]
                                and _subject(segment,sentence)[0]=="patient"
                                and not mentions(sentence) and not reported_frame(sentence)
                                and not sentence.endswith("?") and not unknown_statement(sentence)):
                            extra=dict(text=sentence,evidence=[part])
                            emit(section,extra,rid)
                            change("preserve_unparsed_sentence",rid,row,extra,destination=section)
                        else:
                            row_reviews.append(dict(code="unparsed_sentence",row_id=rid,evidence=[part]))
                continue
            value=copy.deepcopy(row);destination=section
            if patient and all(unknown_statement(e["quote"]) and index[e["segment_id"]]["role_confirmed"] and not reported_frame(index[e["segment_id"]]["text"]) for e in patient):
                value=dict(text=" ".join(contextual_text(e["quote"],contextual_evidence([e])) for e in patient),evidence=contextual_evidence(patient))
                destination=unknown_destination(patient);change("restate_explicit_unknown",rid,row,value,destination=destination)
            if refs and all(f["domain"]=="medication" and f["subject"]=="patient" for f in refs):destination="illness_history"
            # Preserve free-text temporal/function detail by literal restatement,
            # only for a bounded first-person course phrase or a known currently
            # negated concept with explicit historical/recurrent source framing.
            quotes=[e["quote"] for e in patient]
            functional=quotes and all(re.match(r"^В эти периоды (?:сокращаю|читаю|работаю|пропускаю|занимаюсь|не могу)\b",q,re.I) for q in quotes)
            own=all(index[e["segment_id"]]["role_confirmed"] and not reported_frame(index[e["segment_id"]]["text"]) and _subject(index[e["segment_id"]],e["quote"])[0]=="patient" and not (order[e["segment_id"]]>0 and ambiguous_family_question(src["segments"][order[e["segment_id"]]-1]["text"])) for e in patient)
            concepts_in_row=mentions(row["text"]+" "+" ".join(quotes))
            speakers={index[e["segment_id"]]["speaker_id"] for e in patient}
            current_negative={f["concept"] for f in active if f["subject"]=="patient" and f["speaker"]["id"] in speakers and f["temporal"]["scope"]=="CURRENT" and effective_state(f)=="NEGATED"}
            historical=own and bool(concepts_in_row&current_negative) and any(re.search(r"\b(?:раньше|в прошлом|с \d{4} года|каждую (?:осень|весну|зиму))\b",q,re.I) for q in quotes)
            duration=(len(patient)==1 and own and quotes[0]==index[patient[0]["segment_id"]]["text"]
                and re.match(r"^(?:В\s+)?последн(?:ие|ий|юю)\b",quotes[0],re.I)
                and not re.search(r"[.!?]\s+\S",quotes[0]))
            if duration and norm(value["text"])!=norm(quotes[0]):
                value["text"]=quotes[0]
                change("preserve_explicit_duration_quote",rid,row,value,destination=destination)
            if functional or historical:
                destination="illness_history";value["text"]=" ".join(dict.fromkeys(quotes));change("restate_source_course",rid,row,value,destination=destination)
            # A short answer requires its immediately preceding verbatim question.
            for e in patient:
                if norm(e["quote"]) in {"да","нет","не знаю","не помню"}:
                    pos=order[e["segment_id"]]
                    if pos and src["segments"][pos-1]["role"]=="doctor" and src["segments"][pos-1]["role_confirmed"] and src["segments"][pos-1]["text"].count("?")==1:
                        q=src["segments"][pos-1];context=dict(segment_id=q["id"],quote=q["text"])
                        if context not in value["evidence"]:value["evidence"].append(context);change("add_short_answer_context",rid,row,value)
            if destination!=section:change("route_supported_row",rid,row,value,destination=destination)
            emit(destination,value,rid)
    for f in active:
        if f["id"] not in covered:
            row=canonical(f)
            for target in targets(f):emit(target,row,"source:"+f["id"])
            change("recover_explicit_source_fact","source:"+f["id"],None,row,fact_ids=[f["id"]])
    if plan and not any(mentions_sleep(r,plan.sleep["evidence"][0]["segment_id"])
                        for r in draft["sections"]["illness_history"]):
        emit("illness_history",plan.sleep,plan.row_id)
        change("preserve_nightly_course",plan.row_id,None,plan.sleep,destination="illness_history")
    # Recover only a literal, actually uttered uncertainty; never infer UNKNOWN
    # or a clinical negative from an absent topic. Unrecognized grammar stays text.
    for segment in src["segments"]:
        if segment["role"]!="patient" or not segment["role_confirmed"] or reported_frame(segment["text"]) or not unknown_statement(segment["text"]):continue
        quote=segment["text"]
        if held_ids([dict(segment_id=segment["id"],quote=quote)]):continue
        represented=any(any(e["segment_id"]==segment["id"] and (e["quote"] in quote or quote in e["quote"]) for e in row["evidence"]) and re.search(r"не (?:зна|помн)|неизвест",row["text"],re.I) for rows in draft["sections"].values() for row in rows)
        if not represented:
            evidence=contextual_evidence([dict(segment_id=segment["id"],quote=quote)])
            row=dict(text=contextual_text(quote,evidence),evidence=evidence);target=unknown_destination(evidence)
            emit(target,row,"source:"+segment["id"]);change("recover_literal_uncertainty","source:"+segment["id"],None,row,destination=target)
    # Only the name and a separately verified dose may be rebuilt from
    # the dialogue. Other mixed rows must retain their original evidence.
    recall=active_recall(src,active)
    if recall and (recall.initial["id"] in held or any(
            e["segment_id"]==recall.initial["id"] and e["kind"]=="support" and available(e)
            for f in facts if f["review_status"]!="PROPOSED" for e in f["evidence"])):
        recall=None
    if recall and (not recall.dose or recall.dose[1]["id"] not in held):
        rows=draft["sections"]["illness_history"]
        positions,rendered=linked_rows(recall,rows)
        if positions:
            code="link_recalled_medication" if len(rendered)==1 else "link_recalled_medication_and_dose"
            change(code,"source:"+recall.reply["id"],[rows[i] for i in positions],
                   rendered[0] if len(rendered)==1 else rendered,destination="illness_history")
            for i in reversed(positions):
                rows.pop(i)
            rows[positions[0]:positions[0]]=rendered
    # Gaps are not clinical states. Correct only an exact named concept and a
    # matching literal citation/context, or a wholly explicit unqualified topic.
    aliases={"голоса":"voices","панические атаки":"panic_attacks","приступы паники":"panic_attacks","мысли о самоубийстве":"suicidal_thoughts","суицидальные мысли":"suicidal_thoughts","план самоубийства":"suicidal_plan","plan_suicide":"suicidal_plan","попытки самоубийства":"suicide_attempts"}
    answers, requests = {}, {}
    restore_unknown = False
    if ((review_answered_turns or review_patient_requests or restore_allergy_unknown)
            and source.get("synthetic") is True and not held
            and not analysis["view"]["clarifications"] and not row_reviews
            and not analysis["record"]["removed_fact_ids"] and not provenance_errors(original,source)
            and all(f["review_status"] == "PROPOSED" for f in facts)):
        from backend.answered_turns import classify_turns, answer_review, patient_requests, request_review
        restore_unknown = restore_allergy_unknown
        if review_answered_turns:
            answers = classify_turns(src)
        if review_patient_requests:
            requests = patient_requests(src)
    for i,gap in enumerate(original["gaps"]):
        if (recall and gap["status"]=="patient_does_not_know"
                and norm(gap["topic"]) in {"current_medication_name","current_drug_name",
                                           "название препарата","название лекарства"}
                and {e["segment_id"] for e in gap["evidence"]}=={recall.initial["id"]}):
            change("quarantine_recalled_name","gaps:"+str(i),gap)
            continue
        broad=next((section for section in ("illness_history","life_history") if norm(gap["topic"]).startswith({"illness_history":"анамнез болезни","life_history":"анамнез жизни"}[section]) or norm(gap["topic"])==section),None)
        if gap["status"]=="not_discussed" and broad and draft["sections"][broad]:
            change("quarantine_overbroad_missing_topic","gaps:"+str(i),gap);continue
        relevant=list({f["id"]:f for e in gap["evidence"] for f in references(e,True)}.values())
        topic=aliases.get(norm(gap["topic"]),norm(gap["topic"]) if norm(gap["topic"]) in CATALOG else None)
        if topic is None:
            named=mentions(gap["topic"])
            if len(named)==1:
                topic=next(iter(named))
                relevant=[f for f in relevant if f["concept"]==topic and (not f["qualifier"] or any(re.search(r"\b"+re.escape(name)+r"\b",gap["topic"],re.I) for name in {f["qualifier"],f["qualifier"][:-1] if f["qualifier"].endswith("а") else f["qualifier"]}))]
        else:
            relevant=[f for f in relevant if f["concept"]==topic]
            if not gap["evidence"]:relevant=[f for f in active if f["concept"]==topic and f["subject"]=="patient"]
        # A known symptom does not establish its cause, duration or past drug
        # name. State contradictions require a whole named state/object topic.
        exact_state_topic=norm(gap["topic"]) in aliases or norm(gap["topic"]) in CATALOG
        if topic in CATALOG:
            rule=CATALOG[topic]
            exact_state_topic |= any(re.fullmatch(rule[k],norm(gap["topic"]),re.I) for k in ("nom","gen") if k in rule)
            if topic in {"drug_allergy","drug_reaction"}:
                exact_state_topic |= bool(re.fullmatch(r"(?:аллерги[яи]|реакци[яи]) (?:на|после) [а-яёa-z][а-яёa-z0-9-]*",norm(gap["topic"]),re.I))
        if gap["status"]=="question_without_answer":
            answered=[]
            named=mentions(gap["topic"])
            for e in gap["evidence"]:
                pos=order.get(e["segment_id"],-1)
                if pos<0 or pos+1>=len(src["segments"]):continue
                q=src["segments"][pos];a=src["segments"][pos+1]
                if q["role"]!="doctor" or not q["role_confirmed"] or e["quote"]!=q["text"] or a["role"]!="patient" or not a["role_confirmed"]:continue
                for f in active:
                    names={f["qualifier"],f["qualifier"][:-1] if f["qualifier"] and f["qualifier"].endswith("а") else f["qualifier"]}
                    same_object=not f["qualifier"] or any(re.search(r"\b"+re.escape(name)+r"\b",gap["topic"]+" "+q["text"],re.I) for name in names if name)
                    if same_object and f["concept"] in named and any(x["kind"]=="support" and x["segment_id"]==a["id"] for x in f["evidence"]):answered.append(f["id"])
            if answered:
                change("quarantine_answered_question_gap","gaps:"+str(i),gap,fact_ids=sorted(set(answered)));continue
        states={effective_state(f) for f in relevant}
        contradict=exact_state_topic and ((gap["status"]=="not_discussed" and bool(relevant)) or (gap["status"]=="patient_does_not_know" and bool(states) and "UNKNOWN" not in states))
        if contradict:change("remove_gap_contradicted_by_source","gaps:"+str(i),gap,fact_ids=[f["id"] for f in relevant]);continue
        if answers and (review := answer_review(gap, answers)):
            review["row_id"] = f"gaps:{i}"
            gap_reviews.append(review)
            change("quarantine_answered_turn", review["row_id"], gap,
                   answer_id=review["evidence"][1]["segment_id"])
            continue
        scope_review=answered_scope_review(gap,src,active,draft)
        if scope_review:
            scope_review["row_id"]="gaps:"+str(i);gap_reviews.append(scope_review)
            change("quarantine_answered_opaque_gap","gaps:"+str(i),gap,fact_ids=scope_review["fact_ids"]);continue
        if not exact_state_topic and (any(f["concept"] in mentions(gap["topic"]) for f in active) or gap["topic"].count(",")>=2):
            gap_reviews.append(dict(code="gap_scope_requires_review",row_id="gaps:"+str(i),topic=gap["topic"],
                message="Known states do not establish every attribute in this gap; narrow the topic before treating it as unassessed",evidence=copy.deepcopy(gap["evidence"])))
        if requests and (review := request_review(gap, requests)):
            review["row_id"] = f"gaps:{i}"
            gap_reviews.append(review)
            change("quarantine_patient_request", review["row_id"], gap,
                   question_id=review["evidence"][0]["segment_id"])
            continue
        draft["gaps"].append(copy.deepcopy(gap))
    if restore_unknown and not gap_reviews:
        from backend.allergy_unknown import missing_allergy_gap
        addition = missing_allergy_gap(src, analysis, active, original, draft)
        if addition:
            gap, fact_id = addition
            draft["gaps"].append(gap)
            change("restore_allergy_unknown", "source:" + gap["evidence"][0]["segment_id"],
                   None, gap, fact_ids=[fact_id])
    if (route_sleep_duplicates and source.get("synthetic") is True and not sleep_course
            and not held and not analysis["view"]["clarifications"] and not row_reviews
            and not analysis["record"]["removed_fact_ids"] and not provenance_errors(original,source)):
        from backend.sleep_routing import duplicate_positions
        for position,rid in duplicate_positions(original,draft,src,paraphrases=match_sleep_paraphrases,
                                                partial_complaint=allow_partial_sleep_complaint,
                                                improvement=route_sleep_improvement,
                                                past_label=match_sleep_past_label):
            removed=draft["sections"]["complaints"].pop(position)
            change("retain_sleep_in_history_only",rid,removed,destination="illness_history")
    errors=provenance_errors(draft,source)
    if errors:raise ValueError("Prepared medical draft still has invalid provenance")
    draft_warnings=semantic_warnings(draft,source,analysis)
    if (review_sleep_time and source.get("synthetic") is True and not held
            and not analysis["view"]["clarifications"] and not row_reviews
            and not analysis["record"]["removed_fact_ids"] and not provenance_errors(original,source)):
        from backend.sleep_routing import annotate_sleep_time
        annotate_sleep_time(draft_warnings,draft,src)
    return dict(extraction_result=original,draft_result=draft,clinical_record=analysis["record"],clinical_view=analysis["view"],
        semantic_extraction=analysis["extraction"],semantic_warnings=semantic_warnings(original,source,analysis),
        draft_semantic_warnings=draft_warnings,draft_gap_reviews=gap_reviews,draft_row_reviews=row_reviews,normalization_actions=changes,
        original_provenance_errors=provenance_errors(original,source),draft_provenance_errors=errors,
        requires_clinician_review=True,export_ready=False,replayed=analysis["replayed"])
