"""Review opaque gap labels against a bounded answered source context, without new facts."""
import copy
import re
from backend.clinical_semantic_extraction import CATALOG,mentions,semantic_check,ambiguous_family_question,reported_frame

def answered_scope_review(gap,source,active,draft):
    label=gap["topic"].strip().casefold()
    if gap["status"]!="not_discussed" or label in CATALOG or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+)+",label):return None
    if len(gap["evidence"])!=1:return None
    citation=gap["evidence"][0];segments=source["segments"]
    pos=next((i for i,s in enumerate(segments)if s["id"]==citation["segment_id"]),-1)
    if pos<0 or pos+1>=len(segments):return None
    q,a=segments[pos],segments[pos+1]
    if (q["role"]!="doctor" or not q["role_confirmed"] or citation["quote"]!=q["text"]
        or a["role"]!="patient" or not a["role_confirmed"] or ambiguous_family_question(q["text"]) or reported_frame(a["text"])):return None
    concepts=mentions(q["text"])
    if re.search(r"\bнастроени[а-яё]*\b",q["text"],re.I):concepts|={"low_mood","elevated_mood"}
    matched=[]
    past_question=bool(re.search(r"\b(?:раньше|в прошлом|в \d{4} году)\b",q["text"],re.I))
    current_question=bool(re.search(r"\b(?:сейчас|сегодня)\b",q["text"],re.I))
    year=re.search(r"\b\d{4}\b",q["text"])
    for f in active:
        if f["concept"]not in concepts or f["subject"]!="patient" or f["speaker"]!={"id":a["speaker_id"],"role":"patient"}:continue
        if f["source"]["id"]!=source["id"] or f["source"]["revision"]!=source["revision"] or semantic_check(f,source)!="recognized":continue
        if past_question and f["temporal"]["scope"]=="CURRENT":continue
        if current_question and f["temporal"]["scope"]=="PAST":continue
        if year and f["temporal"]["text"] and year[0]not in f["temporal"]["text"]:continue
        if f["qualifier"] and not re.search(r"\b"+re.escape(f["qualifier"])+r"\b",q["text"],re.I):continue
        if any(e["kind"]=="support" and e["segment_id"]==a["id"] and e["quote"]==a["text"]for e in f["evidence"]):matched.append(f["id"])
    functional=(bool(re.search(r"работ|чтен",q["text"],re.I))
        and bool(re.match(r"^В эти периоды (?:работаю|читаю|сокращаю)\b",a["text"],re.I))
        and any(row["text"]==a["text"] and any(e["segment_id"]==a["id"] and e["quote"]==a["text"]for e in row["evidence"])for rows in draft["sections"].values()for row in rows))
    if not matched and not functional:return None
    return dict(code="answered_gap_scope_requires_review",topic=gap["topic"],original_gap=copy.deepcopy(gap),fact_ids=matched,
        message="The cited question has a bounded source answer; review the opaque label scope instead of asserting that it was not discussed",
        evidence=[dict(segment_id=q["id"],quote=q["text"]),dict(segment_id=a["id"],quote=a["text"])])
