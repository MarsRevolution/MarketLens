"""CLI for JSON dataset collection/import and CSV bundle import."""
import argparse
import csv
import json
from pathlib import Path
from . import history_store, history_import


def main():
    parser=argparse.ArgumentParser()
    sub=parser.add_subparsers(dest="mode",required=True)
    collect=sub.add_parser("collect")
    collect.add_argument("--codes",nargs="+",required=True)
    collect.add_argument("--start",required=True)
    collect.add_argument("--end",required=True)
    imp=sub.add_parser("import")
    imp.add_argument("file",type=Path)
    enrich=sub.add_parser("enrich-announcements")
    enrich.add_argument("dataset_id")
    news=sub.add_parser("enrich-news")
    news.add_argument("dataset_id")
    news.add_argument("--limit",type=int)
    args=parser.parse_args()
    if args.mode=="collect":
        result=history_import.collect(args.codes,args.start,args.end)
    elif args.mode=="enrich-announcements":
        result=history_import.enrich_announcements(args.dataset_id)
    elif args.mode=="enrich-news":
        from . import history_news
        result=history_news.enrich(args.dataset_id,args.limit)
    else:
        data=json.loads(args.file.read_text(encoding="utf-8-sig"))
        # JSON manifest can reference CSVs relative to the manifest.
        if isinstance(data.get("bars_csv"),dict):
            data["bars"]={}
            for code, filename in data["bars_csv"].items():
                with (args.file.parent/filename).open(encoding="utf-8-sig",newline="") as f:
                    data["bars"][code]=[{k:(None if v=="" else v) for k,v in r.items()} for r in csv.DictReader(f)]
        if data.get("texts_csv"):
            with (args.file.parent/data["texts_csv"]).open(encoding="utf-8-sig",newline="") as f:
                data["texts"]=[{**r,"verified_original":r.get("verified_original","").lower()=="true"} for r in csv.DictReader(f)]
        result=history_store.save(data)
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
