"""Synthetic-only restoration of a bounded explicitly repeated symptom."""
import copy
import re
from backend.three_sections import provenance_errors
from backend.complaint_quote_repair import sentence_text

SYMPTOMS = {
    "болит голова": "Головная боль",
    "болит горло": "Боль в горле",
    "болит живот": "Боль в животе",
    "тошнит": "Тошнота",
    "дрожат руки": "Дрожь рук",
}
PATIENT_PAIR = re.compile(
    r"(?P<present>Сейчас сильно (?P<symptom>болит голова|болит горло|болит живот|тошнит|дрожат руки)\.) "
    r"(?P<recurrence>Такое повторяется (?P<frequency>каждый вечер|каждое утро|каждую ночь|каждый день)\.)"
    r"(?: (?P<unknown>Не знаю, когда это началось\.))?",
    re.IGNORECASE,
)
UNKNOWN_ROWS = re.compile(
    r"(?:не знает, когда (?:это )?началось|время начала неизвестно|начало неизвестно)",
    re.IGNORECASE,
)

def repair_symptom_frequency(result, source):
    """Insert a recurrence-only history row; never delete or rewrite any existing row."""
    if source.get("synthetic") is not True:
        raise ValueError("Only explicitly synthetic dialogues are supported")
    index = {s["id"]: s for s in source["segments"]}
    if len(index) != len(source["segments"]) or provenance_errors(result, source):
        raise ValueError("Input citations must pass provenance validation")
    edited = copy.deepcopy(result)
    patients = [s for s in source["segments"] if s["role"] == "patient"]
    if len(patients) != 1:
        return edited, [], [dict(reason="not_one_patient_utterance")]
    segment = patients[0]
    match = PATIENT_PAIR.fullmatch(segment["text"])
    if match is None:
        return edited, [], [dict(reason="not_exact_current_and_recurrence_pair")]
    history = edited["sections"]["illness_history"]
    # Any existing history beyond an exact unknown-onset row means abstain:
    # no inference about whether a paraphrase is a duplicate or adds a new fact.
    if history:
        if (len(history) != 1 or not match["unknown"]
                or not UNKNOWN_ROWS.fullmatch(sentence_text(history[0]["text"]))
                or history[0]["evidence"] != [dict(segment_id=segment["id"], quote=match["unknown"])]):
            return edited, [], [dict(reason="history_not_empty_or_exact_unknown_onset")]
    canonical = dict(
        text=SYMPTOMS[match["symptom"].casefold()] + " повторяется " + match["frequency"].casefold() + ".",
        evidence=[dict(segment_id=segment["id"], quote=match["present"]),
                  dict(segment_id=segment["id"], quote=match["recurrence"])],
    )
    history.append(canonical)
    changes = [dict(action="insert", history_index=len(history)-1, original=None, replacement=copy.deepcopy(canonical))]
    if provenance_errors(edited, source):
        raise RuntimeError("Edited citations failed provenance validation")
    return edited, changes, []
