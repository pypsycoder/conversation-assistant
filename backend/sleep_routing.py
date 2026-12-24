"""Opt-in routing of redundant sleep rows in synthetic interviews only."""
import re

_PERIOD = r"(?:прошлой (?:весной|зимой|осенью)|прошлым летом|в прошлом году)"
_THEN = re.compile(rf"({_PERIOD}) каждую ночь (?:мне )?было трудно (?:у|за)снуть")
_DENIED = re.compile(r"(?:сейчас|теперь|в настоящее время) жалоб на засыпание нет")
_CURRENT = re.compile(
    r"(?:сейчас|теперь) (?:(?:я )?засыпаю (?:легко|легче)|"
    r"(?:мне )?трудно (?:у|за)снуть (?:раз|два раза|три раза) в неделю)")
_QUESTION = re.compile(
    r"как (?:вы )?засыпаете(?: сейчас| теперь)?\?|"
    r"как часто вам (?:теперь|сейчас) трудно (?:у|за)снуть\?|"
    r"есть ли сейчас жалобы на засыпание\?|что беспокоит при засыпании теперь\?")


def _phrase(text):
    return " ".join(text.casefold().split()).removesuffix(".")


def _meaning(text):
    """No polarity inference from improvement. Keep the specific historical period."""
    phrase = _phrase(text)
    past = _THEN.fullmatch(phrase)
    if past:
        return ("past_nightly", past[1])
    if _DENIED.fullmatch(phrase):
        return ("denied_now",)
    return None


def _targets(turns):
    # A closed grammar allows us to abstain on a correction, another person's
    # story, mixed time frames or a second answer about the same period.
    if len(turns) % 2 or any(t["kind"] != "utterance" or not t["role_confirmed"] for t in turns):
        return {}
    if any(len({s["speaker_id"] for s in turns if s["role"] == role}) != 1
           for role in ("doctor", "patient")) or len({t["speaker_id"] for t in turns}) != 2:
        return {}
    targets, seen = {}, set()
    for q, a in zip(turns[::2], turns[1::2]):
        if q["role"] != "doctor" or a["role"] != "patient":
            return {}
        question, answer = q["text"].casefold(), _phrase(a["text"])
        if question == "сколько вам лет?" and re.fullmatch(r"мне \d{1,3} (?:год|года|лет)", answer):
            continue
        key = _meaning(a["text"])
        if key and key[0] == "past_nightly":
            if question != f"как вы засыпали {key[1]}?":
                return {}
            scope = "past"
        elif _QUESTION.fullmatch(question) and (key or _CURRENT.fullmatch(answer)):
            scope = "now"
        else:
            return {}
        if scope in seen:
            return {}
        seen.add(scope)
        if key:
            targets[a["id"]] = (a["text"], key)
    return targets if "now" in seen else {}


def duplicate_positions(original, draft, source):
    """Return original row ids and draft positions, last first. Do not edit either input."""
    if not source["synthetic"]:
        return []
    targets = _targets(source["segments"])
    result = []
    for sid, (quote, key) in targets.items():
        def unique(rows):
            matches = [(i, row) for i, row in enumerate(rows)
                       if any(e["segment_id"] == sid for e in row["evidence"])]
            if len(matches) == 1:
                i, row = matches[0]
                if (row["evidence"] == [dict(segment_id=sid, quote=quote)]
                        and _meaning(row["text"]) == key):
                    return i
            return None

        # An independently present history row is required both before and
        # after preparation. Never use a copy recovered from complaints.
        raw, ready = original["sections"], draft["sections"]
        i, j = unique(raw["complaints"]), unique(ready["complaints"])
        if (i is not None and j is not None and raw["complaints"][i] == ready["complaints"][j]
                and unique(raw["illness_history"]) is not None
                and unique(ready["illness_history"]) is not None):
            result.append((j, f"complaints:{i}"))
    return sorted(result, reverse=True)
