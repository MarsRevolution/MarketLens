"""Walk-forward diagnostics for immutable daily snapshots. Not part of the forward plan."""
from collections import Counter
import math
import numpy as np
from .ledger import replay,metrics

HORIZON=5
MIN_LABELS=40


def target(rows,i):
    """Reinvest no cash. Exclude corporate actions and gaps, never infer a missing outcome."""
    window=rows[i:i+HORIZON+1]
    if len(window)!=HORIZON+1 or any(r["bar"].get("corporate_action")!="no"
            or not r["bar"].get("volume") for r in window[1:]):
        return None
    return int(window[-1]["bar"]["close"]>window[0]["bar"]["close"])


def fit(xs,ys,x):
    # Ridge-regularized Platt scaling on past logits with nonnegative slope.
    z=np.asarray([*xs,x],dtype=float).clip(1e-5,1-1e-5)
    z=np.log(z/(1-z))
    design=np.column_stack([np.ones(len(xs)),z[:-1]])
    w=np.array([0.,1.])
    penalty=np.diag([3.,3.])
    for _ in range(12):
        p=1/(1+np.exp(-np.clip(design@w,-30,30)))
        grad=design.T@(p-ys)+penalty@(w-[0.,1.])
        hess=design.T@((p*(1-p))[:,None]*design)+penalty
        step=np.linalg.solve(hess,grad)
        w-=step
        w[1]=max(0.,w[1])
        if np.linalg.norm(step)<1e-7:
            break
    return 1/(1+math.exp(-float(np.clip(w[0]+w[1]*z[-1],-30,30))))


def walk(rows):
    past=[]
    out=[]
    for i,r in enumerate(rows):
        j=i-HORIZON
        if j>=0:
            label=target(rows,j)
            if label is not None:
                past.append((rows[j],label))
        train=past[-120:]
        item=dict(date=r["date"],n=len(train),raw=r["p"],calibrated=None,baseline=None)
        if len(train)>=MIN_LABELS:
            y=np.asarray([v for _,v in train],dtype=float)
            item["baseline"]=float(y.mean())
            item["calibrated"]=fit([a["p"] for a,_ in train],y,r["p"])
        out.append(item)
    return out


def evaluate(rows,cfg):
    if not rows or any(r.get("p") is None for r in rows):
        raise ValueError("需要完整的逐日分数")
    path=walk(rows)
    evaluated=[]
    for i,item in enumerate(path):
        y=target(rows,i)
        if item["calibrated"] is not None and y is not None:
            evaluated.append((item,y))
    errors={k:sum((a[k]-y)**2 for a,y in evaluated)/len(evaluated) if evaluated else None
            for k in ("raw","calibrated","baseline")}
    counts=Counter()
    for r in rows:
        if r["p"]<cfg.entry:
            counts["low"]+=1
        elif r["S"] is None:
            counts["missing"]+=1
        elif r["S"]<cfg.sentiment:
            counts["weak"]+=1
        else:
            counts["eligible"]+=1
    result=dict(days=len(rows),tested=len(evaluated),brier=errors,counts=dict(counts),
                distribution=np.quantile([r["p"] for r in rows],[.1,.5,.9]).tolist(),
                last=path[-1],comparisons={},path=path)
    start=next((i for i,v in enumerate(path) if v["calibrated"] is not None),None)
    if start is None or start>=len(rows)-1:
        return result
    result["start"]=rows[start]["date"]
    result["end"]=rows[-1]["date"]
    # Same start, capital, fees, risk management and T+1 execution for every arm.
    # Separate rank policy for skewed scores. Ranks are not probabilities.
    base=cfg.model_copy(update=dict(strategy="B",start=result["start"]))
    calibrated=[]
    relative=[]
    schedule=[]
    for i,(r,v) in enumerate(zip(rows,path)):
        p=v["calibrated"] if v["calibrated"] is not None else r["p"]
        calibrated.append(dict(r,p=p))
        prior=[x["p"] for x in rows[max(0,i-60):i]]
        rank=sum(a<r["p"] for a in prior)/len(prior) if prior else .5
        # A strong negative can force an exit; a milder negative only blocks entry.
        if r["S"] is not None and r["S"]<=-.4:
            rank=0.

        trend=i>=20 and r["bar"]["close"]>rows[i-20]["bar"]["close"]
        allowed=trend and (r["S"] is None or r["S"]>=0)
        schedule.append((base.model_copy(update=dict(strategy="A",entry=.8,exit=.4)),{}))
        relative.append(dict(r,p0=rank if allowed else min(rank,.79)))
    for name,series,plan in [("original",rows,None),("calibrated",calibrated,None),("relative",relative,schedule)]:
        days=replay(series,base,start,schedule=plan)
        m=metrics(days,base.capital)
        result["comparisons"][name]={k:m[k] for k in ("closed","net","drawdown","win_rate","cost_ratio")}
        result["comparisons"][name]["orders"]=[{k:d["execution"][k] for k in ("date","side","quantity","price","signal_date")}
                                               for d in days if d["execution"] and d["execution"]["quantity"]]
    return result
