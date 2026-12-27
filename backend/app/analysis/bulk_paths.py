"""Precompute only missing KiT paths, loading weights once per worker."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from contextlib import closing
from . import replay, store, history_store as hs, kit_adapter as kit
from app.providers import live


def features(value):
    inputs = {k:value[k] for k in ("code","anchor_ts","anchor_close","device")}
    inputs["bars"] = [{k:r[k] for k in ("trade_date","bar_end","open","high","low","close","volume")} for r in value["bars"]]
    inputs["input_hash"] = store.digest(inputs)
    return inputs


def runtime():
    home = Path(os.getenv("KIT_HOME",kit.CACHE/"kit-upstream"))
    python = os.getenv("KIT_PYTHON",str(kit.CACHE/"kit-env"/("Scripts/python.exe" if os.name=="nt" else "bin/python")))
    weights = os.getenv("KIT_WEIGHTS",str(home/"ckpt"/"step_market_284M.pt"))
    return home,python,weights


def automatic():
    option=os.getenv("FREE_FEED_KIT","auto")
    if option!="auto":
        return option=="1"
    home,python,weights=runtime()
    return Path(python).is_file() and Path(weights).is_file() and home.is_dir()


def warm(dataset_id, device="cuda", seed=91000, start=None, codes=None, progress=None):
    data = hs.read(dataset_id)
    with closing(hs.db()) as db:
        existing = {r[0] for r in db.execute("SELECT id FROM path_cache")}
    pending = {}
    daily = dict(data,texts=[])
    for code in codes or data["codes"]:
        for day in data["sessions"]:
            if not (start or data["start"]) <= day <= data["end"]:
                continue
            inputs = features(replay.inputs(daily,code,day,device=device,allow_mixed=True))
            key = store.digest([inputs["input_hash"],seed,kit.MODEL_VERSION])
            if key not in existing:
                pending[key] = inputs
    print("Missing paths:",len(pending),flush=True)
    if not pending:
        return
    home,python,weights = runtime()
    kit.CACHE.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=kit.CACHE) as tmp:
        src,dst = Path(tmp)/"in",Path(tmp)/"out"
        src.mkdir()
        dst.mkdir()
        for key,x in pending.items():
            (src/(key+".json")).write_text(store.encode(dict(x,seed=seed,symbol=x["code"]+"."+live._exchange(x["code"]))),encoding="utf8")
        cmd = [python,str(kit.ROOT/"backend/kit_worker.py"),str(home),weights,str(src),str(dst)]
        with subprocess.Popen(cmd,stdout=subprocess.PIPE,text=True) as worker:
            count = 0
            try:
                for line in worker.stdout:
                    key = line.strip().removesuffix(".json")
                    if key not in pending:
                        continue
                    out = json.loads((dst/(key+".json")).read_text(encoding="utf8"))
                    kit.validate(pending[key],out,seed)
                    if out["model_version"] != kit.MODEL_VERSION or (device!="auto" and out["device"]!=device):
                        raise ValueError("Model version or device changed")
                    replay.put("path_cache",key,out)
                    count += 1
                    if progress:
                        progress(count,len(pending))
                    if count==1 or count%10==0:
                        print("Cached",count,"/",len(pending),flush=True)
                if worker.wait() or count!=len(pending):
                    raise RuntimeError("Incomplete KiT batch; retry to resume")
            finally:
                if worker.poll() is None:
                    worker.terminate()
