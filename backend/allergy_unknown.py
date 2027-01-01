"""Opt-in repair of a missing draft B label in synthetic interviews only."""
import re

from backend.answered_turns import _confirmed_pairs
from backend.clinical_unresolved import UNKNOWN, _room_request, _SLEEP_LENGTH


def _separate_topic(gap, turns):
    """Abstain on broad, unanchored or potentially overlapping labels."""
    if len(gap["evidence"]) != 1:
        return False
    ref, = gap["evidence"]
    turn = turns.get(ref["segment_id"])
    if not turn or ref["quote"] != turn["text"]:
        return False
    topic = gap["topic"].casefold()
    if turn["role"] == "doctor" and _SLEEP_LENGTH.fullmatch(turn["text"]):
        return topic in {"продолжительность сна", "продолжительность ночного сна",
                         "длительность сна", "количество часов сна", turn["text"].casefold()}
    if turn["role"] == "patient" and _room_request(turn["text"]):
        return topic == turn["text"].casefold() or (
            "воды" in turn["text"].casefold() and topic in {"потребность в воде", "запрос воды", "просьба о воде"})
    return False


def missing_allergy_gap(src, analysis, active, original, draft):
    """Require agreement of exact final turns, active state, B view and life history."""
    record = analysis["record"]
    if (record["sources"] != [src] or record["pending_fact_ids"] or record["clarifications"]
            or len([f for f in record["facts"] if f["domain"] == "allergy"]) != 1):
        return None
    pairs = list(_confirmed_pairs(src))
    if not pairs:
        return None
    q, a = pairs[-1]
    matches = [f for f in active if f["concept"] == "drug_allergy" and f["subject"] == "patient"
               and f["state"] == "UNKNOWN" and f["qualifier"]]
    if len(matches) != 1:
        return None
    fact, = matches
    name = fact["qualifier"].casefold()
    question = f"есть ли аллергия на {name}"
    if (q["text"].casefold() != question + "?"
            or a["text"].casefold() not in {f"не знаю, {question}.", f"не помню, {question}."}):
        return None
    earlier = src["segments"][:-2]
    if any(re.search(r"аллерг|реакци|" + re.escape(name), t["text"], re.I) for t in earlier):
        return None
    index = {t["id"]: t for t in earlier}
    if not all(_separate_topic(g, index) for g in original["gaps"]):
        return None
    refs = [dict(segment_id=t["id"], quote=t["text"]) for t in (a, q)]
    evidence = fact["evidence"]
    if [dict(segment_id=e["segment_id"], quote=e["quote"]) for e in evidence] != refs:
        return None
    unknown = analysis["view"]["unresolved_information"][UNKNOWN]
    if not any(item["evidence"] == evidence[::-1] for item in unknown):
        return None
    if not any(row["text"] == a["text"] and row["evidence"] == refs
               for row in draft["sections"]["life_history"]):
        return None
    return dict(status=UNKNOWN, topic=f"Аллергия на {name}", evidence=refs), fact["id"]
