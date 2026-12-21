"""Conservative offline extraction from supplied, role-labelled Russian text."""
import re
from backend.medication_recall import medication_recall
from backend.clinical_semantics import (
    ClinicalContractError,normalize_source,cite,_make_fact_for_source,fact_key,effective_state,
)

CATALOG={
    "panic_attacks":dict(domain="panic",nom=r"(?:панические атаки|приступы паники)",gen=r"(?:панических атак|приступов паники)",mention=r"паник|паническ"),
    "medication_use":dict(domain="medication",mention=r"лекарств|препарат|принима|принимал"),
    "medication_name":dict(domain="medication",mention=r"названи\w* (?:лекарств|препарат)"),
    "drug_allergy":dict(domain="allergy",mention=r"аллерги"),
    "drug_reaction":dict(domain="allergy",mention=r"сыпь|реакци"),
    "suicidal_thoughts":dict(domain="suicidality",nom=r"мысли о самоубийстве",gen=r"мыслей о самоубийстве",mention=r"мысл\w* о самоубийств"),
    "suicidal_plan":dict(domain="suicidality",nom=r"план самоубийства",gen=r"плана самоубийства",mention=r"план\w* самоубийств"),
    "suicide_attempts":dict(domain="suicidality",nom=r"попытки самоубийства",gen=r"попыток самоубийства",mention=r"попыт\w* самоубийств"),
    "voices":dict(domain="psychotic",nom=r"голоса",gen=r"голосов",mention=r"голос"),
    "persecutory_concern":dict(domain="psychotic",nom=r"опасения преследования",gen=r"опасений преследования",mention=r"преследован"),
    "low_mood":dict(domain="affective",nom=r"(?:сниженное|подавленное) настроение",gen=r"(?:сниженного|подавленного) настроения",mention=r"снижен\w* настроен|снижа(?:ется|лось) настроение|подавлен\w* настроен"),
    "elevated_mood":dict(domain="affective",nom=r"повышенное настроение",gen=r"повышенного настроения",mention=r"повышен\w* настроен"),
}
DEFAULT_CONCEPTS=tuple(CATALOG)
CORRECTION=re.compile(r"^(?:нет[, ]+)?(?:вы меня неправильно поняли|я ошибся(?: с доз(?:ой|ировкой))?|я ошиблась(?: с доз(?:ой|ировкой))?|я перепутал(?:а)? (?:дозу|дозировку)|уточню(?: доз(?:у|ировку))?|исправляю(?: доз(?:у|ировку))?)[,: ]+(.+)$",re.I)
UNCERTAIN=re.compile(r"\b(?:кажется|возможно|наверное|не уверен|предполагаю)\b",re.I)
TIME_PREFIX=re.compile(r"^(сейчас|раньше|в прошлом|в \d{4} году)\s+",re.I)
RESOLVED_TIME=r"(?:сейчас|теперь|последние (?:\d+|три|два|шесть) (?:месяца|месяцев|недели|недель|дня|дней))"
FAMILY={"мамы":"mother","матери":"mother","отца":"father","брата":"brother","сестры":"sister"}
OBJECT=r"[а-яёa-z][а-яёa-z0-9-]*(?: [а-яёa-z][а-яёa-z0-9-]*)?"

# Only explicit framing at the start of this utterance. This is a bounded
# abstention rule, not reported-speech resolution or an attribution guess.
REPORTED_FRAME=re.compile(
    r"^(?:(?:я )?(?:прочту|читаю|зачитаю|цитирую|повторяю|пересказываю)\b"
    r"[^.!?]{0,100}\b(?:запис\w*|выписк\w*|рецепт\w*|пример\w*|"
    r"сообщени\w*|рассказ\w*|анкет\w*|текст\w*|пункт\w*)|"
    r"(?:это )?(?:фраза|цитата) из\b)",re.I)

def reported_frame(text):
    return REPORTED_FRAME.match(text.strip()) is not None

def mentions(text):
    return {key for key,rule in CATALOG.items() if re.search(rule["mention"],text,re.I)}

def _state(state,scope="UNSPECIFIED",time_text=None,qualifier=None,attributes=None):
    return dict(state=state,scope=scope,time_text=time_text,qualifier=qualifier,attributes=attributes or {})


UNTYPED_ATTACKS_CLARIFICATION="untyped_attacks_requires_clarification"

def untyped_attacks_statement(text):
    """Recognize a bounded wording needing clarification, never a clinical type."""
    if text.rstrip().endswith("?") or UNCERTAIN.search(text):return False
    t=text.strip().rstrip(".!").strip()
    prefix=TIME_PREFIX.match(t)
    if prefix:t=t[prefix.end():]
    return bool(re.fullmatch(r"(?:у меня )?(?:(?:есть|бывают|были) приступы|приступы (?:есть|бывают|были)|приступов (?:нет|не было)|не было приступов)",t,re.I))

