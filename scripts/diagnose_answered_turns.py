"""Post-run controls. Never add these observations to the six provider results."""
import json
from collections import Counter

from backend.clinical_semantic_pipeline import process_dialogue
from backend.clinical_unresolved import _room_request
from scripts.evaluate_answered_turns import A, B, EVIDENCE, INPUT
from scripts.evaluate_sleep_partial import archive_inputs

# Additional synthetic turns after the rules were frozen. A = missing hours,
# B = explicit uncertainty. None means a direct answer to the duration question.
PROBES = (
    ("Сколько часов вы обычно спите за ночь?", "Теперь мне трудно уснуть раз в неделю.", A),
    ("Как долго вы спите?", "Сейчас трудно заснуть три раза в неделю.", A),
    ("Сколько часов вы спите ночью?", "Дважды в неделю с трудом засыпаю.", A),
    ("Сколько времени вы спите?", "Сейчас трудно заснуть четыре раза в неделю.", A),
    ("Сколько часов вы обычно спите за ночь?", "Обычно семь часов.", None),
    ("Сколько времени вы спите?", "Сплю шесть часов, но раз в неделю трудно уснуть.", None),
    ("Сколько часов вы спите ночью?", "Не помню.", B),
    ("Как долго вы спите?", "Не знаю.", B),
)


def duration_probes():
    scores = {}
    for enabled in (False, True):
        counts, missed = Counter(), []
        for i, (q, a, expected) in enumerate(PROBES, 1):
            src = dict(id=f"duration-probe-{i}", synthetic=True, revision=1, segments=[
                dict(id="q1", role="doctor", speaker_id="doctor1", text=q),
                dict(id="a1", role="patient", speaker_id="patient1", text=a)])
            view = process_dialogue(src, distinguish_sleep_duration=enabled)["view"]
            groups = view["unresolved_information"]
            for key, short in ((A, "A"), (B, "B")):
                hits = int(expected == key and bool(groups[key]))
                counts[short + "_tp"] += hits
                counts[short + "_fp"] += len(groups[key]) - hits
                counts[short + "_fn"] += int(expected == key) - hits
            if expected == A and not groups[A]:
                missed.append(i)
        scores["candidate" if enabled else "baseline"] = dict(metrics=counts, missed=missed)
    return scores


def patient_requests():
    """Identify A items citing only a patient request, separately from doctor questions."""
    extra = (("sleep-partial-v1", "sleep-partial-2026-12-26"),
             ("sleep-time-review-v1", "sleep-time-review-2026-12-27"),
             ("sleep-improvement-v1", "sleep-improvement-2026-12-28"),
             ("sleep-past-label-v1", "sleep-past-label-2026-12-29"),
             (INPUT.name, EVIDENCE.name))
    findings = []
    for cid, raw, src in archive_inputs(extra):
        turns = {s["id"]: s for s in src["segments"]}
        for gap in raw["gaps"]:
            if gap["status"] != A or len(gap["evidence"]) != 1:
                continue
            ref, = gap["evidence"]
            t = turns[ref["segment_id"]]
            if (t["role"] == "patient" and t.get("role_confirmed", True)
                    and ref["quote"] == t["text"] and _room_request(t["text"])):
                findings.append([cid, t["id"]])
    return findings


if __name__ == "__main__":
    print(json.dumps(dict(duration=duration_probes(), requests=patient_requests()), indent=2))
