"""Opt-in review of model A labels against complete, confirmed synthetic turns."""
import re
from copy import deepcopy

from backend.clinical_unresolved import UNANSWERED, _SLEEP_LENGTH, _room_request
from backend.sleep_routing import _CURRENT, _historical_onset, _phrase

_AGE = re.compile(r"мне (?:[1-9]\d?|1[01]\d|120) (?:год|года|лет)")
_ONSET = re.compile(r"как (?:вы )?засыпаете (?:сейчас|теперь)\?")
_UNKNOWN = re.compile(r"не (?:помню|знаю)(?:, (?:сколько часов (?:обычно )?сплю за ночь|есть ли аллергия на [а-яё-]+))?")


def _confirmed_pairs(source):
    turns = source["segments"]
    if (not source["synthetic"] or len(turns) % 2
            or any(t["kind"] != "utterance" or not t["role_confirmed"] for t in turns)
            or len({t["speaker_id"] for t in turns}) != 2):
        return ()
    for role, group in (("doctor", turns[::2]), ("patient", turns[1::2])):
        if any(t["role"] != role for t in group) or len({t["speaker_id"] for t in group}) != 1:
            return ()
    return zip(turns[::2], turns[1::2])


def classify_turns(source):
    """Fail closed on other speakers, repeated scopes, corrections or mixed replies."""
    seen = set()
    answers = {}
    for q, a in _confirmed_pairs(source):
        question, answer = q["text"].casefold(), _phrase(a["text"])
        historical = _historical_onset(a["text"])
        if question == "сколько вам лет?" and _AGE.fullmatch(answer):
            scope = "age"
        elif historical and question == f"как вы засыпали {historical[1]}?":
            scope = "past"
        elif _ONSET.fullmatch(question) and _CURRENT.fullmatch(answer):
            scope = "current"
        elif _SLEEP_LENGTH.fullmatch(question) and (
                _room_request(a["text"]) or _UNKNOWN.fullmatch(answer) or _CURRENT.fullmatch(answer)):
            # An onset frequency is not an answer about hours slept.
            scope = "duration"
        elif re.fullmatch(r"есть ли аллергия на [а-яё-]+\?", question) and _UNKNOWN.fullmatch(answer):
            scope = "allergy"
        else:
            return {}
        if scope in seen:
            return {}
        seen.add(scope)
        if scope in {"age", "past", "current"}:
            answers[q["id"]] = (q, a, scope)
        elif scope == "duration" and _CURRENT.fullmatch(answer) and "трудно" in answer:
            answers[q["id"]] = (q, a, "frequency_only")
    return answers


def patient_requests(source):
    """Index only standalone interruptions, independent of any later sleep answer."""
    return {a["id"]: (q, a) for q, a in _confirmed_pairs(source)
            if _SLEEP_LENGTH.fullmatch(q["text"]) and _room_request(a["text"])}


def request_review(gap, requests):
    """A doctor question with a misplaced citation must not disappear."""
    if gap["status"] != UNANSWERED or len(gap["evidence"]) != 1:
        return None
    ref, = gap["evidence"]
    match = requests.get(ref["segment_id"])
    if not match:
        return None
    question, reply = match
    if reply["text"] != ref["quote"]:
        return None
    text = reply["text"].casefold()
    topics = {text}
    room = re.search(r"(открыть|закрыть|прикрыть) (окно|дверь)\?$", text)
    if room:
        action, item = room.groups()
        about = "об окне" if item == "окно" else "о двери"
        topics.update({f"{action} {item}", f"просьба {action} {item}",
                       f"запрос пациента {about}", f"просьба пациента {action} {item}"})
    elif "воды" in text:
        topics.update({"запрос воды", "просьба о воде", "просьба дать воды",
                       "запрос пациента о воде", "просьба пациента о воде"})
    if gap["topic"].casefold() not in topics:
        return None
    return dict(code="patient_request_requires_review", topic=gap["topic"],
                original_gap=deepcopy(gap), fact_ids=[],
                evidence=[dict(segment_id=t["id"], quote=t["text"]) for t in match],
                message="Процитирована просьба пациента. Проверьте ответ на вопрос врача отдельно.")


def answer_review(gap, answers):
    if gap["status"] != UNANSWERED or len(gap["evidence"]) != 1:
        return None
    ref, = gap["evidence"]
    match = answers.get(ref["segment_id"])
    if not match:
        return None
    question, answer, scope = match
    if scope == "frequency_only" or ref["quote"] != question["text"]:
        return None
    topic = gap["topic"].casefold()
    if scope == "age":
        if not re.fullmatch(r"(?:вопрос о )?возраст(?:е)?(?: пациента)?|сколько вам лет\?", topic):
            return None
    else:
        if not re.search(r"\b(?:засыпа|засну|усну)", topic):
            return None
        if scope == "current" and re.search(r"прошл|раньше|прежде|\d{4}", topic):
            return None
        if scope == "past" and ("сейчас" in topic or "текущ" in topic
                                or _historical_onset(answer["text"])[1] not in topic):
            return None
    # A model label can be broader than the one question it cites. Preserve
    # it for review, including both verbatim turns, without resolving subtopics.
    return dict(code="answered_turn_requires_review", topic=gap["topic"],
                scope=scope, original_gap=deepcopy(gap), fact_ids=[],
                evidence=[dict(segment_id=t["id"], quote=t["text"]) for t in (question, answer)],
                message="На процитированный вопрос есть ответ. Проверьте остальные детали темы отдельно.")
