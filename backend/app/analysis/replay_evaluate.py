"""Historical evaluation separated per horizon; matched same-day permutation subset."""
from collections import defaultdict
import random
from . import replay, experiments, signals
from .evaluate import _fit, _sigmoid


def evaluate(rows, horizon, seed=91000):
    days = sorted({r["anchor_ts"][:10] for r in rows})
    folds=[]
    diffs={"kit":defaultdict(list),"news":defaultdict(list),"market_calibrated":defaultdict(list)}
    heldout_rows=[]
    heldout_predictions=defaultdict(list)
    for offset in range(0,len(days)-124,10):
        cal_days=set(days[offset+80:offset+115]); test_days=set(days[offset+115:offset+125])
        train=[r for r in rows if r["anchor_ts"][:10] in days[:offset+80] and r["target_ts"][:10]<min(cal_days)]
        cal=[r for r in rows if r["anchor_ts"][:10] in cal_days and r["target_ts"][:10]<min(test_days)]
        test=[r for r in rows if r["anchor_ts"][:10] in test_days]
        if any(len({r["label"] for r in part})<2 for part in (train,cal,test)):
            continue
        predictions={"frequency":[sum(r["label"] for r in train)/len(train)]*len(test),
                     "kit":[r["calculation"]["p0"] for r in test],"rule":[r["calculation"]["p"] for r in test]}
        def market_features(r):
            k=r["kit"]
            return [k["mu"],k["sigma"],k["p_kit"]]
        for name,features in (("news",lambda r:experiments.features(r,False)),
                              ("learned",lambda r:experiments.features(r,True)),
                              ("market_calibrated",market_features)):
            fit=_fit([features(r) for r in train],[r["label"] for r in train])
            calfit=_fit([[fit(features(r))] for r in cal],[r["label"] for r in cal])
            predictions[name]=[_sigmoid(calfit([fit(features(r))])) for r in test]
        groups=defaultdict(list)
        for i,r in enumerate(test):
            if r["calculation"]["S"] is not None: groups[r["anchor_ts"][:10]].append(i)
        shuffled={}
        rng=random.Random(seed+offset)
        for indices in groups.values():
            if len(indices)<2: continue
            rng.shuffle(indices)
            for i,j in zip(indices,indices[1:]+indices[:1]):
                if test[i]["code"]!=test[j]["code"]:
                    shuffled[i]=signals.fuse(test[i]["kit"],test[j]["calculation"],horizon)["p"]
        subset=sorted(shuffled)
        news_indices=[i for i,r in enumerate(test) if r["calculation"]["S"] is not None]
        metrics=lambda inds: {k:experiments.metrics([test[i] for i in inds],[p[i] for i in inds]) for k,p in predictions.items()} if inds else {}
        matched=metrics(subset)
        matched_market=matched.pop("market_calibrated",None)
        if subset:
            matched["shuffled_news"]=experiments.metrics([test[i] for i in subset],[shuffled[i] for i in subset])
        for i,r in enumerate(test):
            for base in diffs:
                y=r["label"]
                diffs[base][r["anchor_ts"][:10]].append((predictions["learned"][i]-y)**2-(predictions[base][i]-y)**2)
        heldout_rows.extend(test)
        for name,values in predictions.items():
            heldout_predictions[name].extend(values)
        folds.append({"train_through":max(r["target_ts"] for r in train),"calibration_start":min(cal_days),
                      "calibration_through":max(r["target_ts"] for r in cal),"test_days":[min(test_days),max(test_days)],
                      "models":metrics(list(range(len(test)))),"news_subset":metrics(news_indices),"matched_six_models":matched,
                      "matched_count":len(subset),"matched_market_calibrated":matched_market,
                      "news_coverage":len(news_indices)/len(test),
                      "text_support":{"train":sum(r["calculation"]["S"] is not None for r in train),
                                      "calibration":sum(r["calculation"]["S"] is not None for r in cal),"test":len(news_indices)},
                      "predictions":[{"id":r["id"],"label":r["label"],"estimates":{k:p[i] for k,p in predictions.items()},
                                      "shuffled_news":shuffled.get(i)} for i,r in enumerate(test)]})
    descriptive={}
    if rows:
        descriptive={"kit":experiments.metrics(rows,[r["calculation"]["p0"] for r in rows]),
                     "rule":experiments.metrics(rows,[r["calculation"]["p"] for r in rows]),
                     "news_coverage":sum(r["calculation"]["S"] is not None for r in rows)/len(rows),
                     "median_return_mae":sum(abs(r["kit"]["terminal_returns"]["q50"]-r["actual_return"]) for r in rows)/len(rows),
                     "interval_coverage":sum(r["kit"]["terminal_returns"]["q05"]<=r["actual_return"]<=r["kit"]["terminal_returns"]["q95"] for r in rows)/len(rows)}
    pooled={name:experiments.metrics(heldout_rows,values) for name,values in heldout_predictions.items()}
    return {"horizon":horizon,"sample_count":len(rows),"unique_dates":len(days),"folds":folds,
            "heldout_pooled":pooled,"heldout_count":len(heldout_rows),
            "descriptive_exploratory":descriptive,"paired_brier_ci":{k:experiments._paired_ci(v,max(5,horizon)) for k,v in diffs.items()},
            "status":"rolling_evaluation" if folds else "pending_validation","seed":seed}


def report(key):
    samples=replay.samples(key)
    result={}
    for h in replay.HORIZONS:
        rows=[]
        missing=defaultdict(int)
        for s in samples:
            outcome=s["outcome"].get(str(h),{})
            if "label" not in outcome:
                missing[outcome.get("reason","pending")]+=1
                continue
            value=s["input"]
            rows.append({"id":s["id"],"code":value["code"],"anchor_ts":value["anchor_ts"],
                         **s["prediction"]["horizons"][str(h)],**outcome})
        result[str(h)]={**evaluate(rows,h),"excluded":dict(missing)}
    return {"mode":"historical_replay","batch_id":key,"sample_count":len(samples),"horizons":result}
