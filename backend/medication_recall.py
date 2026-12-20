"""One bounded source match shared by extraction and preview."""
import re
from typing import NamedTuple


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
    rf"(?:(?:я )?вспомнил(?:а)?, |(?=сейчас ))"
    rf"(?P<time>сейчас )?принимаю (?P<drug>{_DRUG_NAMES})[.!]?", re.I)
_SAME_DOSE = re.compile(
    r"какую дозу этого (?:лекарства|препарата) вы принимаете\?", re.I)
_DOSE_UNKNOWN = re.compile(r"(?:дозу |дозировку )?не помню[.!]?", re.I)
_LITERAL_DOSE = re.compile(
    r"\d+(?:[.,]\d+)?\s*(?:мг|мкг)(?: (?:утром|вечером|один раз в день|дважды в день))?[.!]?", re.I)
_MEDICATION_TOPIC = re.compile(
    rf"\b(?:лекарств\w*|препарат\w*|названи\w*|принима\w*|таблет\w*|доз\w*|мг|{_DRUG_NAMES})\b", re.I)


class Recall(NamedTuple):
    question: dict
    initial: dict
    followup: dict
    reply: dict
    drug: str
    time: str | None
    dose: tuple[dict, dict] | None


def medication_recall(source):
    """Match only a direct, delayed answer about a single current medicine."""
    turns = source["segments"]
    if any(t["kind"] != "utterance" for t in turns):
        return None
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
    match = _NAME_REPLY.fullmatch(reply["text"].strip())
    if reply["role"] != "patient" or not match:
        return None
    middle = turns[start + 2:end - 1]
    # Only an unambiguous answer to a separate question about THIS medicine.
    dose = None
    if (len(middle) == 2 and middle[0]["role"] == "doctor" and middle[1]["role"] == "patient"
            and _SAME_DOSE.fullmatch(middle[0]["text"].strip())
            and (_DOSE_UNKNOWN.fullmatch(middle[1]["text"].strip())
                 or _LITERAL_DOSE.fullmatch(middle[1]["text"].strip()))):
        dose = (middle[0], middle[1])
        middle = []
    other = turns[:start] + middle + turns[end + 1:]
    if any(_MEDICATION_TOPIC.search(t["text"]) for t in other):
        return None
    return Recall(doctor, patient, turns[end - 1], reply, match["drug"],
                  match["time"].strip() if match["time"] else None, dose)


def active_recall(source, active):
    """Do not close the old unknown if the later report is withheld or removed."""
    match = medication_recall(source)
    if not match:
        return None
    for fact in active:
        if (fact["source"]["id"] == source["id"] and fact["subject"] == "patient"
                and fact["concept"] == "medication_use" and fact["state"] == "PRESENT"
                and fact["temporal"]["scope"] == "CURRENT" and fact["qualifier"] == match.drug
                and any(e["kind"] == "support" and e["segment_id"] == match.reply["id"]
                        and e["quote"] == match.reply["text"].strip() for e in fact["evidence"])):
            return match
    return None


def linked_rows(recall, rows):
    """Split only rows completely covered by the verified name and dose turns."""
    names = (recall.question, recall.initial, recall.followup, recall.reply)
    turns = names + (recall.dose or ())
    allowed = {t["id"] for t in turns}
    answers = {t["id"] for t in turns if t["role"] == "patient"}
    positions = []
    cited = set()
    for i, row in enumerate(rows):
        ids = {e["segment_id"] for e in row["evidence"]}
        if not ids & answers:
            continue
        if not ids <= allowed:
            # E.g. a symptom in the same model row. Do not copy the initial
            # unknown again or overwrite any part of an unrelated assertion.
            return [], []
        positions.append(i)
        cited.update(ids)
    if recall.reply["id"] not in cited:
        return [], []

    def render(text, evidence):
        return dict(text=text, evidence=[dict(segment_id=t["id"], quote=t["text"]) for t in evidence])

    combined = render(
        "Сначала на вопрос «" + recall.question["text"] + "» пациент ответил «"
        + recall.initial["text"].rstrip(".!") + "». Затем уточнил «"
        + recall.reply["text"].rstrip(".!") + "».", names)
    rendered = [combined]
    if recall.dose:
        question, answer = recall.dose
        # The dose is separately evidenced, never a new attribute inferred
        # from a drug name. Short replies retain the exact question.
        if re.fullmatch(r"доз(?:у|ировку) не помню[.!]?", answer["text"].strip(), re.I):
            rendered.append(render(answer["text"], [answer]))
        else:
            rendered.append(render(
                "На вопрос «" + question["text"] + "» пациент ответил «"
                + answer["text"].rstrip(".!") + "».", recall.dose))
    return positions, rendered
