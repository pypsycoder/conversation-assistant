"""Opt-in synthetic check for one explicit nightly complaint and an adjacent denial."""
import re
from typing import NamedTuple

from backend.clinical_semantic_extraction import short_answer_allowed
from backend.clinical_semantics import source_ref

_FREQUENCY = r"каждую ночь"
_SLEEP = r"(?:(?:мне )?трудно (?:за|у)снуть|(?:я )?не могу (?:долго )?(?:за|у)снуть)"
_NIGHT = re.compile(rf"(?:{_FREQUENCY} {_SLEEP}|{_SLEEP} {_FREQUENCY})[.!]?", re.I)
_QUESTION = re.compile(
    r"(?:как (?:вы )?засыпаете|как часто (?:вам )?трудно заснуть|что беспокоит ночью)\?", re.I)
_TOPIC = re.compile(r"\b(?:сон|сн[аеу]|сном|сплю|спать|спи\w*|засып\w*|засну\w*|усну\w*|бессон\w*|просып\w*)\b", re.I)
_REVISION = re.compile(r"\b(?:ошиб\w*|исправ\w*|поправ\w*|перепут\w*|уточн\w*|неправильно|больше нет)\b", re.I)


class SleepPlan(NamedTuple):
    row_id: str
    sleep: dict
    denial_id: str | None


def mentions_sleep(row, sid):
    return any(e["segment_id"] == sid for e in row["evidence"]) or bool(_TOPIC.search(row["text"]))


def _pair(row, turns, answer, active, record, source, held):
    """Match two entire statements, in either order. Never split a paraphrase."""
    if len(turns) != 2 or turns.count(answer) != 1:
        return None
    other = turns[1] if turns[0] == answer else turns[0]
    pos = source["segments"].index(other)
    if pos == 0 or other["speaker_id"] != answer["speaker_id"]:
        return None
    doctor = source["segments"][pos - 1]
    if (doctor["role"] != "doctor" or not doctor["role_confirmed"] or doctor["kind"] != "utterance"
            or not short_answer_allowed(doctor["text"], "voices")
            or not re.search(r"\bслышите\b", doctor["text"], re.I)
            or re.search(r"\b(?:раньше|прошлом|году)\b", doctor["text"], re.I)):
        return None
    if row["text"] not in (answer["text"] + " " + other["text"], other["text"] + " " + answer["text"]):
        return None
    valid = {f["id"] for f in active}
    removed = set(record["removed_fact_ids"])
    ref = source_ref(source)
    matches = [f for f in record["facts"]
               if f["source"] == ref and f["subject"] == "patient" and f["concept"] == "voices"
               and f["speaker"] and f["speaker"]["id"] == answer["speaker_id"]
               and f["state"] == "NEGATED" and f["temporal"]["scope"] == "CURRENT"
               and any(e["kind"] == "support" and e["segment_id"] == other["id"]
                       and e["quote"] == other["text"] for e in f["evidence"])]
    if len(matches) != 1:
        return None
    fid = matches[0]["id"]
    # Recover only the independent sleep citation when the denial was removed.
    # No held or superseded statement may be used as a fallback.
    if fid in removed:
        return fid if {key for _, key in held.get(other["id"], [])} == {fid} else None
    return fid if fid in valid and other["id"] not in held else None


_COMPLETE = re.compile(
    r"(?:в настоящее время )?(?:(?:каждую ночь )?(?:мне )?трудно (?:за|у)снуть"
    r"|трудности (?:с засыпанием|засыпания)(?: отмечаются)?)(?: каждую ночь)?[.!]?", re.I)
_DURATION = re.compile(r"как давно (?:вам )?трудно (?:за|у)снуть\?", re.I)
_UNKNOWN = re.compile(r"(?:не помню|не знаю)[.!]?", re.I)


def _complete_statement(text):
    return text.casefold().count("каждую ночь") == 1 and _COMPLETE.fullmatch(text) is not None


