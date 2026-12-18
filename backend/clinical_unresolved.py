"""Read-only interview gaps. Never derive patient replies from model labels."""
import re

from backend.clinical_semantic_extraction import reported_frame
from backend.clinical_semantics import cite, digest


UNANSWERED = "question_without_answer"
UNKNOWN = "patient_does_not_know"
_UNCERTAINTY = re.compile(
    r"\b(?:не (?:знаю|помню|могу вспомнить)|мне неизвестн(?:о|а|ы|ен))\b", re.I)
_INDIRECT = re.compile(
    r'[«»"“”]|\b(?:если|допустим|например|сказал[аи]?|ответил[аи]?|цитирую|'
    r'спросил[аи]?|написано|говорит|говорил[аи]?|раньше|тогда|вчера|прежде)\b.*\b(?:не |мне неизвест)|'
    r'\b(?:вспомнил[аи]?|теперь знаю|сейчас знаю|уже знаю|не то (?:что|чтобы))\b', re.I)
_SILENCE = re.compile(r"(?:\[молчание\]|\[нет ответа\]|\.{3}|…)", re.I)
_RECALLED = re.compile(r"^(?:да,? )?(?:я )?(?:вспомнил[аи]?|теперь знаю)[,:!.\s]+[а-яёa-z0-9]", re.I)


# A request for a change in the room can interrupt an explicit question
# about sleep length. A reply containing any additional text is not skipped.
_SLEEP_LENGTH = re.compile(
    r"(?:сколько (?:часов|времени) (?:вы )?(?:обычно |сейчас )?спите"
    r"(?: за ночь| ночью| в сутки)?|как долго (?:вы )?спите)\?", re.I)
_ROOM_REQUEST = re.compile(
    r"можно (?:мне )?(?:открыть|закрыть|прикрыть) (?:окно|дверь)\?", re.I)
_WATER_REQUEST = re.compile(
    r"(?:а )?(?:можно (?:мне )?(?:(?:попросить|попить) )?|"
    r"(?:дайте|принесите|налейте) (?:мне )?)"
    r"(?:(?:стакан|глоток|немного) )?воды[?!.]?", re.I)


def _room_request(text):
    # Normalize politeness only for matching. Preserve the untouched transcript
    # and require the entire turn to be a request, without an embedded answer.
    if _ROOM_REQUEST.fullmatch(text):
        return True
    phrase = " ".join(text.casefold().split())
    phrase = re.sub(r"(?:^пожалуйста,? |,? пожалуйста,?(?= |[?!.]|$))", "", phrase, count=1)
    return bool(_WATER_REQUEST.fullmatch(phrase))


# Singular, current treatment and one bounded name-only answer. No dose,
# family member, historical treatment or second medication can fill this slot.
_NAME_QUESTION = re.compile(
    r"как называется (?:лекарство, которое|препарат, который) вы сейчас принимаете\?", re.I)
_NAME_UNKNOWN = re.compile(
    r"(?:название (?:лекарства|препарата) не помню|не помню(?: название (?:лекарства|препарата))?)"
    r"[.!]?", re.I)
_NAME_FOLLOWUP = re.compile(
    r"(?:удалось вспомнить|(?:вы )?вспомнили) название (?:лекарства|препарата)\?", re.I)
_DRUG_NAMES = r"сертралин|флуоксетин|эсциталопрам|пароксетин|агомелатин"
_NAME_REPLY = re.compile(
    rf"(?:я )?вспомнил(?:а)?, (?:сейчас )?принимаю (?:{_DRUG_NAMES})[.!]?", re.I)
_SAME_DOSE = re.compile(
    r"какую дозу этого (?:лекарства|препарата) вы принимаете\?", re.I)
_DOSE_UNKNOWN = re.compile(r"(?:дозу |дозировку )?не помню[.!]?", re.I)
_MEDICATION_TOPIC = re.compile(
    rf"\b(?:лекарств\w*|препарат\w*|названи\w*|принима\w*|таблет\w*|доз\w*|мг|{_DRUG_NAMES})\b", re.I)


