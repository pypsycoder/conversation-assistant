"""Offline CLI for semantic text extraction and explicit audited record updates."""
import argparse
import json
from pathlib import Path
from backend.validation import loads
from backend.clinical_semantics import ClinicalContractError
from backend.clinical_semantic_pipeline import process_dialogue,attach_to_three_sections
from backend.clinical_record_updates import apply_updates,record_view,SQLiteClinicalRecord,UpdateAuthority

def read(path):
    return loads(Path(path).read_text(encoding="utf-8-sig"))
def unwrap(record):
    return record.get("record",record.get("clinical_record",record))

def main():
    parser=argparse.ArgumentParser(__doc__)
    sub=parser.add_subparsers(dest="command",required=True)
    extract=sub.add_parser("extract")
    extract.add_argument("--source",type=Path,required=True)
    extract.add_argument("--record",type=Path)
    extract.add_argument("--concept",action="append")
    extract.add_argument("--three-sections-result",type=Path)
    extract.add_argument("--show-unresolved",action="store_true",help="Preview unanswered questions and explicit patient uncertainty")
    extract.add_argument("--raw-attachment",action="store_true",help="Strict legacy audit without draft normalization")
    update=sub.add_parser("update")
    update.add_argument("--record",type=Path,required=True)
    update.add_argument("--request",type=Path,required=True)
    update.add_argument("--source",type=Path)
    durable=sub.add_parser("sqlite-update")
    durable.add_argument("--database",type=Path,required=True)
    durable.add_argument("--request",type=Path,required=True)
    durable.add_argument("--source",type=Path)
    for cmd in [extract,update,durable]:
        cmd.add_argument("--output",type=Path,required=True)
        cmd.add_argument("--actor",default="automatic-extractor")
        cmd.add_argument("--clinician",action="store_true")
        cmd.add_argument("--allow-reviewed-changes",action="store_true")
        cmd.add_argument("--allow-remove",action="store_true")
    args=parser.parse_args()
    if (args.allow_reviewed_changes or args.allow_remove) and not args.clinician:
        parser.error("Clinician flags require --clinician and an explicit actor")
    if args.clinician and args.actor=="automatic-extractor":
        parser.error("--clinician requires --actor identifying the trusted local reviewer")
    authority=UpdateAuthority(args.actor,"clinician" if args.clinician else "automatic",
                              args.allow_reviewed_changes,args.allow_remove)
    # Reserve the output first: an existing report never causes a DB mutation.
    with args.output.open("x",encoding="utf-8") as output:
        try:
            if args.command=="extract":
                source=read(args.source);record=unwrap(read(args.record)) if args.record else None
                if args.three_sections_result:
                    from backend.clinical_draft import prepare_clinical_draft
                    prepare=attach_to_three_sections if args.raw_attachment else prepare_clinical_draft
                    value=prepare(read(args.three_sections_result),source,record=record,concepts=args.concept,authority=authority)
                else:value=process_dialogue(source,record=record,concepts=args.concept,authority=authority)
            else:
                request=read(args.request);source=read(args.source) if args.source else None
                if args.command=="sqlite-update":
                    record=SQLiteClinicalRecord(args.database).apply(request,source=source,authority=authority)
                else:record=apply_updates(unwrap(read(args.record)),request,source=source,authority=authority)
                value=dict(record=record,view=record_view(record))
            json.dump(value,output,ensure_ascii=False,indent=2,allow_nan=False)
        except (ClinicalContractError,ValueError,TypeError,KeyError) as error:
            json.dump(dict(error=getattr(error,"code","invalid_input"),message=str(error)),output,ensure_ascii=False)
            return 2
    if args.command=="extract" and args.show_unresolved:
        from backend.clinical_unresolved import format_unresolved
        view=value["clinical_view"] if args.three_sections_result else value["view"]
        revision=source.get("revision",source.get("text_revision",1))
        print(format_unresolved(view["unresolved_information"],source["id"],revision))
    else:
        print(json.dumps(dict(output=str(args.output),status="written"),ensure_ascii=False))
    return 0
if __name__=="__main__":
    raise SystemExit(main())
