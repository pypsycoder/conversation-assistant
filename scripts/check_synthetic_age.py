"""Offline language check for newly authored synthetic age answers. Never edit input."""
import argparse
import re
from pathlib import Path

from backend.research_preflight import prepare_cases


def age_form(age):
    if 11 <= age % 100 <= 14:
        return "лет"
    if age % 10 == 1:
        return "год"
    return "года" if 2 <= age % 10 <= 4 else "лет"


def issues(cases):
    for case, source in cases:
        for turn in source["segments"]:
            if turn["role"] != "patient":
                continue
            match = re.fullmatch(r"мне\s+([0-9]{1,3})\s+(год|года|лет)[.!]?", turn["text"].strip(), re.I)
            if match:
                expected = age_form(int(match[1]))
                if match[2].casefold() != expected:
                    yield case["id"], turn["id"], expected


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", type=Path, required=True)
    parser.add_argument("--split", choices=("diagnostic", "validation"), default="validation")
    args = parser.parse_args()
    cases, _ = prepare_cases(args.corpus, args.split)
    errors = list(issues(cases))
    for cid, sid, word in errors:
        print(f"{cid}/{sid} — проверьте форму «{word}»")
    print(f"Проверено диалогов — {len(cases)}. Замечаний — {len(errors)}.")
    raise SystemExit(int(bool(errors)))
