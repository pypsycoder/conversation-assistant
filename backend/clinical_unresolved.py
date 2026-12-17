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

    for source in sources:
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
