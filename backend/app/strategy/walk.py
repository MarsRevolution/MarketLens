"""Exploratory walk-forward comparison on reconstructed predictions."""
import json
from random import Random
from statistics import fmean, median
from .decision import Config
from .snapshot import snapshots, audit
from .broker import Account
from .market_data import unresolved
from .ledger import replay, metrics
from .swarm import poll


def feedback(rows, cfg, previous):
    # Account for each role separately. Never carry a trade across an unpriced action.
    accounts, results, cases = {}, {}, []
    for i, r in enumerate(rows):
        if i == 75:
            accounts.clear()  # The embargo between training and validation cannot be traded through.
        if unresolved(r["bar"]):
            accounts.clear()
            continue
        votes = poll(rows[75 if i>=75 else 0:i+1], 0, {}, 2*(cfg.commission+cfg.transfer+cfg.slip)+cfg.tax)
        for vote in votes["votes"]:
            key = vote["id"]
            book = accounts.setdefault(key, Account(cfg.capital))
            book.settle(r["date"],r["bar"])
            fill = book.execute(r["date"], r["bar"], cfg.model_copy(update=r["bar"].get("fees",{})))
            if fill and fill["quantity"]:
                if fill["side"] == "BUY":
                    book.reference = r["index"]
                    book.evidence = rows[i-1].get("references",rows[i-1]["events"])
                    book.basis = book.cost
                else:
                    excess = fill["pnl"]/book.basis - (r["index"]/book.reference-1)
                    results.setdefault(key, []).append(excess)
                    for event in book.evidence[:1]:
                        cases.append(dict(id=key+":"+r["date"], code=r["code"], label=event["label"],
                                          date=r["date"], pnl=fill["pnl"], evidence=event["id"], reason=fill["reason"]))
            if vote["vote"] == 1 and not book.shares:
                book.order(r["date"], "BUY", vote["position"], key)
            elif vote["vote"] == -1 and book.shares:
                book.order(r["date"], "SELL", 0, key)
    weights = previous.copy()
    for key, values in results.items():
        if len(values) >= 3:
            weights[key] = min(1.5, max(.5, previous.get(key, 1)+max(-.1,min(.1,fmean(values)))))
    return dict(weights=weights, cases=cases)


def interval(a, b):
    rng = Random(91000)
    diff = [x["nav"]/prev["nav"]-y["nav"]/base["nav"] for x,prev,y,base in zip(a[1:],a,b[1:],b)]
    samples = []
    for _ in range(1000):
        draw = []
        while len(draw)<len(diff):
            i = rng.randrange(len(diff)-4)
            draw.extend(diff[i:i+5])
        samples.append(fmean(draw[:len(diff)]))
    samples.sort()
    return [samples[24], samples[974]]


def compare(rows):
    cfg = Config(code=rows[0]["code"])
    plans = {k:{} for k in "ABCDE"}
    folds, weights = [], {}
    for t in range(115, len(rows)-9, 10):
        train, valid = rows[t-115:t-40], rows[t-35:t-5]
        sigmas = [x["sigma"] for x in train if x.get("sigma") is not None]
        if not sigmas:
            return dict(coverage=audit(rows),folds=[],groups={},available=False,valid_folds=0,intervals={},
                        required_sessions=125,actual_sessions=len(rows),reason_code="MISSING_FORECAST",status="训练区间缺少预测")
        target = median(sigmas)
        f = feedback(train+valid, cfg, weights)
        weights = f["weights"]
        # Use only the continuous part after the most recent unpriced corporate action.
        begin = max([t-35]+[i+1 for i in range(t-35,t-5) if unresolved(rows[i]["bar"])])
        candidates = {}
        for entry in (.55,.60,.65):
            if begin < t-5:
                candidates[entry] = replay(rows[:t-5], cfg.model_copy(update={"entry":entry}), begin)[-1]["nav"]
        chosen = max(candidates,key=candidates.get) if candidates else .55
        fold = dict(train=[train[0]["date"],train[-1]["date"]], validation=[valid[0]["date"],valid[-1]["date"]],
                    test=[rows[t]["date"],rows[t+9]["date"]], entry=chosen, weights=weights,
                    settled=len(f["cases"]), target=target, returns={})
        folds.append(fold)
        for k in plans:
            settings = cfg.model_copy(update=dict(strategy=k,entry=chosen))
            info = dict(target=target)
            if k in "DE":
                info["cases"] = f["cases"]
            if k=="E":
                info["weights"] = weights
            for j in range(t,t+10):
                plans[k][j] = settings,info
    result = dict(coverage=audit(rows), folds=folds, groups={}, available=False, valid_folds=0, intervals={}, required_sessions=125,
                  actual_sessions=len(rows), reason_code="INSUFFICIENT_SESSIONS" if len(rows)<125 else "UNRESOLVED_ACTION",
                  status="开发集重建，非独立测试")
    if not folds:
        return result
    last = max(plans["A"])+1
    start = 115
    for t in range(115,last,10):
        if any(unresolved(r["bar"]) for r in rows[t:t+10]):
            start = t+10
    trajectories = {}
    for k, plan in plans.items():
        if start>=last:
            return result
        days = replay(rows[:last],cfg.model_copy(update={"strategy":k}),start,plan)
        trajectories[k] = days
        result["groups"][k] = dict(metrics(days,cfg.capital), start=days[0]["date"],end=days[-1]["date"])
        for i in range(0,len(days),10):
            folds[(i+start-115)//10]["returns"][k] = days[i+9]["nav"]/(days[i-1]["nav"] if i else 1)-1
    result.update(available=True, reason_code=None, valid_folds=(last-start)//10)
    for a,b in zip("BCDE","ABCD"):
        lo,hi = interval(trajectories[a],trajectories[b])
        result["intervals"][a+"-"+b] = dict(daily_mean_95=[lo,hi],
            insufficient=lo<=0<=hi or min(result["groups"][k]["closed"] for k in (a,b))<5)
    return result


if __name__ == "__main__":
    print(json.dumps({code:compare(rows) for code,rows in snapshots().items()}, ensure_ascii=False,indent=2))
