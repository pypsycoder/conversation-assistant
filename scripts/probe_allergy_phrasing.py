"""Secondary synthetic omissions. No model replies and no clinical scoring."""
import json

from scripts.evaluate_allergy_unknown import INPUT, pair, read
from scripts.evaluate_unresolved_ultra import B


QUESTION = "Есть ли аллергия на артикаин?"
ANSWER = "Не помню, есть ли аллергия на артикаин."
CASES = (
    ("direct", QUESTION, ANSWER, True),
    ("explicit_subject", "Есть ли у вас аллергия на артикаин?", ANSWER, True),
    ("no_period", QUESTION, ANSWER.rstrip("."), True),
    ("short", QUESTION, "Не помню.", True),
    ("later_age", QUESTION, ANSWER, True),
    ("known", QUESTION, "Аллергия на артикаин есть.", False),
    ("denied", QUESTION, "Аллергии на артикаин нет.", False),
    ("relative", "Есть ли у мамы аллергия на артикаин?",
     "Мама не помнит, есть ли у неё аллергия на артикаин.", False),
    ("clarified", QUESTION, ANSWER, False),
)


def probe():
    outcomes = {}
    for key, question, answer, expected in CASES:
        src = read(INPUT / "alg01.source.json")
        src["id"] = "bounds-" + key
        turns = src["segments"]
        turns[-2]["text"] = question
        turns[-1]["text"] = answer
        if key in ("later_age", "clarified"):
            q, a = (("Сколько вам лет?", "Мне 36 лет.") if key == "later_age" else
                    ("Что можете уточнить про аллергию на артикаин?", "Уточню, аллергии на артикаин нет."))
            turns.extend([dict(turns[0], id="q4", text=q), dict(turns[1], id="a4", text=a)])
        empty = dict(sections=dict(complaints=[], illness_history=[], life_history=[]), gaps=[])
        result = pair(empty, src)
        outcomes[key] = dict(expected=expected, added=bool(result["additions"]),
                             view=bool(result["baseline"]["groups"][B]))
    return outcomes


if __name__ == "__main__":
    print(json.dumps(probe(), ensure_ascii=False, indent=2))
