"""One resumable job for the three-arm A/B/C historical comparison.

A = market only, B = market + verified announcements, C = market + announcements
and retrospectively retrieved news. C is sensitivity evidence, not strict PIT.
All arms use identical input bars, seed, path hash, outcomes and held-out dates.
"""
import argparse
from collections import defaultdict
import json

from . import experiments, formal_replay, history_store, replay, replay_evaluate, store


def compare(strict_key, news_key):
    strict = {(s["input"]["code"],s["input"]["anchor_ts"]):s for s in replay.samples(strict_key)}
    news = {(s["input"]["code"],s["input"]["anchor_ts"]):s for s in replay.samples(news_key)}
    matched=[]
    mismatches=[]
    for key in sorted(strict.keys() & news.keys()):
        a,b=strict[key],news[key]
        if (a["prediction"]["path_hash"]!=b["prediction"]["path_hash"] or
            a["prediction"]["model_input_hash"]!=b["prediction"]["model_input_hash"] or a["outcome"]!=b["outcome"]):
            mismatches.append(key)
        else:
            matched.append((key,a,b))
    results={}
    for horizon in replay.HORIZONS:
        h=str(horizon); pairs=[]
        for (code,anchor),a,b in matched:
            outcome=a["outcome"].get(h,{})
            if "label" not in outcome: continue
            ca=a["prediction"]["horizons"][h]["calculation"]
            cb=b["prediction"]["horizons"][h]["calculation"]
            has_news=any(t.get("evidence_quality")=="publisher_body_reconstruction_not_verified_original"
                         or any(s.get("evidence_quality")=="publisher_body_reconstruction_not_verified_original" for s in t.get("sources",[]))
                         for t in b["input"]["events"])
            pairs.append({"id":a["id"],"code":code,"anchor_ts":anchor,**outcome,
                          "A_market":ca["p0"],"B_market_announcement":ca["p"],"C_market_announcement_news":cb["p"],
                          "has_news":has_news})
        # Match the existing 80/35/10 rolling evaluation test windows exactly;
        # derive dates and label support from the common cohort, not one arm.
        dates=sorted({r["anchor_ts"][:10] for r in pairs})
        test_rows=[]; fold_count=0
        for offset in range(0,len(dates)-124,10):
            cal=set(dates[offset+80:offset+115]); test=set(dates[offset+115:offset+125]); train=set(dates[:offset+80])
            tr=[r for r in pairs if r["anchor_ts"][:10] in train and r["target_ts"][:10]<min(cal)]
            cv=[r for r in pairs if r["anchor_ts"][:10] in cal and r["target_ts"][:10]<min(test)]
            te=[r for r in pairs if r["anchor_ts"][:10] in test]
            if any(len({r["label"] for r in subset})<2 for subset in (tr,cv,te)): continue
            test_rows.extend(te); fold_count+=1
        arms=("A_market","B_market_announcement","C_market_announcement_news")
        def metrics(rows):
            return {arm:experiments.metrics(rows,[r[arm] for r in rows]) for arm in arms} if rows else {}
        def interval(rows,new,base):
            by_day=defaultdict(list)
            for r in rows:
                y=r["label"]
                by_day[r["anchor_ts"][:10]].append((r[new]-y)**2-(r[base]-y)**2)
            return experiments._paired_ci(by_day,max(5,horizon))
        news_rows=[r for r in test_rows if r["has_news"]]
        results[h]={"matched_labeled":len(pairs),"fold_count":fold_count,"heldout_count":len(test_rows),
                    "heldout_news_count":len(news_rows),"heldout_models":metrics(test_rows),"heldout_news_models":metrics(news_rows),
                    "paired_brier_C_minus_B_95ci":interval(test_rows,arms[2],arms[1]),
                    "paired_news_subset_C_minus_B_95ci":interval(news_rows,arms[2],arms[1]),
                    "paired_brier_B_minus_A_95ci":interval(test_rows,arms[1],arms[0]),
                    "status":"paired_reconstruction_sensitivity" if fold_count else "insufficient_heldout_folds"}
    return {"strict_batch":strict_key,"news_batch":news_key,"matched_paths":len(matched),"path_mismatches":mismatches,
            "unmatched_strict":len(strict.keys()-news.keys()),"unmatched_news":len(news.keys()-strict.keys()),
            "horizons":results,"qualification":"C uses retrospectively retrieved publisher pages; no claim of verified original historical versions or causal news effect."}


def execute(key):
    s=replay.status(key)
    if s["status"] in ("running","queued"):
        raise SystemExit(f"Batch {key} already active; avoid duplicate GPU jobs")
    if s["status"]!="completed":
        replay.set_status(key,"queued")
        replay.run(key,progress=lambda state:print(f"{key}: {state['completed']}/{state['total']} completed, {len(state['failures'])} failed",flush=True))
    print({k:v for k,v in replay.status(key).items() if k!="config"},flush=True)


def main():
    p=argparse.ArgumentParser(); p.add_argument("strict_dataset"); p.add_argument("news_dataset"); p.add_argument("--run",action="store_true"); a=p.parse_args()
    strict,news=[history_store.read(k) for k in (a.strict_dataset,a.news_dataset)]
    if not strict or not news: raise ValueError("Dataset missing")
    if any(store.digest(strict[k])!=store.digest(news[k]) for k in ("bars","sessions","codes","start","end")):
        raise ValueError("Market datasets differ; paired comparison would be invalid")
    if not any(t.get("reconstructed_available_at") for t in news["texts"]): raise ValueError("No publisher news bodies")
    sk,_=formal_replay.prepare(a.strict_dataset); nk,_=formal_replay.prepare(a.news_dataset,reconstructed_news=True)
    print(f"Strict announcement batch: {sk}; news reconstruction batch: {nk}",flush=True)
    if not a.run: return
    # Finish the expensive paths once in the complete news batch; strict reuses
    # identical path_cache entries and computes its independent text features.
    execute(nk)
    if replay.status(nk)["status"] not in ("completed","completed_with_errors"): return
    execute(sk)
    if replay.status(sk)["status"] not in ("completed","completed_with_errors"): return
    result=compare(sk,nk)
    result["strict_evaluation"]=replay_evaluate.report(sk)
    result["news_evaluation"]=replay_evaluate.report(nk)
    out=formal_replay.ROOT/"docs"/"validation"/f"formal-abc-{nk}.json"
    out.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    print(f"Paired report saved: {out}",flush=True)


if __name__=="__main__": main()