def _already_covered(raw, turns, pos, row, held):
    """Do not add an experimental review for two complete, separately cited rows."""
    answer = turns[pos]
    sid = answer["id"]
    if (len(row["evidence"]) != 1 or not _complete_statement(answer["text"])
            or not _complete_statement(row["text"])):
        return False
    history = [r for r in raw["sections"]["illness_history"] if mentions_sleep(r, sid)]
    same = [r for r in history if r["evidence"] == row["evidence"] and _complete_statement(r["text"])]
    if len(same) != 1:
        return False
    # Only the simple, adjacent duration question may introduce another sleep
    # reference. Never suppress the review for corrections, ambiguous speakers,
    # other periods, conflicting statements or partial citations.
    allowed = {pos - 1, pos}
    if pos + 2 < len(turns):
        follow, reply = turns[pos + 1:pos + 3]
        if (_DURATION.fullmatch(follow["text"]) and follow["role"] == "doctor"
                and follow["speaker_id"] == turns[pos - 1]["speaker_id"]
                and reply["role"] == "patient" and _UNKNOWN.fullmatch(reply["text"])
                and follow["id"] not in held and reply["id"] not in held):
            allowed.update((pos + 1, pos + 2))
    if any(not t["role_confirmed"] or t["kind"] != "utterance"
           or (i not in allowed and _TOPIC.search(t["text"])) for i, t in enumerate(turns)):
        return False
    return all(r is same[0] or (
        pos + 2 in allowed and r["evidence"] == [
            dict(segment_id=turns[pos + 2]["id"], quote=turns[pos + 2]["text"])]
        and r["text"].casefold().startswith("не помнит" if "помню" in turns[pos + 2]["text"].casefold()
                                             else "не знает")
        and re.fullmatch(r"не (?:помнит|знает), как давно трудно (?:за|у)снуть[.!]?",
                         r["text"], re.I)
    ) for r in history)


def plan_sleep_course(raw, source, active, record, held, *, skip_covered=False):
    """Return a literal sleep row or a review request. Do not edit stored facts."""
    if not source["synthetic"]:
        return None, []
    turns = source["segments"]
    index = {t["id"]: t for t in turns}
    rows = raw["sections"]["complaints"]
    candidates = [(i, row) for i, row in enumerate(rows)
                  if any(_NIGHT.fullmatch(index[e["segment_id"]]["text"]) for e in row["evidence"])]
    if not candidates:
        return None, []
    reviews = [dict(code="sleep_scope_requires_review", row_id=f"complaints:{i}",
                    evidence=row["evidence"]) for i, row in candidates]
    if len(candidates) != 1:
        return None, reviews
    i, row = candidates[0]
    parts = [index[e["segment_id"]] for e in row["evidence"]]
    if any(t["role"] != "patient" or not t["role_confirmed"] or t["kind"] != "utterance"
           or e["quote"] != t["text"] for e, t in zip(row["evidence"], parts)):
        return None, reviews
    answer = next(t for t in parts if _NIGHT.fullmatch(t["text"]))
    sid = answer["id"]
    pos = turns.index(answer)
    if pos == 0 or sid in held:
        return None, reviews
    question = turns[pos - 1]
    if (question["role"] != "doctor" or not question["role_confirmed"]
            or question["kind"] != "utterance" or not _QUESTION.fullmatch(question["text"])):
        return None, reviews
    if (any(t["role"] != "doctor" and t["speaker_id"] != answer["speaker_id"] for t in turns)
            or any(_REVISION.search(t["text"]) for t in turns[pos + 1:])
            or any(j != i and mentions_sleep(r, sid) for j, r in enumerate(rows))
            or any(mentions_sleep(r, sid) for r in raw["sections"]["life_history"])):
        return None, reviews
    if skip_covered and any(re.search(r"\bспал(?:и|а)?\b", t["text"], re.I) for t in turns):
        return None, reviews
    if skip_covered and _already_covered(raw, turns, pos, row, held):
        return None, []
    if any(t not in (question, answer) and _TOPIC.search(t["text"]) for t in turns):
        return None, reviews
    denial = None
    if len(parts) == 1:
        if not _NIGHT.fullmatch(row["text"]):
            return None, reviews
    else:
        denial = _pair(row, parts, answer, active, record, source, held)
        if not denial:
            return None, reviews
    literal = dict(text=answer["text"], evidence=[dict(segment_id=sid, quote=answer["text"])])
    return SleepPlan(f"complaints:{i}", literal, denial), []