def match_assertion(text,concept,hint=None):
    """Only whole supported clauses; a mention is never enough to affirm."""
    if text.rstrip().endswith("?"):
        return None
    t=text.strip().rstrip(".!").strip()
    if UNCERTAIN.search(t):
        return None
    prefix=TIME_PREFIX.match(t)
    scope="UNSPECIFIED";time_text=None
    if prefix:
        time_text=prefix[1];scope="CURRENT" if prefix[1].casefold()=="сейчас" else "PAST"
        t=t[prefix.end():]
    rule=CATALOG[concept]
    if "nom" in rule:
        nom,gen=rule["nom"],rule["gen"]
        if concept=="panic_attacks" and hint=="panic_attacks":
            nom=rf"(?:{nom}|приступы)";gen=rf"(?:{gen}|приступов)"
        # Extend only a single explicitly named mood clause. Do not resolve
        # "его" across sentences, competing symptoms, or plural concepts.
        pronouns=r"(?:их|этого|его)" if concept in {"low_mood","elevated_mood"} else r"(?:их|этого)"
        resolved=re.fullmatch(rf"раньше (?:были|было) {nom}, (?:а )?({RESOLVED_TIME}) (?:{pronouns} )?нет",text.strip().rstrip(".!"),re.I)
        if resolved:
            return _state("RESOLVED","PAST_TO_CURRENT",resolved[1])
        if re.fullmatch(rf"(?:не знаю|не помню),? (?:были|было|был|есть|возникали) ли {nom}",t,re.I):
            return _state("UNKNOWN","PAST" if re.search(r"были|было|был|возникали",t,re.I) else "CURRENT" if re.search(r"\bесть\b",t,re.I) else scope,time_text)
        if re.fullmatch(rf"(?:у меня )?(?:никогда )?не (?:было|были) {gen}|{gen} (?:никогда )?не (?:было|были)|{gen} нет|{nom} отсутствуют",t,re.I):
            return _state("NEGATED","LIFETIME" if "никогда" in t.casefold() else scope if scope!="UNSPECIFIED" else "CURRENT" if re.search(r"\bнет\b|отсутствуют",t,re.I) else "PAST",time_text or (re.search(r"\bникогда\b",t,re.I)[0] if "никогда" in t.casefold() else None))
        # Complete genitive self-negation only. Keep the existing time parser,
        # exact named concept and patient/relative source guard.
        if re.fullmatch(rf"у меня {rule['gen']} нет",t,re.I):
            return dict(_state("NEGATED",scope if scope!="UNSPECIFIED" else "CURRENT",time_text),_self_report=True)
        # Only the complete named self-report with terminal "есть"; do not
        # broaden short contextual labels or arbitrary word order.
        if re.fullmatch(rf"у меня {rule['nom']} есть",t,re.I):
            return dict(_state("PRESENT",scope if scope!="UNSPECIFIED" else "CURRENT",time_text),_self_report=True)
        if re.fullmatch(rf"(?:у меня )?(?:есть|бывают|были|было) {nom}|{nom} (?:есть|бывают|были|было)|у меня {nom}",t,re.I):
            return _state("PRESENT",scope if scope!="UNSPECIFIED" else "PAST" if re.search(r"\bбыли\b|\bбыло\b",t,re.I) else "CURRENT",time_text)
        if concept in {"low_mood","elevated_mood"} and re.fullmatch(nom,t,re.I):
            return _state("PRESENT",scope if scope!="UNSPECIFIED" else "CURRENT",time_text)
    if concept=="voices":
        if re.fullmatch(r"(?:я )?не слышу голосов|голоса не слышу",t,re.I):
            return _state("NEGATED",scope if scope!="UNSPECIFIED" else "CURRENT",time_text)
        if re.fullmatch(r"(?:я )?слышу голоса(?:, когда никого нет)?",t,re.I):
            return _state("PRESENT",scope if scope!="UNSPECIFIED" else "CURRENT",time_text)
        m=re.fullmatch(rf"раньше (?:я )?слышал(?:а)? голоса, ({RESOLVED_TIME}) (?:их )?не слышу",text.strip().rstrip(".!"),re.I)
        if m:return _state("RESOLVED","PAST_TO_CURRENT",m[1])
    if concept=="medication_use":
        if re.fullmatch(r"принимаю (?:лекарство|препарат), название не помню",t,re.I):
            return _state("PRESENT","CURRENT",time_text)
        if re.fullmatch(r"не помню название принимаемого (?:препарата|лекарства)",t,re.I):
            return _state("PRESENT","CURRENT",time_text)
        if re.fullmatch(r"(?:я )?не принимаю (?:никаких )?(?:лекарств|препаратов)|лекарств не принимаю",t,re.I):
            return _state("NEGATED","CURRENT",time_text)
        m=re.fullmatch(rf"(?:не знаю|не помню),? принимал(?:а)? ли ({OBJECT})",t,re.I)
        if m:return _state("UNKNOWN","PAST",time_text,m[1])
        m=re.fullmatch(rf"(не )?(?:принимаю|принимал|принимала) ([а-яёa-z][а-яёa-z0-9-]*)(?: (\d+(?:[.,]\d+)?\s*(?:мг|мкг|г))(?P<regimen> (?:утром|вечером|дважды в день|один раз в день))?)?",t,re.I)
        if m:
            attrs={}
            if m[3]:attrs["dose"]=m[3]
            if m["regimen"]:attrs["regimen"]=m["regimen"].strip()
            qualifier=None if m[2].casefold() in {"лекарство","лекарства","препарат","препараты"} else m[2]
            return _state("NEGATED" if m[1] else "PRESENT",scope if scope!="UNSPECIFIED" else "CURRENT" if re.search("принимаю",t,re.I) else "PAST",time_text,qualifier,attrs)
    if concept=="medication_name" and re.fullmatch(r"не помню название (?:принимаемого )?(?:препарата|лекарства)|принимаю (?:лекарство|препарат), название не помню",t,re.I):
        return _state("UNKNOWN","CURRENT",time_text)
    if concept=="drug_allergy":
        # Preserve the patient's literal state report; never infer allergy
        # resolution from a different symptom or from a past-only resolution.
        m=re.fullmatch(rf"(?:у меня )?аллергия на ({OBJECT}) (неизвестна|прошла|исчезла)",t,re.I)
        if m:
            if m[2].casefold()=="неизвестна":
                return _state("UNKNOWN",scope,time_text,m[1])
            if scope=="PAST":return None
            return _state("RESOLVED","PAST_TO_CURRENT",time_text,m[1])
        # Parse a terminal copula before the generic one/two-word object.
        # Otherwise "пенициллин отсутствует" becomes a false drug name.
        m=re.fullmatch(rf"(?:у меня )?аллергия на ({OBJECT}) (есть|отсутствует)",t,re.I)
        if m:return _state("PRESENT" if m[2].casefold()=="есть" else "NEGATED",
                           scope if scope!="UNSPECIFIED" else "CURRENT",time_text,m[1])
        m=re.fullmatch(rf"(?:не знаю|не помню),? есть ли аллергия на ({OBJECT})",t,re.I)
        if m:return _state("UNKNOWN",scope,time_text,m[1])
        m=re.fullmatch(rf"(?:у меня )?(?:нет|не было|никогда не было) аллергии на ({OBJECT})|аллергии на ({OBJECT}) (?:нет|не было)",t,re.I)
        if m:return _state("NEGATED","LIFETIME" if "никогда" in t.casefold() else scope if scope!="UNSPECIFIED" else "CURRENT" if "нет" in t.casefold() else "PAST",time_text,m[1] or m[2])
        m=re.fullmatch(rf"(?:у меня )?аллергия на ({OBJECT}) (была|отрицается)",t,re.I)
        if m:
            if m[2].casefold()=="была":
                if scope=="CURRENT":return None
                return _state("PRESENT","PAST",time_text,m[1])
            return _state("NEGATED",scope if scope!="UNSPECIFIED" else "CURRENT",time_text,m[1])
        m=re.fullmatch(rf"(?:у меня )?(?:есть )?аллергия на ({OBJECT})",t,re.I)
        if m and not ambiguous_allergy_name(m[1]):
            return _state("PRESENT",scope if scope!="UNSPECIFIED" else "CURRENT",time_text,m[1])
    if concept=="drug_reaction":
        m=re.fullmatch(r"после ([а-яёa-z][а-яёa-z0-9-]*) (?:была|появилась) сыпь(?: ((?:\d+|два|три|четыре|пять) (?:года|лет|месяца|месяцев|недели|недель) назад))?",t,re.I)
        if m:return _state("PRESENT","PAST",m[2] or time_text,m[1])
    return None

