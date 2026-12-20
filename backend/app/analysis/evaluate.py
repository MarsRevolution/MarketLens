"""Reproducible expanding-window ablation for frozen analysis snapshots.

Input CSV columns: date,code,label,market_return,volume_ratio,text_score.
No historical rows are synthesized from today's news or revised market data.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import random
from pathlib import Path


def _sigmoid(x):
    return 1 / (1 + math.exp(-max(-30, min(30, x))))


def _fit(x, y, steps=600, rate=.08, penalty=.02):
    means = [sum(row[j] for row in x) / len(x) for j in range(len(x[0]))]
    scales = [max(1e-8, (sum((row[j]-means[j])**2 for row in x)/len(x))**.5) for j in range(len(means))]
    z = [[(v-means[j])/scales[j] for j,v in enumerate(row)] for row in x]
    weights = [0.0] * (len(means)+1)
    for _ in range(steps):
        gradients = [0.0] * len(weights)
        for row, label in zip(z, y):
            error = _sigmoid(weights[0]+sum(a*b for a,b in zip(weights[1:],row)))-label
            gradients[0] += error
            for j,value in enumerate(row,1): gradients[j] += error*value
        weights = [w-rate*(g/len(y)+(penalty*w if j else 0)) for j,(w,g) in enumerate(zip(weights,gradients))]
    def score(row):
        return weights[0]+sum(weights[j+1]*(row[j]-means[j])/scales[j] for j in range(len(means)))
    return score


def _metrics(y, p):
    brier = sum((a-b)**2 for a,b in zip(y,p))/len(y)
    bins = [[] for _ in range(10)]
    for actual, prob in zip(y,p): bins[min(9,int(prob*10))].append((actual,prob))
    ece = sum(len(b)/len(y)*abs(sum(a for a,_ in b)/len(b)-sum(q for _,q in b)/len(b)) for b in bins if b)
    positives = [q >= .5 for q in p]
    recalls = [sum(pred == bool(c) and actual == c for pred,actual in zip(positives,y))/max(1,sum(actual == c for actual in y)) for c in (0,1)]
    positive = [q for actual,q in zip(y,p) if actual == 1]
    negative = [q for actual,q in zip(y,p) if actual == 0]
    auc = (sum(1 if a>b else .5 if a==b else 0 for a in positive for b in negative)/(len(positive)*len(negative))) if positive and negative else None
    reliability = [{"count":len(b),"mean_probability":round(sum(q for _,q in b)/len(b),6),"observed_rate":round(sum(a for a,_ in b)/len(b),6)} for b in bins if b]
    return {"brier": round(brier,6), "auc": round(auc,6) if auc is not None else None,
            "balanced_accuracy": round(sum(recalls)/2,6), "ece_10_bins": round(ece,6), "reliability_bins":reliability,"n": len(y)}


def evaluate(rows: list[dict]) -> dict:
    rows = sorted(rows, key=lambda row:(row["date"],row["code"]))
    dates = sorted({row["date"] for row in rows})
    folds, offset, daily_diff = [], 0, {}
    while offset+87 <= len(dates):
        train_dates = set(dates[offset:offset+60]); cal_dates = set(dates[offset+61:offset+76]); test_dates = set(dates[offset+77:offset+87])
        train = [r for r in rows if r["date"] in train_dates]
        cal = [r for r in rows if r["date"] in cal_dates]
        test = [r for r in rows if r["date"] in test_dates]
        outputs = {}
        for name, keys in (("frequency", []), ("market", ["market_return","volume_ratio"]), ("fusion", ["market_return","volume_ratio","text_score"])):
            ytrain = [int(r["label"]) for r in train]
            if len(set(ytrain)) < 2 or not cal or not test: continue
            if not keys:
                prevalence = sum(ytrain)/len(ytrain)
                raw = lambda row: math.log(max(1e-6,prevalence)/max(1e-6,1-prevalence))
            else:
                fitted = _fit([[float(r[k] or 0) for k in keys] for r in train], ytrain)
                raw = lambda row: fitted([float(row[k] or 0) for k in keys])
            cal_logits = [raw(r) for r in cal]
            cal_y = [int(r["label"]) for r in cal]
            if len(set(cal_y)) < 2: continue
            calibrator = _fit([[value] for value in cal_logits], cal_y)
            outputs[name] = ( [int(r["label"]) for r in test], [_sigmoid(calibrator([raw(r)])) for r in test])
        if all(name in outputs for name in ("frequency","market","fusion")):
            folds.append({"train_dates":[dates[offset],dates[offset+59]],"calibration_dates":[dates[offset+61],dates[offset+75]],
                          "test_dates":[dates[offset+77],dates[offset+86]],"models":{k:_metrics(*v) for k,v in outputs.items()}})
            truth, market_p = outputs["market"]
            fusion_p = outputs["fusion"][1]
            for row,y,pm,pf in zip(test,truth,market_p,fusion_p):
                daily_diff.setdefault(row["date"], []).append((pf-y)**2-(pm-y)**2)
        offset += 10
    diff_dates = sorted(daily_diff)
    ci = None
    if len(diff_dates) >= 2:
        rng = random.Random(4)
        samples = []
        for _ in range(2000):
            chosen = [rng.choice(diff_dates) for _ in diff_dates]
            values = [value for day in chosen for value in daily_diff[day]]
            samples.append(sum(values)/len(values))
        samples.sort()
        ci = [round(samples[49],6), round(samples[1949],6)]
    sufficient = len(dates) >= 120 and len({r["code"] for r in rows}) >= 30
    passed = sufficient and len(folds) >= 3 and ci is not None and ci[1] < 0 and all(f["models"]["fusion"]["brier"] < f["models"]["market"]["brier"] and f["models"]["fusion"]["brier"] < f["models"]["frequency"]["brier"] and f["models"]["fusion"]["ece_10_bins"] <= .05 for f in folds)
    return {"unique_dates":len(dates),"unique_codes":len({r["code"] for r in rows}),"fold_count":len(folds),"folds":folds,
            "fusion_minus_market_brier_95ci":ci,"eligible_to_show_probability":passed,
            "status":"passed" if passed else "insufficient_or_failed","features":"date/code grouped frozen snapshots only","label":"next observed trading-session close > current close"}


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--input",required=True)
    parser.add_argument("--output",default="prediction-evaluation.json")
    args=parser.parse_args()
    with Path(args.input).open(encoding="utf-8-sig",newline="") as source:
        rows=list(csv.DictReader(source))
    result=evaluate(rows)
    Path(args.output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({"fold_count":result["fold_count"],"status":result["status"],"output":args.output},ensure_ascii=False))


if __name__ == "__main__": main()
