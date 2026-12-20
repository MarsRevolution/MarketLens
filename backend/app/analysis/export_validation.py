"""Export auditable observed results from the historical replay database."""
import json
from pathlib import Path
from contextlib import closing
from . import replay, replay_evaluate, history_store, store

def export():
    with closing(history_store.db()) as conn:
        keys=[r["id"] for r in conn.execute("SELECT id FROM batches ORDER BY rowid")]
    jobs=[]
    for key in keys:
        status=replay.status(key)
        samples=[]
        for s in replay.samples(key):
            v,p=s["input"],s["prediction"]
            samples.append({"id":s["id"],"code":v["code"],"anchor_ts":v["anchor_ts"],
                "events":[{k:e.get(k) for k in ("type","sentiment","source","quote","url","published_at","effective_weight")} for e in v["events"]],
                "model":p["model"],"path_hash":p["path_hash"],"input_hash":p["input_hash"],
                "horizons":{h:{k:r["calculation"][k] for k in ("p0","p","news_pp","S","I","D")} for h,r in p["horizons"].items()},
                "outcome":s["outcome"]})
        jobs.append({"status":status,"samples":samples,"metrics":replay_evaluate.report(key)})
    # Deduplicate stock/anchor across overlapping batches and devices.
    # Prefer CUDA when both CPU and CUDA completed the same anchor.
    dedup={}
    for key in keys:
        for sample in replay.samples(key):
            v,p=sample["input"],sample["prediction"]
            key_anchor = (v["code"], v["anchor_ts"])
            old = dedup.get(key_anchor)
            if old is None or old["prediction"]["model"].get("device") != "cuda" or p["model"].get("device") == "cuda":
                dedup[key_anchor] = sample
    exploratory={}
    for h in replay.HORIZONS:
        rows=[]
        for sample in dedup.values():
            o=sample["outcome"].get(str(h),{})
            if "label" not in o: continue
            v,p=sample["input"],sample["prediction"]
            rows.append({"id":sample["id"],"code":v["code"],"anchor_ts":v["anchor_ts"],**p["horizons"][str(h)],**o})
        exploratory[str(h)]=replay_evaluate.evaluate(rows,h)
    value={"datasets":history_store.list_datasets(),"jobs":jobs,"unique_anchors":len(dedup),
           "pooled_exploratory":exploratory,"interpretation":"Exploratory historical reconstruction; not live predictions or evidence of improved accuracy."}
    out=Path(__file__).resolve().parents[3]/"docs"/"validation"/"observed-results.json"
    out.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding="utf-8")
    print(out)
if __name__=="__main__": export()