def ambiguous_allergy_name(name):
    # A bare second word could be a predicate. Only accept the supported
    # adjective + noun form here. Explicit terminal copulas are parsed above.
    return " " in name and not re.fullmatch(r"[а-яё-]+ую кислоту",name,re.I)


def uncertain_allergy_clause(text):
    return bool(re.search(r"\bаллергия на [\w-]+ (?:не )?(?:исключена|сомнительна|возможна|маловероятна|предполагается)[.!]?$",text,re.I))


def object_supported(match):
    if not match["qualifier"]:return True
    reserved={"сейчас","раньше","вчера","сегодня","никогда","не","нет","было","были",
              "кажется","возможно","неизвестно","ничего","какое-то","что-то",
              "есть","отсутствует","отсутствуют","неизвестна","прошла","исчезла"}
    return not any(word in reserved for word in match["qualifier"].casefold().split())

def ambiguous_family_question(question):
    """Bounded abstention; explicit own-person framing remains a control."""
    return bool(re.search(r"мам|матер|отц|брат|сестр|родствен|пациент|\bмать\b|\bотец\b",question,re.I)) and not bool(
        re.search(r"\bу (?:вас|тебя)\b",question,re.I))

def contextual_answer(text):
    assertion=text.strip().rstrip(".!")
    correction=CORRECTION.fullmatch(assertion)
    if correction:assertion=correction[1]
    if assertion.casefold() in {"да","нет","не знаю","не помню"}:return True
    return any(re.fullmatch(CATALOG[c]["nom"],assertion,re.I) for c in {"low_mood","elevated_mood"})

