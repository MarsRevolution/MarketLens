"""CPU study of cached KiT forecasts, calibration and multimodal LightGBM.

All folds are chronological, with label purging. Historical reconstructed text
is explicitly a sensitivity study. No inference or prediction cache is modified.
"""
import argparse
from collections import defaultdict
from copy import deepcopy
from contextlib import closing
import json
from pathlib import Path
import numpy as np

from . import history_store as hs, replay, signals, experiments, store

ROOT=Path(__file__).resolve().parents[3]


def sigmoid(x):
    return 1/(1+np.exp(-np.clip(x,-30,30)))


def logit(p):
    p=np.clip(p,1e-5,1-1e-5)
    return np.log(p/(1-p))


def calibrate(p,y):
    """Regularized intercept on log odds; preserves ranking."""
    x=logit(np.asarray(p)); y=np.asarray(y)
    b=0.
    for _ in range(40):
        q=sigmoid(x+b)
        step=(np.mean(q-y)+.02*b)/(np.mean(q*(1-q))+.02)
        b-=step
        if abs(step)<1e-8: break
    return float(b)


def logistic(x,y,xt):
    x=np.asarray(x,float); xt=np.asarray(xt,float); y=np.asarray(y)
    # Missing values get training-only means. Explicit indicators in features.
    means=np.array([np.nanmean(v) if np.isfinite(v).any() else 0 for v in x.T])
    x=np.where(np.isfinite(x),x,means); xt=np.where(np.isfinite(xt),xt,means)
    sd=np.maximum(x.std(0),1e-6)
    x=np.column_stack((np.ones(len(x)),np.clip((x-means)/sd,-8,8)))
    xt=np.column_stack((np.ones(len(xt)),np.clip((xt-means)/sd,-8,8)))
    w=np.zeros(x.shape[1]); penalty=np.full(len(w),.1); penalty[0]=0
    for _ in range(600):
        w-=.06*(x.T@(sigmoid(x@w)-y)/len(y)+penalty*w)
    return sigmoid(xt@w)


def market_features(bars,bench,day,k):
    closes=np.array([b["close"] for b in bars],float)
    vols=np.array([b["volume"] for b in bars],float)
    ret=lambda n: float(closes[-1]/closes[-n-1]-1)
    br=[b["close"] for b in bench if b["trade_date"]<=day]
    br1=br[-1]/br[-2]-1 if len(br)>1 else np.nan
    br5=br[-1]/br[-6]-1 if len(br)>5 else np.nan
    turnover=bars[-1].get("turnover")
    return [k["mu"],k["sigma"],k["p_kit"],ret(1),ret(5),ret(20),
            float(np.std(np.diff(np.log(closes[-21:])))),float(closes[-1]/closes[-20:].mean()-1),
            float(vols[-1]/vols[-21:-1].mean()) if vols[-21:-1].mean()>0 else np.nan,
            (bars[-1]["high"]-bars[-1]["low"])/closes[-1],
            float(turnover) if turnover is not None else np.nan,float(turnover is None),
            br1,br5,ret(1)-br1,ret(5)-br5]


def text_features(events,market):
    a=signals.aggregate(events)
    s=a["S"] if a["S"] is not None else 0.
    typed=[sum(e["effective_weight"]*(e["sentiment"] or 0) for e in events if e["type"]==typ)
           for typ in ("earnings","contract","dividend","buyback","reduction","regulation","cost","risk","business")]
    return [s,a["I"],a["D"] or 0,a["positive_share"] or 0,float(a["S"] is None),
            np.log1p(len(events)),np.log1p(sum(e["source"].endswith("_announcement") for e in events)),
            s*market[3],s*market[4],s*(market[8]-1),*typed]


def rows_from_cache(batch,dataset_id,augment=None,use_llm=False,event_mode=None):
    data=hs.read(dataset_id)
    original=hs.read(replay.status(batch)["config"]["dataset_id"])
    for k in ("bars","sessions","codes","start","end"):
        if store.digest(data[k])!=store.digest(original[k]):
            raise ValueError("Dataset market input differs from cached forecasts: "+k)
    bench=data["bars"].get("benchmark",[])
    rows=defaultdict(list)
    memo={}; event_extractor=None
    if event_mode:
        if event_mode=='v43_rules':
            from .extract_v43 import extract_version as raw_extractor
        elif event_mode=='v43_cached':
            from .llm_v43 import preferred_cached as raw_extractor
        else: raise ValueError('Unknown event mode')
        def event_extractor(version,code,name):
            key=(version['version_id'],code,name)
            if key not in memo: memo[key]=raw_extractor(version,code,name)
            return deepcopy(memo[key])
    with closing(hs.db()) as c:
        q=c.execute("""SELECT i.id,i.payload,p.payload,o.payload FROM replay_inputs i
        JOIN replay_predictions p ON p.id=i.id JOIN replay_outcomes o ON o.id=i.id
        WHERE i.batch_id=? ORDER BY i.rowid""",(batch,))
        for sid,inp,pred,obs in q:
            v,p,o=map(json.loads,(inp,pred,obs))
            day=v["anchor_ts"][:10]
            updated=replay.inputs(data,v["code"],day,14,v["device"],use_llm,True,event_mode=event_mode,event_extractor=event_extractor)
            if updated["bars"]!=v["bars"]: raise ValueError("History differs at "+sid)
            events=updated["events"]
            for h in replay.HORIZONS:
                label=o.get(str(h),{})
                if "label" not in label: continue
                hz=p["horizons"][str(h)]; k=hz["kit"]
                m=market_features(v["bars"],bench,day,k)
                t=text_features(events,m)
                row=dict(id=sid,code=v["code"],anchor_ts=v["anchor_ts"],
                    target_ts=label["target_ts"],label=label["label"],market=m,text=t,
                    p0=hz["calculation"]["p0"],raw_kit=k["p_kit"],old_rule=hz["calculation"]["p"],
                    new_rule=signals.fuse(k,signals.aggregate(events),h)["p"],events=len(events))
                if augment is not None:
                    row.update(augment(row,updated,bench,h))
                rows[h].append(row)
    return rows


