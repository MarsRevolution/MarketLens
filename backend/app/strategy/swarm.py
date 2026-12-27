"""Deterministic blind votes. All windows target the same five-session horizon."""
from math import log
from statistics import fmean, median
from random import Random

import json
from pathlib import Path
from .retrieval import search


def rulebook():
    return json.loads(Path(__file__).with_name("rules.json").read_text(encoding="utf-8"))


def aggregate(votes, sigma, target):
    valid = [v for v in votes if v["weight"] > 0]
    total = sum(v["weight"] for v in valid)
    ratios = [sum(v["weight"] for v in valid if v["vote"] == k)/(total or 1) for k in (1, 0, -1)]
    buy, hold, sell = ratios
    mu, polar = buy-sell, 4*buy*sell
    entropy = -sum(p*log(p) for p in ratios if p)/log(3)
    groups = len({v["group"] for v in valid})
    ok = len(valid) >= 24 and groups >= 4
    weights = sorted(v["position"] for v in valid)
    cut = len(weights)//10
    trimmed = fmean(weights[cut:len(weights)-cut]) if weights else 0
    cap = max(0, mu)*(1-.5*polar)*(1-.3*entropy)*min(1, target/sigma) if sigma and sigma > 0 else 0
    return dict(valid=len(valid), groups=groups, ok=ok, buy=buy, hold=hold, sell=sell,
                mu=mu, polar=polar, entropy=entropy, cap=min(cap, trimmed), votes=votes)


def poll(history, dd, reputation, cost, target=None):
    r = history[-1]
    votes = []
    def cast(group, score, threshold, basis, refs=None):
        role = f"{group}/{n}日/{'谨慎' if cautious else '常规'}"
        bound = threshold*(1.5 if cautious else 1)
        vote = None if score is None else int(score > bound)-int(score < -bound)
        conf = 0 if score is None else min(1, .5+abs(score)/(4*bound))
        votes.append(dict(id=role, group=group, vote=vote, confidence=conf,
                          weight=conf*reputation.get(role, 1), position=(.4 if cautious else .7) if vote == 1 else 0,
                          basis=basis if conf else "缺少可核验输入", score=score, threshold=bound, refs=refs or []))

    for n in (3, 5, 20):
        window = history[-n:]
        good = len(window) == n and all(x["bar"].get("close") and x["index"] for x in window)
        if good:
            change = r["bar"]["close"]/window[0]["bar"]["close"]-1
            excess = change-(r["index"]/window[0]["index"]-1)
            volume = fmean(x["bar"].get("volume") or 0 for x in window)
        events = {e["id"]: e for x in window for e in x.get("references",x["events"])
                  if e["verified"] and e["subject"] == r["name"] and e["available_at"][:10] >= window[0]["date"]}
        sentiment = [x["S"]*(1-x["D"])*(x["I"] or 0) for x in window if x["S"] is not None and x["D"] is not None]
        paths = [x for x in window if x.get("median") is not None]
        sigmas = [x["sigma"] for x in window if x["sigma"]]
        for cautious in (False, True):
            trend = change if good and volume and (change < 0 or (r["bar"].get("volume") or 0) >= volume) else (0 if good and volume else None)
            cast("量价", trend, .01, "区间涨幅，量能低于均量时不追涨")
            cast("相对强弱", excess if good else None, .01, "同期超额收益")
            cast("KiT", fmean(x["median"]+min(0, x["tail"]+.06) for x in paths) if paths else None,
                 max(.001, cost), "路径中位收益，扣除左尾超限部分")
            cast("公告", fmean(e["sentiment"] for e in events.values()) if events else None,
                 .2, "已核实主体的事件方向", list(events))
            cast("情绪", fmean(sentiment) if sentiment else None, .1, "按强度与分歧折减的情感")
            cast("风险", -max(dd, fmean(sigmas)) if sigmas else None, .03 if cautious else .08, "回撤与预测波动较大值")
    past = [x["sigma"] for x in history[:-1] if x["sigma"] and x["sigma"] > 0]
    result = aggregate(votes, r["sigma"], target or (median(past) if past else 0))
    result["target_sigma"] = target or (median(past) if past else 0)
    return result


def group_interval(crowd, sigma):
    """Sensitivity of the cap to reweighting entire role groups."""
    groups = {}
    for vote in crowd["votes"]:
        groups.setdefault(vote["group"], []).append(vote)
    rng = Random(91000)
    caps = []
    for _ in range(100):
        sample = rng.choices(list(groups.values()), k=len(groups))
        s = aggregate([v for g in sample for v in g], sigma, crowd["target_sigma"])
        caps.append(s["cap"] if s["mu"]>=.25 and s["polar"]<=.5 else 0)
    caps.sort()
    return [caps[2], caps[97]]


def review(r, cases, rules, history=None):
    result = search(history or [r], cases, rules)
    ranked = result.pop("items")
    facts = [x["document"] for x in ranked if x["kind"] in ("新闻","公告")]
    active = [x["document"] for x in ranked if x["kind"]=="制度" and
              (not x["document"].get("label") or any(
                  e["label"]==x["document"]["label"] and e.get("verified")
                  and e["subject"]==r["name"] and e["sentiment"]<0 for e in facts))]
    risk = [e for e in facts if e.get("verified") and e["subject"]==r["name"] and e["sentiment"]<0]
    labels = {e["label"] for e in facts[:5]}
    past = [x["document"] for x in ranked if x["kind"]=="案例" and x["document"]["label"] in labels][:1]
    cap, reason = 1, "证据通过"
    if active:
        cap, reason = 0, "禁买规则 " + active[0]["id"]
    elif not facts:
        cap, reason = 0, "缺少可引用事件"
    elif risk:
        cap, reason = .2, "已核实负面事件限仓"
    elif past and past[0]["pnl"] < 0:
        cap, reason = .3, "相似已结算亏损案例限仓"
    # A hard veto and its supporting evidence must survive top-k truncation.
    ids = [x["id"] for x in active+risk[:1]+past+facts[:1]]
    ids += [x["id"] for x in ranked if x["kind"]!="制度"]
    refs = list(dict.fromkeys(ids))[:5]
    indexed = {x["id"]:x for x in ranked}
    evidence = [indexed[key] for key in refs]
    return dict(cap=cap,reason=reason,refs=refs,rules=active,cases=past,
                retrieval=dict(result,hits=evidence))