def ambiguous_question_subject(fact,source):
    """Identify a historical unsupported patient assignment without mutating it."""
    if not source or fact["subject"]!="patient" or not fact["speaker"] or fact["speaker"]["role"]!="patient":return False
    support=[e for e in fact["evidence"] if e["kind"]=="support"]
    questions=[e for e in fact["evidence"] if e["kind"]=="context" and e["speaker_role"]=="doctor"]
    if len(support)!=1 or len(questions)!=1 or not contextual_answer(support[0]["quote"]):return False
    segments=source["segments"];q=questions[0]
    qi=next((i for i,s in enumerate(segments) if s["id"]==q["segment_id"]),-10)
    ai=next((i for i,s in enumerate(segments) if s["id"]==support[0]["segment_id"]),-20)
    return ai==qi+1 and q["quote"]==segments[qi]["text"] and ambiguous_family_question(q["quote"])

def short_answer_allowed(question,concept):
    if concept not in CATALOG or concept in {"medication_use","medication_name","drug_allergy","drug_reaction"}:
        return False
    # A topic mention in a question about memory, knowledge, etc. is not
    # a yes/no question about the state itself. Only accept direct frames.
    if mentions(question)!={concept} or ambiguous_family_question(question):
        return False
    if re.search(r"\bу вас\b",question,re.I):
        question=re.sub(r", когда ваш(?:а)? (?:отец|мать|брат|сестра) болел(?:а)?\?$","?",question,flags=re.I)
    rule=CATALOG[concept]
    if "nom" not in rule:return False
    time=r"(?:раньше|в прошлом|сейчас|сегодня|в \d{4} году)"
    topic=rule["nom"]
    predicate=r"(?:есть|бывают|были|было|был|возникали|возникал)"
    if concept=="voices":predicate=r"(?:есть|были|бывают|слышите|слышали|слышал|слышала)"
    if concept=="suicide_attempts":predicate=r"(?:были|совершали|совершал|совершала)"
    person=r"(?:у вас|у тебя|вы|ты)"
    before=rf"(?:(?:{person}|{time}) ){{0,2}}"
    direct=rf"{before}(?:{predicate} (?:ли )?{before}{topic}|{topic} {predicate})"
    return bool(re.fullmatch(rf"{direct}(?: {time})?\?",question.strip(),re.I)
                and len(re.findall(rf"\b{time}\b",question,re.I))<=1)

def inverted_voice_denial(source, segment_id, quote, question):
    """Only a whole, current self-report following a direct question about voices."""
    if not source or not question or not re.fullmatch(
            r"(?:вы (?:сейчас )?слышите|слышите (?:ли )?вы(?: сейчас)?|сейчас вы слышите) голоса\?",
            question.strip(), re.I):
        return None
    match = re.fullmatch(r"(?:(сейчас) )?голосов (?:я )?не слышу[.!]?", quote, re.I)
    if not match:
        return None
    for before, reply in zip(source["segments"], source["segments"][1:]):
        if reply["id"] != segment_id:
            continue
        if (before["role"] == "doctor" and before["role_confirmed"]
                and before["kind"] == reply["kind"] == "utterance" and before["text"] == question
                and reply["role"] == "patient" and reply["role_confirmed"]
                and reply["text"].strip() == quote):
            return _state("NEGATED", "CURRENT", match[1])
    return None


def contextual_time(assertion,concept,match,question):
    if not question or question.count("?")!=1:
        return match
    short=assertion.rstrip(".!").strip().casefold()
    bare=concept in {"low_mood","elevated_mood"} and re.fullmatch(CATALOG[concept]["nom"],short,re.I)
    if short not in {"да","нет","не знаю","не помню"} and not bare:
        return match
    marker=re.search(r"\b(?:в \d{4} году|раньше|в прошлом|сейчас|сегодня)\b",question,re.I)
    if marker:
        result=dict(match);result["scope"]="CURRENT" if marker[0].casefold() in {"сейчас","сегодня"} else "PAST"
        result["time_text"]=marker[0];return result
    # Preserve the established scope for an unspecified report of not
    # remembering. Explicit yes/no replies can also use masculine past tense.
    if re.search(r"были ли|было ли",question,re.I) or (
            short in {"да","нет"} and re.search(r"\b(?:был[ои]?|слышали|совершали|возникали?)\b",question,re.I)):
        result=dict(match);result["scope"]="PAST";result["time_text"]=None;return result
    return match