def evaluate(rows,h,lgb=None):
    days=sorted({r["anchor_ts"][:10] for r in rows})
    pooled=[]; preds=defaultdict(list); folds=[]
    for offset in range(0,len(days)-124,10):
        tr=set(days[:offset+80]); ca=set(days[offset+80:offset+115]); te=set(days[offset+115:offset+125])
        train=[r for r in rows if r["anchor_ts"][:10] in tr and r["target_ts"][:10]<min(ca)]
        cal=[r for r in rows if r["anchor_ts"][:10] in ca and r["target_ts"][:10]<min(te)]
        test=[r for r in rows if r["anchor_ts"][:10] in te]
        if any(len({r["label"] for r in part})<2 for part in (train,cal,test)): continue
        y=[r["label"] for r in train]; yc=[r["label"] for r in cal]
        ps={k:np.array([r[k] for r in test]) for k in ("p0","raw_kit","old_rule","new_rule")}
        ps["frequency"]=np.full(len(test),np.mean(y))
        for k in ("p0","raw_kit","new_rule"):
            ps[k+"_cal"]=sigmoid(logit(ps[k])+calibrate([r[k] for r in cal],yc))
        for key,features in (("market",lambda r:r["market"]),("fusion",lambda r:r["market"]+r["text"])):
            x=[features(r) for r in train]; xt=[features(r) for r in cal+test]
            pred=logistic(x,y,xt)
            ps["logistic_"+key]=sigmoid(logit(pred[len(cal):])+calibrate(pred[:len(cal)],yc))
            if lgb:
                model=lgb.train(dict(objective="binary",metric="binary_logloss",learning_rate=.04,num_leaves=7,
                                     max_depth=3,min_data_in_leaf=20,lambda_l2=5.,verbosity=-1,
                                     num_threads=2,seed=91000,deterministic=True,force_col_wise=True),
                                lgb.Dataset(np.array(x),label=y),num_boost_round=60)
                pred=model.predict(np.array(xt))
                ps["lightgbm_"+key]=sigmoid(logit(pred[len(cal):])+calibrate(pred[:len(cal)],yc))
        folds.append(dict(test=[min(te),max(te)],train=len(train),calibration=len(cal),test_n=len(test)))
        pooled.extend(test)
        for k,p in ps.items(): preds[k].extend(map(float,p))
    metrics={k:experiments.metrics(pooled,p) for k,p in preds.items()} if pooled else {}
    comparisons={}
    for a,b in (("p0_cal","p0"),("logistic_fusion","logistic_market"),("lightgbm_fusion","lightgbm_market")):
        if a not in preds or b not in preds: continue
        diffs=defaultdict(list)
        for r,p,q in zip(pooled,preds[a],preds[b]):
            diffs[r["anchor_ts"][:10]].append((p-r["label"])**2-(q-r["label"])**2)
        comparisons[a+"_minus_"+b]=experiments._paired_ci(diffs,max(5,h))
    return dict(folds=folds,n=len(pooled),labeled=len(rows),text_coverage=sum(r["events"]>0 for r in rows),
                metrics=metrics,paired_brier_ci=comparisons,
                predictions=[{k:r[k] for k in ("id","code","anchor_ts","label")} | {k:p[i] for k,p in preds.items()} for i,r in enumerate(pooled)])


def main():
    p=argparse.ArgumentParser(); p.add_argument("dataset"); p.add_argument("--batch",default="1bd7e4cfdb2986b04f53d819ff0cd184")
    p.add_argument("--require-lightgbm",action="store_true"); a=p.parse_args()
    try: import lightgbm as lgb
    except ImportError:
        if a.require_lightgbm: raise
        lgb=None
    rows=rows_from_cache(a.batch,a.dataset)
    result=dict(dataset=a.dataset,batch=a.batch,lightgbm_available=lgb is not None,
                qualification="Post-hoc development on previously inspected held-out dates; reconstructed text sensitivity only. Current rule extractor; no live LLM calls.",horizons={})
    for h in replay.HORIZONS:
        result["horizons"][str(h)]=evaluate(rows[h],h,lgb)
        print(h,{k:v["brier"] for k,v in result["horizons"][str(h)]["metrics"].items()},flush=True)
    path=ROOT/"docs"/"validation"/f"v41-{a.dataset}-{'lightgbm' if lgb else 'calibration'}.json"
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding="utf-8")
    print(path,flush=True)


if __name__=="__main__": main()
