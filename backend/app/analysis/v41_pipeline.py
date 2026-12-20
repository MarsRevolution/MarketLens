"""Run the text recovery and cached-prediction CPU experiment in one invocation."""
import argparse
import subprocess
import sys

from .history_backfill import backfill


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--dataset",default="9ba46d4828cee3a9a036b86335c40423")
    parser.add_argument("--batch",default="1bd7e4cfdb2986b04f53d819ff0cd184")
    parser.add_argument("--limit",type=int)
    parser.add_argument("--skip-backfill",action="store_true")
    parser.add_argument("--require-lightgbm",action="store_true")
    args=parser.parse_args()
    dataset=args.dataset
    if not args.skip_backfill:
        dataset=backfill(dataset,args.limit)["id"]
    command=[sys.executable,"-u","-m","app.analysis.v41_evaluate",dataset,"--batch",args.batch]
    if args.require_lightgbm:
        command.append("--require-lightgbm")
    subprocess.run(command,check=True)


if __name__=="__main__":
    main()