def _subject(segment,text):
    if re.match(r"^у пациента ",text,re.I):
        return "patient",re.sub(r"^у пациента ","",text,flags=re.I)
    m=re.match(r"^у (?:моей )?(мамы|матери|отца|брата|сестры) ",text,re.I)
    if m:return "relative:"+FAMILY[m[1].casefold()],text[m.end():]
    if segment["role"]=="relative":
        return "speaker:"+segment["speaker_id"],text
    return "patient",text

def _sentences(text):
    cursor=0
    for part in re.split(r"(?<=[.!?])\s+",text):
        position=text.find(part,cursor)
        cursor=position+len(part)
        quote=part.strip()
        if quote:
            yield quote,position+len(part)-len(part.lstrip())

UNPARSED_CORRECTION="unparsed_correction_requires_review"
CORRECTION_CUE=re.compile(r"^(?:нет[, ]+)?(?:я (?:ошибся|ошиблась|перепутал|перепутала)[^,:.!?]{0,60}|поправка[^,:.!?]{0,50}|уточняю[^,:.!?]{0,50})[:,]\s*(.+)$",re.I)

def later_correction_evidence(fact,source,known_facts=()):
    """Hold an earlier value when a later explicit same-person correction disputes it.

    This is a review hold, never deletion or an invented replacement. A named
    existing drug isolates its target; an unidentified target requires review.
    """
    if not source or fact["source"]["id"]!=source["id"] or not fact.get("speaker") or fact["speaker"]["role"]!="patient":return []
    supports=[e for e in fact["evidence"] if e["kind"]=="support"]
    if len(supports)!=1:return []
    index={s["id"]:i for i,s in enumerate(source["segments"])}
    if supports[0]["segment_id"] not in index:return []
    start=index[supports[0]["segment_id"]];result=[]
    for i,segment in enumerate(source["segments"]):
        if i<start or segment["speaker_id"]!=fact["speaker"]["id"] or segment["role"]!="patient" or not segment["role_confirmed"] or reported_frame(segment["text"]):continue
        for quote,offset in _sentences(segment["text"]):
            if i==start and offset<=supports[0]["start_char"]:continue
            subject,assertion=_subject(segment,quote)
            correction=CORRECTION.fullmatch(assertion.rstrip(".!")) or CORRECTION_CUE.fullmatch(assertion.rstrip(".!"))
            if not correction:continue
            subject_after,body=_subject(segment,correction[1])
            if subject_after!="patient":subject=subject_after
            if subject!=fact["subject"] or fact["concept"] not in mentions(body):continue
            match=match_assertion(body,fact["concept"])
            if match and match["scope"]=="CURRENT" and fact["temporal"]["scope"] in {"PAST","LIFETIME"}:continue
            if match and match["scope"]=="PAST" and fact["temporal"]["scope"]=="PAST" and match["time_text"] and fact["temporal"]["text"] and match["time_text"].casefold()!=fact["temporal"]["text"].casefold():continue
            named=(match or {}).get("qualifier")
            known_names={(f.get("qualifier") or "").casefold() for f in known_facts if f["subject"]==subject and f["concept"]==fact["concept"]}
            if named and named.casefold() in known_names and (fact.get("qualifier") or "").casefold()!=named.casefold():continue
            result.append(cite(source,segment["id"],quote,kind="context",start=offset))
    return result

def same_reporter(fact,source_id,speaker):
    """Within a single record, only explicit speaker ids can span dialogues."""
    return fact["speaker"]==speaker and (
        fact["source"]["id"]==source_id or speaker["id"]!=speaker["role"])


def same_assertion(left,right):
    if left["source"]["id"]!=right["source"]["id"]:return False
    if fact_key(left)!=fact_key(right) or left["state"]!=right["state"]:return False
    def signature(f):
        return [(e["kind"],e["segment_id"],e["segment_sha256"],e["start_char"],e["quote"])
                for e in f["evidence"]]
    return signature(left)==signature(right)


