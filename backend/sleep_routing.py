"""Opt-in routing of redundant sleep rows in synthetic interviews only."""
import re
from itertools import permutations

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


# Closed clauses only. The period, symptom and recurrence may trade places,
# but each must occur once, and no modifiers or other claims can remain.
_FREQUENCIES = {
    "каждую ночь": "nightly", "еженощно": "nightly",
    "раз в неделю": "weekly_1", "один раз в неделю": "weekly_1", "1 раз в неделю": "weekly_1",
    "два раза в неделю": "weekly_2", "дважды в неделю": "weekly_2", "2 раза в неделю": "weekly_2",
    "три раза в неделю": "weekly_3", "трижды в неделю": "weekly_3", "3 раза в неделю": "weekly_3",
}
_CLAUSES = (
    rf"(?P<period>{_PERIOD})",
    r"(?P<frequency>" + "|".join(map(re.escape, _FREQUENCIES)) + ")",
    r"(?:(?:мне )?было трудно (?:уснуть|заснуть|засыпать)|"
    r"(?:я )?с трудом засыпал[а]?|засыпание было затруднено|"
    r"(?:(?:были|возникали|отмечались) )?трудности (?:с засыпанием|засыпания))",
)


def _orders(*clauses):
    return tuple(re.compile(r"(?: |: |, | [—–-] )".join(order)) for order in permutations(clauses))


_PAST_ORDERS = _orders(*_CLAUSES)
# A separate grammar is intentional. A missing frequency can never stand
# for a wildcard in the source, the history, or a conflicting complaint.
_SHORT_ORDERS = _orders(_CLAUSES[0], _CLAUSES[2])


def _past_without_frequency(text, key):
    if key[0] != "past_sleep_onset":
        return False
    phrase = _phrase(text)
    return any(m["period"] == key[1] for pattern in _SHORT_ORDERS
               if (m := pattern.fullmatch(phrase)))


def _historical_onset(text):
    phrase = _phrase(text)
    for pattern in _PAST_ORDERS:
        match = pattern.fullmatch(phrase)
        if match:
            return ("past_sleep_onset", match["period"], _FREQUENCIES[match["frequency"]])
    return None


def _labelled_past_duplicate(text, key):
    """Only the complaint may carry an extra label. Keep the exact period mandatory."""
    if key[0] != "past_sleep_onset":
        return False
    phrase = _phrase(text)
    match = re.fullmatch(r"(трудности (?:с засыпанием|засыпания)) в прошлом: (.+)", phrase)
    if not match:
        return False
    # Parse the full claim, never the shorter form without a frequency.
    return _historical_onset(f"{match[1]} {match[2]}") == key


def _meaning(text):
    """No polarity inference from improvement. Keep the specific historical period."""
    phrase = _phrase(text)
    past = _THEN.fullmatch(phrase)
    if past:
        return ("past_nightly", past[1])
    if _DENIED.fullmatch(phrase):
        return ("denied_now",)
    return None


_EASE = re.compile(r"(?:сейчас|теперь) (?:(?:я )?засыпаю|засыпает) (легко|легче)")


def _ease(text):
    """Distinguish ease from relative improvement. Neither implies a denial."""
    match = _EASE.fullmatch(_phrase(text))
    return ("current_ease", match[1]) if match else None


def _targets(turns, *, paraphrases=False, improvement=False):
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
        if paraphrases:
            key = _historical_onset(a["text"]) or key
        if key and key[0] in ("past_nightly", "past_sleep_onset"):
            if question != f"как вы засыпали {key[1]}?":
                return {}
            scope = "past"
        elif _QUESTION.fullmatch(question) and (key or _CURRENT.fullmatch(answer)):
            scope = "now"
            # _CURRENT admits only first-person answers about the patient.
            # Do not infer ease from a frequency question or a denial.
            if (improvement and _CURRENT.fullmatch(answer)
                    and re.fullmatch(r"как (?:вы )?засыпаете(?: сейчас| теперь)?\?", question)):
                key = _ease(a["text"])
        else:
            return {}
        if scope in seen:
            return {}
        seen.add(scope)
        if key:
            targets[a["id"]] = (a["text"], key)
    return targets if "now" in seen else {}


