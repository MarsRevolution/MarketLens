"""Prepare archived real evidence validation and run selected real KiT anchors."""
import argparse,json
from pathlib import Path
from app.providers import market_bars
from . import history_archive, history_store, kit_adapter, replay

def prepare(nine=False, device=None):
    device = device or kit_adapter.default_device()
    path=Path(__file__).resolve().parents[3]/"docs"/"validation"/"verified-evidence.json"
    raw=json.loads(path.read_text(encoding="utf-8-sig"))
    evidence=[{**r,"seen_at":raw["verified_at"]} for r in raw["evidence"]]
    result=history_archive.archived_dataset(["600519","300750"],"2026-08-17","2026-12-16",
        raw["actions"],evidence,raw["additional_sessions"])
    print("dataset",result["id"],flush=True)
    config={"dataset_id":result["id"],"stride":1,"limit_per_stock":10,"lookback":14,"device":device,"seed":91000,"use_llm":False}
    if nine:
        # Exploratory, predeclared by news availability and data coverage, never future return.
        pairs=[["600519",d] for d in ("2026-08-17","2026-10-22","2026-11-02","2026-11-12","2026-12-16")]
        pairs += [["300750",d] for d in ("2026-08-17","2026-10-22","2026-11-02","2026-11-12")]
        key=replay.create({**config,"anchor_pairs":pairs})
        print("nine-case batch",key,flush=True)
        return [key]
    jobs=[]
    for code,dates in [("600519",["2026-12-16"]),("600519",["2026-11-02"]),("300750",["2026-10-22"])]:
        key=replay.create({**config,"codes":[code],"anchor_dates":dates})
        data=history_store.read(result["id"])
        value=replay.inputs(data,code,dates[0],device=device)
        print("job",key,code,dates,[(e["type"],e["sentiment"],e["quote"]) for e in value["events"]],flush=True)
        jobs.append(key)
    return jobs

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--run",action="store_true")
    parser.add_argument("--nine",action="store_true",help="Prepare nine exploratory anchors in a single batch")
    parser.add_argument("--device", choices=("cuda", "cpu", "auto"), default=kit_adapter.default_device())
    args=parser.parse_args()
    for job in prepare(args.nine, args.device):
        if args.run:
            if replay.status(job)["status"] != "completed":
                replay.set_status(job,"queued"); replay.run(job)
            print(json.dumps(replay.status(job),ensure_ascii=False),flush=True)