def support_scope_issue(fact,source):
    """Require the whole sentence and a trustworthy frame for contextual answers."""
    support=[e for e in fact["evidence"] if e["kind"]=="support"]
    if len(support)!=1 or not source:return None
    e=support[0]
    segments=source["segments"]
    pos=next((i for i,s in enumerate(segments) if s["id"]==e["segment_id"]),None)
    if pos is None:return "unverified_statement_scope"
    text=segments[pos]["text"]
    if fact["concept"]=="medication_use" and re.match(r"^(?:я )?вспомнил(?:а)?, ",e["quote"],re.I):
        recall=medication_recall(source)
        if not recall or recall.reply["id"]!=e["segment_id"]:
            return "unverified_answer_context"
    if (e["quote"],e["start_char"]) not in _sentences(text):
        return "unverified_statement_scope"
    name=fact.get("qualifier")
    if (fact["concept"]=="drug_allergy" and name and ambiguous_allergy_name(name)
            and object_supported(fact) and e["quote"].rstrip(".!").casefold().endswith(name.casefold())):
        return "unverified_allergy_object"
    if not contextual_answer(e["quote"]):return None
    short=e["quote"].rstrip(".!").casefold() in {"да","нет","не знаю","не помню"}
    questions=[q for q in fact["evidence"] if q["kind"]=="context" and q["speaker_role"]=="doctor"]
    if not questions and not short:return None
    if pos==0 or len(questions)!=1 or text[:e["start_char"]].strip():
        return "unverified_answer_context"
    previous=segments[pos-1]
    if (not previous["role_confirmed"] or previous["role"]!="doctor" or
            previous["kind"]=="observation" or previous["id"]!=questions[0]["segment_id"] or
            previous["text"]!=questions[0]["quote"] or
            (short and not short_answer_allowed(previous["text"],fact["concept"]))):
        return "unverified_answer_context"
    if (short and fact["temporal"]["scope"]=="UNSPECIFIED" and
            contextual_time(e["quote"],fact["concept"],_state("UNKNOWN"),previous["text"])["scope"]=="PAST"):
        return "unverified_answer_time"
    return None