_PRESENT_ONSET = re.compile(
    r"(?:(?:сейчас|теперь|в настоящее время) )?"
    r"(?:трудности (?:с засыпанием|засыпания)|(?:мне )?трудно (?:уснуть|заснуть|засыпать))"
    r"(?: " + _CLAUSES[1] + r")?")


def annotate_sleep_time(warnings, draft, source):
    """Refine a draft warning in place. Do not alter the complaint or its review status."""
    if source.get("synthetic") is not True:
        return
    turns = source["segments"]
    # Reuse the closed interview grammar. It rules out extra sleep answers,
    # mixed periods, correction turns, family questions and uncertain speakers.
    targets = _targets(turns, paraphrases=True)
    if not targets:
        return
    for turn in turns:
        answer = _phrase(turn["text"])
        if turn["role"] == "patient" and _CURRENT.fullmatch(answer) and "трудно" in answer:
            return

    by_row = {w["row_id"]: w for w in warnings if w["code"] == "unverified_complaint_semantics"}
    for index, row in enumerate(draft["sections"]["complaints"]):
        warning = by_row.get(f"complaints:{index}")
        if warning is None or len(row["evidence"]) != 1:
            continue
        evidence, = row["evidence"]
        target = targets.get(evidence["segment_id"])
        if not target:
            continue
        quote, key = target
        if key[0] != "past_sleep_onset" or evidence["quote"] != quote:
            continue
        match = _PRESENT_ONSET.fullmatch(_phrase(row["text"]))
        if not match or (match["frequency"] and _FREQUENCIES[match["frequency"]] != key[2]):
            continue
        warning["time_review"] = dict(
            code="past_only_sleep_evidence", segment_id=evidence["segment_id"],
            period=key[1], quote=quote,
            message="Цитата относится к прошлому. Проверьте, есть ли эта жалоба сейчас.")


def duplicate_positions(original, draft, source, *, paraphrases=False, partial_complaint=False,
                        improvement=False, past_label=False):
    """Return original row ids and draft positions, last first. Do not edit either input."""
    if not source["synthetic"]:
        return []
    targets = _targets(source["segments"])
    if paraphrases:
        # Keep denial handling identical to the earlier experiment. A new
        # past formulation cannot authorize removal of a different answer.
        for sid, target in _targets(source["segments"], paraphrases=True).items():
            if target[1][0] == "past_sleep_onset":
                targets[sid] = target
    if improvement:
        for sid, target in _targets(source["segments"], paraphrases=True, improvement=True).items():
            if target[1][0] == "current_ease":
                targets[sid] = target
    result = []
    for sid, (quote, key) in targets.items():
        meaning = {"past_sleep_onset": _historical_onset, "current_ease": _ease}.get(key[0], _meaning)

        def unique(rows, *, complaint=False):
            matches = [(i, row) for i, row in enumerate(rows)
                       if any(e["segment_id"] == sid for e in row["evidence"])]
            if len(matches) == 1:
                i, row = matches[0]
                gendered = re.search(r"\bзасыпала?\b", _phrase(row["text"]))
                if gendered and gendered.group() not in _phrase(quote).split():
                    return None
                if row["evidence"] != [dict(segment_id=sid, quote=quote)]:
                    return None
                if meaning(row["text"]) == key:
                    return i
                if complaint and past_label and _labelled_past_duplicate(row["text"], key):
                    return i
                if complaint and partial_complaint and _past_without_frequency(row["text"], key):
                    return i
            return None

        # An independently present history row is required both before and
        # after preparation. Never use a copy recovered from complaints.
        raw, ready = original["sections"], draft["sections"]
        i = unique(raw["complaints"], complaint=True)
        j = unique(ready["complaints"], complaint=True)
        if (i is not None and j is not None and raw["complaints"][i] == ready["complaints"][j]
                and unique(raw["illness_history"]) is not None
                and unique(ready["illness_history"]) is not None):
            result.append((j, f"complaints:{i}"))
    return sorted(result, reverse=True)