def _recalled_name(source, held):
    """Return one obsolete answer ID for the preview only. Never change facts."""
    turns = [s for s in source["segments"] if s["kind"] == "utterance"]
    matches = [i for i, t in enumerate(turns) if t["role"] == "doctor"
               and _NAME_QUESTION.fullmatch(t["text"].strip())]
    if len(matches) != 1:
        return None
    start = matches[0]
    if start + 3 >= len(turns):
        return None
    doctor, patient = turns[start:start + 2]
    if patient["role"] != "patient" or not _NAME_UNKNOWN.fullmatch(patient["text"].strip()):
        return None
    # Decline ambiguous references, even if a different speaker has the same role.
    speakers = {"doctor": doctor["speaker_id"], "patient": patient["speaker_id"]}
    if any(not t["role_confirmed"] or speakers.get(t["role"]) != t["speaker_id"] for t in turns):
        return None
    later = [i for i in range(start + 2, len(turns)) if turns[i]["role"] == "doctor"
             and _NAME_FOLLOWUP.fullmatch(turns[i]["text"].strip())]
    if len(later) != 1 or later[0] + 1 >= len(turns):
        return None
    end = later[0] + 1
    reply = turns[end]
    if reply["role"] != "patient" or not _NAME_REPLY.fullmatch(reply["text"].strip()):
        return None
    if (source["id"], reply["id"], digest(reply)) in held:
        return None
    middle = turns[start + 2:end - 1]
    # A separately asked, still unknown dose is not a second drug.
    if (len(middle) == 2 and middle[0]["role"] == "doctor" and middle[1]["role"] == "patient"
            and _SAME_DOSE.fullmatch(middle[0]["text"].strip())
            and _DOSE_UNKNOWN.fullmatch(middle[1]["text"].strip())):
        middle = []
    other = turns[:start] + middle + turns[end + 1:]
    if any(_MEDICATION_TOPIC.search(t["text"]) for t in other):
        return None
    return patient["id"]


def _question(segment):
    text = segment["text"].strip()
    return (segment["role"] == "doctor" and segment["role_confirmed"]
            and text.endswith("?") and text.count("?") == 1
            and not reported_frame(text) and not re.search(r'[«»"“”]|\bспросил[аи]?\b', text, re.I))


def _unknown(text):
    return (_UNCERTAINTY.search(text) and "?" not in text and not reported_frame(text)
            and not _INDIRECT.search(text))


def _citation(source, turn):
    kind = "context" if turn["role"] == "doctor" else "support"
    return cite(source, turn["id"], turn["text"], kind=kind, start=0)


def _pairs(source):
    question = None
    for turn in source["segments"]:
        if turn["kind"] != "utterance":
            continue
        if _question(turn):
            if question and question["text"].strip().casefold() != turn["text"].strip().casefold():
                yield question, None
            question = turn
        elif turn["role"] == "patient" and turn["role_confirmed"]:
            text = turn["text"].strip()
            if not text or _SILENCE.fullmatch(text):
                continue
            if (question and _SLEEP_LENGTH.fullmatch(question["text"].strip())
                    and _room_request(text)):
                continue
            # A short negative, a number or an ambiguous reply all block A.
            yield question, turn
            question = None
        else:
            # A third party or ambiguous speaker breaks the pair.
            yield None, None
            question = None
    if question:
        yield question, None


def unresolved_information(sources, record, active_ids):
    """Project the latest validated source revisions, without mutating the record."""
    groups = {UNANSWERED: [], UNKNOWN: []}
    # A literal match must not bring a removed, superseded or held statement back.
    excluded = [fact for fact in record["facts"] if fact["id"] not in active_ids]
    excluded.extend(c["proposal"] for c in record["clarifications"] if c.get("proposal"))
    held = {(e["source_id"], e["segment_id"], e["segment_sha256"])
            for fact in excluded for e in fact["evidence"] if e["kind"] == "support"}

    protected = {(e["source_id"], e["segment_id"], e["segment_sha256"])
                 for fact in record["facts"] if fact["review_status"] != "PROPOSED"
                 for e in fact["evidence"] if e["kind"] == "support"}
    for source in sources:
        recalled = _recalled_name(source, held)
        previous_unknown = None
        for question, reply in _pairs(source):
            previous, previous_unknown = previous_unknown, None
            if not reply:
                if question:
                    groups[UNANSWERED].append(dict(evidence=[_citation(source, question)]))
                continue
            text = reply["text"].strip()
            uncertain = _unknown(text)
            if not (uncertain or (previous and _RECALLED.match(text))):
                continue
            if (source["id"], reply["id"], digest(reply)) in held:
                continue
            if uncertain:
                if reply["id"] == recalled and (source["id"], reply["id"], digest(reply)) not in protected:
                    continue
                evidence = [_citation(source, question)] if question else []
                evidence.append(_citation(source, reply))
                groups[UNKNOWN].append(dict(evidence=evidence))
                previous_unknown = (question, reply["speaker_id"])
            elif not _UNCERTAINTY.search(text):
                # Only an immediate explicit recall by the same speaker. Never
                # close a different question just because a later answer exists.
                prior, speaker = previous
                if (question and prior and speaker == reply["speaker_id"]
                        and prior["text"] == question["text"]
                        and prior["speaker_id"] == question["speaker_id"]):
                    groups[UNKNOWN].pop()
    return groups


def format_unresolved(groups, source_id, revision):
    """Render just the requested interview, leaving other visits out of the preview."""
    lines = ["Невыясненные сведения"]
    for key, title in ((UNANSWERED, "А. Вопросы врача без ответа"),
                       (UNKNOWN, "Б. Пациент не знает или не помнит")):
        lines.append(title)
        items = []
        for item in groups[key]:
            first = item["evidence"][0]
            if (first["source_id"], first["source_revision"]) == (source_id, revision):
                items.append("• " + " — ".join(e["quote"] for e in item["evidence"]))
        lines.extend(items or ["—"])
    return "\n".join(lines)