def extract_clinical_facts(raw_source,*,concepts=None,known_facts=(),known_history=()):
    source=normalize_source(raw_source)
    selected=tuple(DEFAULT_CONCEPTS if concepts is None else concepts)
    if not set(selected)<=set(CATALOG):
        raise ClinicalContractError("concept","Unsupported automatic extraction concept")
    facts=[];assessments=[];clarifications=[];question=None;hint=None;seen=set();contexts={}
    working=list(known_facts)
    prior_facts=list(known_facts)+list(known_history)
    recall=medication_recall(source) if "medication_use" in selected else None
    for segment in source["segments"]:
        text=segment["text"]
        touched=mentions(text)
        if segment["role"]=="doctor" and segment["kind"]!="observation" and segment["role_confirmed"]:
            question=None;hint=None
            if "?" in text:
                question=segment
                hint=next(iter(touched)) if len(touched)==1 and text.count("?")==1 else None
                for c in touched:contexts[c]=cite(source,segment["id"],text,kind="context",start=0)
            continue
        if not segment["role_confirmed"] or segment["role"]=="unknown":
            question=None;hint=None
            if touched:
                context=cite(source,segment["id"],text,kind="context",start=0)
                clarifications.append(dict(code="unconfirmed_speaker",concepts=sorted(touched),evidence=[context]))
                for c in touched:contexts[c]=context
            continue
        if reported_frame(text):
            relevant=(touched | ({hint} if hint else set())) & set(selected)
            if relevant:
                context=cite(source,segment["id"],text,kind="context",start=0)
                clarifications.append(dict(code="reported_text_requires_clarification",
                                           concepts=sorted(relevant),evidence=[context]))
                for concept in relevant:contexts[concept]=context
            question=None;hint=None
            continue
        for sentence_no,(quote,offset) in enumerate(_sentences(text)):
            if sentence_no:
                question=None;hint=None
            subject,assertion=_subject(segment,quote)
            correction=CORRECTION.fullmatch(assertion.rstrip(".!"))
            if correction:
                assertion=correction[1]
                corrected_subject,assertion=_subject(segment,assertion)
                if corrected_subject!="patient":subject=corrected_subject
            short=assertion.rstrip(".!").casefold()
            if segment["role"]=="patient" and subject=="patient" and question and ambiguous_family_question(question["text"]) and contextual_answer(assertion):
                relevant=(mentions(question["text"]) | mentions(assertion)) & set(selected)
                if relevant:
                    evidence=[cite(source,question["id"],question["text"],kind="context",start=0),
                              cite(source,segment["id"],quote,kind="context",start=offset)]
                    clarifications.append(dict(code="ambiguous_question_subject",concepts=sorted(relevant),evidence=evidence))
                    for concept in relevant:contexts[concept]=evidence[-1]
                    continue
            recalled=recall and segment["id"]==recall.reply["id"] and question==recall.followup
            matches=[]
            for concept in selected:
                if recalled and concept=="medication_use":
                    match=_state("PRESENT","CURRENT",recall.time,recall.drug)
                else:
                    match=match_assertion(assertion,concept,hint)
                    if match is None and concept=="voices" and hint==concept and question:
                        match=inverted_voice_denial(source,segment["id"],quote,question["text"])
                if match is None and segment["role"]!="relative" and hint==concept and short in {"да","нет","не знаю","не помню"}:
                    # An answer to a negatively worded or compound question is ambiguous.
                    if question and short_answer_allowed(question["text"],concept):
                        match=_state("PRESENT" if short=="да" else "NEGATED" if short=="нет" else "UNKNOWN")
                if match and match.get("_self_report") and segment["role"] not in {"patient","relative"}:match=None
                if match and not object_supported(match):match=None
                if match:
                    match=contextual_time(assertion,concept,match,question["text"] if question else None)
                    matches.append((concept,match))
            if not matches:
                cue=correction or CORRECTION_CUE.fullmatch(quote.rstrip(".!"))
                if cue and segment["role"]=="patient":
                    targets=[f["id"] for f in working if any(e["segment_id"]==segment["id"] and e["quote"]==quote
                        for e in later_correction_evidence(f,source,working))]
                    if targets:
                        clarifications.append(dict(code=UNPARSED_CORRECTION,concepts=sorted(mentions(quote)&set(selected)),
                            fact_ids=targets,evidence=[cite(source,segment["id"],quote,kind="context",start=offset)]))
                        continue
                if hint is None and segment["role"] in {"patient","relative"} and untyped_attacks_statement(assertion):
                    clarifications.append(dict(code=UNTYPED_ATTACKS_CLARIFICATION,concepts=[],
                        evidence=[cite(source,segment["id"],quote,kind="context",start=offset)]))
                    continue
                relevant=(mentions(quote) or ({hint} if hint else set())) & set(selected)
                if relevant:
                    evidence=[cite(source,segment["id"],quote,kind="context",start=offset)]
                    clarifications.append(dict(code="ambiguous_or_unsupported_statement",concepts=sorted(relevant),evidence=evidence))
                    for c in relevant:contexts[c]=evidence[0]
                continue
            for concept,match in matches:
                evidence=[cite(source,segment["id"],quote,start=offset)]
                if question and (recalled or hint==concept or (concept in {"low_mood","elevated_mood"} and re.fullmatch(CATALOG[concept]["nom"],assertion.rstrip(".!"),re.I))):
                    evidence.append(cite(source,question["id"],question["text"],kind="context",start=0))
                state="CORRECTED" if correction else match["state"]
                target=None
                if correction:
                    superseded={f["supersedes_fact_id"] for f in working if f.get("supersedes_fact_id")}
                    candidates=[f for f in working if f["id"] not in superseded and
                        fact_key(f)==(subject,concept,(match["qualifier"] or "").casefold()) and f["state"]!="NOT_ASSESSED" and
                        same_reporter(f,source["id"],dict(id=segment["speaker_id"],role=segment["role"]))]
                    if match["scope"]=="CURRENT":candidates=[f for f in candidates if f["temporal"]["scope"] in {"CURRENT","UNSPECIFIED","PAST_TO_CURRENT"}]
                    if match["scope"]=="PAST" and match["time_text"]:candidates=[f for f in candidates if f["temporal"]["scope"]=="PAST" and (f["temporal"]["text"] or "").casefold()==match["time_text"].casefold()]
                    if len(candidates)==1:target=candidates[0]["id"]
                    else:clarifications.append(dict(code="ambiguous_correction_target",concepts=[concept],evidence=evidence))
                fact=_make_fact_for_source(source,concept=concept,domain=CATALOG[concept]["domain"],text=quote,
                    state=state,evidence=evidence,subject=subject,qualifier=match["qualifier"],
                    temporal_scope=match["scope"],temporal_text=match["time_text"],
                    attributes=match["attributes"],corrected_state=match["state"] if correction else None,
                    supersedes_fact_id=target)
                # Segment ids are local to one dialogue. Revisions may reuse
                # an unchanged answer while changing its qualifying question.
                duplicate=any(same_assertion(f,fact) for f in prior_facts)
                if not duplicate:
                    facts.append(fact);working.append(fact)
                seen.add(concept)
                if recalled:
                    # The verified use already carries the name. Never infer a dose.
                    seen.add("medication_name")
                    clarifications[:]=[c for c in clarifications if not (
                        c["code"]=="ambiguous_or_unsupported_statement"
                        and c["evidence"][0]["segment_id"]==recall.initial["id"])]
        for concept in touched & set(selected):
            if concept not in seen and concept not in contexts:
                contexts[concept]=cite(source,segment["id"],text,kind="context",start=0)
        # A question belongs only to its directly following answer.
        question=None;hint=None
    for concept in selected:
        if concept in seen:continue
        context=contexts.get(concept)
        reason="UNRESOLVED_MENTION" if context and context["speaker_role"]!="doctor" else "QUESTION_UNANSWERED" if context else "NO_MENTION"
        assessments.append(_make_fact_for_source(source,concept=concept,domain=CATALOG[concept]["domain"],
            text="Достоверные сведения по теме не установлены.",state="NOT_ASSESSED",
            evidence=[context] if context else [],assessment_reason=reason))
        if reason=="QUESTION_UNANSWERED":
            clarifications.append(dict(code="unanswered_question",concepts=[concept],evidence=[context]))
    return dict(version="clinical-semantics-v1",source=source,facts=facts,
                assessments=assessments,clarifications=clarifications)

