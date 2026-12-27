"""Paired comparisons and sensitivity tests using frozen daily inputs only."""
from statistics import fmean, median
import numpy as np
from ..analysis import signals
from . import evidence
from .decision import Config
from .ledger import metrics, replay
from .snapshot import digest

COMMON = ("code","batch","start","end","capital","strict_limits","commission","minimum","tax","transfer","slip")
BLOCKS = (5,10,20)
SEED = 91000


def compare(left,right):
    a,b = left["config"],right["config"]
    diff = {k:[a.get(k),b.get(k)] for k in sorted(set(a)|set(b)) if a.get(k)!=b.get(k)}
    blocked = [k for k in COMMON if k in diff]
    for k in ("engine_version","data_hash","model_version","rules"):
        if left.get(k) is None or left.get(k)!=right.get(k):
            blocked.append(k)
    old,new = ({d["date"]:d for d in r["days"]} for r in (left,right))
    overlap = sorted(old.keys() & new.keys())
    if list(old)!=list(new):
        blocked.append("calendar")
    result = dict(comparable=not blocked,blocked_by=blocked,overlap=overlap,differences=diff,changes=[])
    if blocked:
        return result
    def ticket(d):
        s,o = d["signal"],d["execution"] or {}
        return dict(signal=s["signal"],reason=s["reason"],target=s["target_weight"],
                    pending=(d.get("pending") or {}).get("order_id"),fee=o.get("fee"),
                    order_id=o.get("order_id"),status=o.get("status"),quantity=o.get("quantity"),
                    price=o.get("price"),error=o.get("error"))
    for day in overlap:
        l,r = ticket(old[day]),ticket(new[day])
        if l!=r:
            filled = [bool(x["quantity"]) for x in (l,r)]
            kind = ("新增成交" if filled[1] else "消失成交") if filled[0]!=filled[1] else "成交变化" if filled[0] else "决策变化"
            result["changes"].append(dict(date=day,left=l,right=r,kind=kind))
    result["delta"] = {k:right["metrics"][k]-left["metrics"][k] for k in ("net","drawdown","closed","avg_weight","cost_ratio")}
    return result


def interval(diff):
    # Paired date blocks, resampled on the same calendar across stocks.
    n = len(diff)
    samples = {}
    for block in BLOCKS:
        if n<block*2:
            continue
        rng = np.random.default_rng(SEED)
        starts = rng.integers(0,n-block+1,(1000,(n+block-1)//block))
        idx = (starts[:,:,None]+np.arange(block)).reshape(1000,-1)[:,:n]
        samples[str(block)] = np.quantile(np.asarray(diff)[idx].mean(axis=1),[.025,.975]).tolist()
    return dict(n=n,mean=fmean(diff) if n else None,intervals=samples)


def original(row):
    rejected = iter(row.get("excluded_events",[]))
    active = iter(row["events"])
    events = [next(active if e["accepted"] else rejected) for e in row["evidence_manifest"]["events"]]
    return dict(row,events=events,**row.get("original_scores",{}))


def recompute(r,events):
    if not r.get("forecast"):
        return dict(r,p=r["p0"],S=None,events=[])
    calc = signals.fuse(r["forecast"],signals.aggregate(events),5)
    return dict(r,events=events,**{k:calc[k] for k in ("p","S","I","D")})


def evaluate(run):
    cfg = Config(**run["config"])
    if cfg.strategy not in "AB" or not run.get("manifest_hash") or run.get("model")=="price2025":
        raise ValueError("请使用当前版本含文本的 A/B 运行")
    raw = [original(d["snapshot"]) for d in run["days"]]
    if any(not x.get("forecast") or x.get("p0") is None for x in raw):
        raise ValueError("区间内缺少完整的五日预测输入")
    rows = [evidence.select(r,cfg.visibility_mode) for r in raw]
    def reduced(row,i):
        events = row["events"]
        if not events:
            return row
        if i=="delay":
            prior = {e["version_id"] for e in previous["events"]} if previous else set()
            return recompute(row,[e for e in events if e["version_id"] in prior])
        top = max(range(len(events)),key=lambda n:events[n]["effective_weight"])
        return recompute(row,events[:top]+events[top+1:])
    delay = []
    previous = None
    for row in rows:
        delay.append(reduced(row,"delay"))
        previous = row
    designs = {
        "A":(rows,"A"),"B":(rows,"B"),
        "archived":([evidence.select(r,cfg.visibility_mode,"archived") for r in raw],"B"),
        "direction":([dict(r,p0=r["p"]) for r in rows],"A"),
        "sentiment":([dict(r,p=r["p0"]) for r in rows],"B"),
        "drop_top":([reduced(r,"top") for r in rows],"B"),"delay":(delay,"B")
    }
    results,paths = {},{}
    for name,(series,arm) in designs.items():
        days = replay(series,cfg.model_copy(update={"strategy":arm}))
        m = metrics(days,cfg.capital)
        results[name] = {k:m[k] for k in ("net","drawdown","closed","win_rate","avg_weight","turnover","cost_ratio","open")}
        paths[name] = [d["nav"] for d in days]
        if name=="B":
            paths["equal"] = [d["equal"] for d in days]
    daily = {}
    for k in ("A","equal"):
        daily[k] = [b/a-y/x if x and y else None for a,b,x,y in zip(paths["B"],paths["B"][1:],paths[k],paths[k][1:])]
    return dict(groups=results,daily=daily,dates=[x["date"] for x in rows],code=cfg.code,
                equal_entry=next((x["date"] for x,v in zip(rows,paths["equal"]) if v),None),
                double_slip=replay(rows,cfg.model_copy(update={"strategy":"B","slip":cfg.slip*2}))[-1]["nav"]-1)


def report(runs):
    first = runs[0]["config"]
    pool = [r["config"]["code"] for r in runs]
    if len(set(pool))!=len(pool) or any(any(r["config"].get(k)!=first[k] for k in first if k not in ("code","strategy"))
                                     or r["engine_version"]!=runs[0]["engine_version"] for r in runs):
        raise ValueError("每股仅选一份运行，批次、区间、规则、成本和仓位须相同")
    samples = [evaluate(r) for r in runs]
    if any(s["dates"]!=samples[0]["dates"] for s in samples):
        raise ValueError("交易日历不同，请按同窗重新回测")
    protocol = dict(runs=[r["run_id"] for r in runs],manifests=[r["manifest_hash"] for r in runs],
                    config=first,seed=SEED,blocks=BLOCKS,resamples=1000,primary="B-equal",increment="B-A",
                    role=evidence.EXTRACTOR,universe=pool,training_cutoff=None,classification="开发集重建 · 未经独立留出验证")
    pairs = {}
    for arm in ("equal","A"):
        diffs = [s["daily"][arm] for s in samples]
        common = [fmean(row) for row in zip(*diffs) if None not in row]
        eligible = bool(common) and (arm=="A" or all(s["equal_entry"] for s in samples))
        pairs[arm] = dict(interval(common if eligible else []),comparable=eligible,
                          missing=len(diffs[0])-len(common))
    for s in samples:
        del s["daily"],s["dates"]
    nets = [s["groups"]["B"]["net"] for s in samples]
    return dict(protocol=protocol,protocol_hash=digest(protocol),samples=samples,pairs=pairs,
                median_net=median(nets),positive=sum(x>0 for x in nets),
                largest_move=pool[max(range(len(pool)),key=lambda i:abs(nets[i]))])
