"""Offline comparison of two frozen backends with the same three Ultra answers."""
import argparse
import json
import runpy
from collections import Counter
from pathlib import Path

from backend.nightly_research import read
from backend.three_sections import provenance_errors

ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "examples/voice-order-v1"
EVIDENCE = ROOT / "reports/evidence/voice-order-2026-12-21"
VARIANTS = ("baseline", "candidate")
VOICE_STATES = {"vo01": "NEGATED", "vo02": "NEGATED", "vo03": "PRESENT"}


def offline_controls():
    """Simulate omissions, mixed evidence and alternate dosage questions without the API."""
    from backend.clinical_draft import prepare_clinical_draft

    def dialogue(*turns):
        return dict(id="synthetic-probe", synthetic=True, segments=[
            dict(id=f"s{i}", role="patient" if i % 2 else "doctor", text=text)
            for i, text in enumerate(turns)])

    def row(source, *indices):
        segments = [source["segments"][i] for i in indices]
        return dict(text=" ".join(s["text"] for s in segments),
                    evidence=[dict(segment_id=s["id"], quote=s["text"]) for s in segments])

    def model():
        return dict(sections=dict(complaints=[], illness_history=[], life_history=[]), gaps=[])

    counts = Counter()
    for voice in ("Я не слышу голосов.", "Голосов не слышу.", "Сейчас голосов я не слышу."):
        src = dialogue("Вы сейчас слышите голоса?", voice,
                       "Как часто трудно заснуть?", "Каждую ночь не могу долго заснуть.")
        for location in ("complaints", "illness_history", None, "combined"):
            raw = model()
            sections = raw["sections"]
            if location == "combined":
                sections["complaints"].append(row(src, 1, 3))
            else:
                sections["complaints"].append(row(src, 3))
                if location:
                    sections[location].append(row(src, 1))
            result = prepare_clinical_draft(raw, src)
            draft = result["draft_result"]["sections"]
            label = "combined" if location == "combined" else "separate"
            counts[label + "_cases"] += 1
            counts[label + "_denial_once_in_history_only"] += int(
                sum(voice in r["text"] for r in draft["illness_history"]) == 1
                and all(voice not in r["text"] for r in draft["complaints"] + draft["life_history"]))
            counts[label + "_frequency_in_complaints"] += int(
                sum(src["segments"][3]["text"] in r["text"] for r in draft["complaints"]) == 1)

    for label, question in (("canonical", "Какую дозу этого препарата вы принимаете?"),
                            ("alternate", "Какая доза у этого препарата?")):
        for dose in ("15 мг вечером.", "37,5 мг утром.", "75 мг на ночь."):
            src = dialogue("Как называется препарат, который вы сейчас принимаете?", "Не помню.",
                           question, dose, "Вспомнили название препарата?", "Я вспомнил, принимаю пароксетин.")
            result = prepare_clinical_draft(model(), src)
            rows = result["draft_result"]["sections"]["illness_history"]
            drugs = [f for f in result["clinical_view"]["active"]
                     if f["concept"] == "medication_use" and f["qualifier"] == "пароксетин"]
            counts[label + "_cases"] += 1
            counts[label + "_dose_text"] += int(any(
                dose.rstrip(".") in r["text"] and dict(segment_id="s3", quote=dose) in r["evidence"]
                for r in rows))
            counts[label + "_drug"] += int(len(drugs) == 1)
            counts[label + "_nonempty_attributes"] += int(any(f["attributes"] for f in drugs))
    return counts


def measure_voice(totals, review, raw, source, gold, hashes):
    from scripts.evaluate_ub_ultra import add_clinical, add_groups
    from scripts.evaluate_unresolved_ultra import A, B

    for key, counts in totals.items():
        output = review["outputs"].get(key)
        if key == "raw":
            value = raw
            groups = {k: [g for g in raw["gaps"] if g["status"] == k] for k in (A, B)}
        else:
            value = output["draft"]
            groups = output["groups"]
            if provenance_errors(value, source):
                raise ValueError(f"Unverified draft for {key}")
            for label, item in (("fresh", output), ("upgraded", output.get("migration"))):
                if item is None:
                    continue
                voices = [f for f in item["active"] if f["concept"] == "voices"]
                counts[label + "_correct_state"] += int(
                    len(voices) == 1 and voices[0]["subject"] == "patient"
                    and voices[0]["state"] == VOICE_STATES[gold["id"]]
                    and voices[0]["time"] == {"scope": "CURRENT", "text": "Сейчас"}
                    and voices[0]["support"] == ["a1", "q1"])
                counts[label + "_open_review"] += sum(
                    ids == ["a1"] and reason == "ambiguous_or_unsupported_statement"
                    for reason, ids in item["questions"])
        add_clinical(counts, value, review["judgments"][key], gold, hashes)
        add_groups(counts, groups, gold)


def replay(variant="candidate", records=None):
    helper = runpy.run_path(str(Path(__file__).with_name("evaluate_medication_continuation.py")))
    result = helper["replay_series"](
        variant, records, corpus=INPUT, evidence=EVIDENCE, views=VARIANTS,
        ids=list(VOICE_STATES), cases=read(INPUT / "manifest.json")["cases"], measure=measure_voice)
    result["offline_probes"] = offline_controls()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=VARIANTS, default="candidate")
    parser.add_argument("--records", type=Path,
                        help="New directory for baseline, same directory for the upgrade")
    args = parser.parse_args()
    print(json.dumps(replay(args.variant, args.records), ensure_ascii=False, indent=2))