def semantic_check(fact,source=None):
    """A bounded extra guard, not a proof of arbitrary clinical language."""
    if fact["state"]=="NOT_ASSESSED":
        if source and fact["concept"] in CATALOG:
            batch=extract_clinical_facts(source,concepts=[fact["concept"]])
            if batch["facts"]:return "assessment_mismatch"
            expected=batch["assessments"][0]
            if expected["assessment_reason"]!=fact["assessment_reason"] or expected["evidence"]!=fact["evidence"]:
                return "assessment_mismatch"
        return "recognized"
    supports=[e for e in fact["evidence"] if e["kind"]=="support"]
    if len(supports)!=1:return "unrecognized"
    if source and any(segment["id"]==supports[0]["segment_id"] and
                      reported_frame(segment["text"]) for segment in source["segments"]):
        return "reported_context_mismatch"
    quote=supports[0]["quote"]
    correction=CORRECTION.fullmatch(quote.rstrip(".!"))
    assertion=correction[1] if correction else quote
    # Explicit family subjects are stripped without changing reported_by.
    dummy=dict(role=fact["speaker"]["role"],speaker_id=fact["speaker"]["id"])
    subject,assertion=_subject(dummy,assertion)
    if subject!=fact["subject"]:return "subject_mismatch"
    questions=[e for e in fact["evidence"] if e["kind"]=="context" and e["speaker_role"]=="doctor"]
    hint=None;frame_question=None
    if source and len(questions)==1:
        question=questions[0]
        segments=source["segments"]
        qi=next((i for i,s in enumerate(segments) if s["id"]==question["segment_id"]),-10)
        ai=next((i for i,s in enumerate(segments) if s["id"]==supports[0]["segment_id"]),-20)
        if (ai==qi+1 and question["quote"]==segments[qi]["text"] and question["quote"].count("?")==1):
            frame_question=question["quote"]
            if mentions(question["quote"])=={fact["concept"]}:hint=fact["concept"]
    if ambiguous_question_subject(fact,source):return "ambiguous_question_subject"
    issue=support_scope_issue(fact,source)
    if issue:return issue
    if fact["concept"] not in CATALOG:return "unrecognized"
    if fact["domain"]!=CATALOG[fact["concept"]]["domain"]:return "domain_mismatch"
    if not object_supported(dict(qualifier=fact["qualifier"])):return "object_mismatch"
    match=match_assertion(assertion,fact["concept"],hint)
    if match is None and fact["concept"]=="voices" and hint=="voices":
        match=inverted_voice_denial(source,supports[0]["segment_id"],quote,frame_question)
    if match is None and source and frame_question and fact["concept"]=="medication_use":
        recall=medication_recall(source)
        if (recall and supports[0]["segment_id"]==recall.reply["id"]
                and quote==recall.reply["text"].strip() and frame_question==recall.followup["text"]):
            match=_state("PRESENT","CURRENT",recall.time,recall.drug)
    if match is None:
        short=assertion.rstrip(".!").casefold()
        questions=[e["quote"] for e in fact["evidence"] if e["kind"]=="context" and e["speaker_role"]=="doctor"]
        if hint and fact["speaker"]["role"]!="relative" and len(questions)==1 and short in {"да","нет","не знаю","не помню"}:
            topics=mentions(questions[0])
            if topics=={fact["concept"]} and short_answer_allowed(questions[0],fact["concept"]):
                match=_state("PRESENT" if short=="да" else "NEGATED" if short=="нет" else "UNKNOWN")
    if match and match.get("_self_report") and fact["speaker"]["role"] not in {"patient","relative"}:return "speaker_mismatch"
    if match is None or not object_supported(match):return "unrecognized"
    match=contextual_time(assertion,fact["concept"],match,frame_question)
    if match["state"]!=effective_state(fact):return "polarity_mismatch"
    if (match["qualifier"] or "").casefold()!=(fact["qualifier"] or "").casefold():return "object_mismatch"
    if match["scope"]!=fact["temporal"]["scope"] or match["time_text"]!=fact["temporal"]["text"]:return "temporal_mismatch"
    if match["attributes"]!=fact["attributes"]:return "attribute_mismatch"
    if bool(correction)!=(fact["state"]=="CORRECTED"):return "correction_mismatch"
    return "recognized"
