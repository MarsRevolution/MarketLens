from dataclasses import asdict
from statistics import fmean, stdev
from .broker import Account, budget_details
from .risk import cents, drawdown, evaluate
from .decision import decide
from . import evidence
from .snapshot import audit, digest
from .swarm import rulebook, group_interval


def metrics(days, capital):
    orders = [d["execution"] for d in days if d["execution"] and d["execution"]["quantity"]]
    pnls = [o["pnl"] for o in orders if o["pnl"] is not None]
    wins, losses = [v for v in pnls if v > 0], [-v for v in pnls if v < 0]
    nav = [d["nav"] for d in days]
    trough = max(range(len(days)), key=lambda i: days[i]["dd"])
    peak = max(range(trough+1), key=nav.__getitem__)
    dd = days[trough]["dd"]
    recovery = next((i-peak for i in range(trough, len(nav)) if nav[i]>=nav[peak]), None)
    returns = [b/a-1 for a,b in zip(nav,nav[1:])]
    vol = stdev(returns) if len(returns)>1 else 0
    annual = nav[-1]**(252/len(returns))-1 if returns else None
    return dict(net=nav[-1]-1, drawdown=dd, peak=days[peak]["date"], trough=days[trough]["date"],
                recovery=recovery, annual=annual, sharpe=fmean(returns)*252**.5/vol if vol else None,
                calmar=annual/dd if dd else None, closed=len(pnls), open=int(bool(days[-1]["shares"])),
                win_rate=len(wins)/len(pnls) if pnls else None,
                payoff=fmean(wins)/fmean(losses) if wins and losses else None,
                avg_weight=fmean(d["weight"] for d in days), turnover=sum(o["gross"] for o in orders)/capital,
                cost_ratio=sum(o["fee"]+o["slip"] for o in orders)/capital,
                excess_hold=nav[-1]-days[-1]["hold"] if days[-1]["hold"] is not None else None, excess_index=nav[-1]-days[-1]["index"])


def open_session(acct, day, bar, cfg):
    equity = acct.settle(day,bar)
    return equity, acct.execute(day,bar,cfg)


def close_session(acct, rows, cfg, feedback, fill, mark, mark_date):
    row = rows[-1]
    day = row["date"]
    assets = acct.cash+acct.shares*mark+acct.due
    if acct.cash < -.000001 or assets <= 0:
        raise ValueError("账户异常")
    weight = acct.shares*mark/assets
    risk = drawdown(assets,acct.peak_cents or cents(cfg.capital),acct.lock,day)
    acct.peak_cents, acct.lock = risk["peak_cents"], risk["lock"]
    signal = decide(rows,cfg,acct.shares,acct.entry,weight,risk["dd"],feedback,risk=risk)
    if signal["signal"]=="BUY":
        signal["estimate"] = budget_details(mark*(1+cfg.slip),row["bar"].get("lot_size",100),
                                            acct.cash,signal["target_weight"],cfg)
    acct.order(day,signal["signal"],signal["target_weight"],signal["reason"])
    signal.update(shares=acct.shares,entry_price=acct.entry,
                  input_manifest=row.get("evidence_manifest",{}).get("selected_hash"),
                  order_id=(acct.pending or {}).get("order_id"))
    items = evaluate(row,cfg,risk,signal,fill)
    return dict(date=day, nav=assets/cfg.capital, assets=assets, cash=acct.cash, shares=acct.shares,
                market_value=mark*acct.shares, mark_date=mark_date, weight=weight, **risk,
                frozen=acct.shares if acct.bought==day else 0, entry=acct.entry, signal=signal,
                execution=fill, pending=acct.pending, risk_events=items, alerts=[x["message"] for x in items],
                effects=sorted({effect for item in items for effect in item["effects"]}), snapshot=row)


def replay(rows, cfg, start=0, schedule=None, rules=None, free=False, save_book=False):
    acct, hold, equal = [Account(cfg.capital) for _ in range(3)]
    days, mark, mark_date = [], None, None
    locked = None
    archive, entry_events = [], []
    rules = rulebook() if rules is None else rules
    for i in range(start, len(rows)):
        r = rows[i]
        day, bar = r["date"], r["bar"]
        current, feedback = schedule[i] if schedule else (cfg, {"cases":archive})
        feedback = dict(feedback, rules=rules)
        if not r["index"] or (not bar.get("close") and not bar.get("suspended")):
            raise ValueError(day+" 行情或指数缺失，暂停回放")
        costs = {} if free else bar.get("fees", {})
        trading = (locked or current).model_copy(update=costs)
        equity,fill = open_session(acct,day,bar,trading)
        if fill and fill["quantity"]:
            if fill["side"] == "BUY":
                entry_events = rows[i-1].get("references",rows[i-1]["events"])
            elif not schedule:
                for event in entry_events[:1]:
                    archive.append(dict(code=r["code"], date=day, id="case-"+day, pnl=fill["pnl"],
                                        label=event["label"], evidence=event["id"], reason=fill["reason"]))
        if not acct.shares:
            locked = None
        if not bar.get("suspended"):
            mark, mark_date = bar["close"], day
        if not mark:
            raise ValueError("起始日缺少估值")
        benchmarks = []
        for book, target in ((hold, 1), (equal, cfg.cap)):
            book.settle(day,bar)
            benchmarks.append(book.execute(day, bar, trading))
            if not book.shares:
                book.order(day, "BUY", target, "基准建仓")
        result = close_session(acct,rows[:i+1],trading,feedback,fill,mark,mark_date)
        if result["signal"]["signal"]=="BUY":
            locked = current
        def value(book):
            return (book.cash+book.due+book.shares*mark)/cfg.capital if book.shares else None
        days.append(dict(result, equity=equity, hold=value(hold), equal=value(equal),
                         hold_execution=benchmarks[0], equal_execution=benchmarks[1],
                         index=r["index"]/rows[start]["index"]))
        if save_book:
            days[-1]['book'] = asdict(acct)
    return days


def run(rows, cfg, rules=None):
    start = next((i for i,r in enumerate(rows) if r["date"]==cfg.start), None)
    rows = evidence.prepare(rows,cfg)
    if start is None or not rows or rows[-1]["date"] != cfg.end:
        raise ValueError("请选择批次内的交易日")
    coverage = audit(rows[start:])
    if coverage["actions"]:
        raise ValueError("权益数据不完整，请避开 "+", ".join(coverage["actions"]))
    rules = rulebook() if rules is None else rules
    days = replay(rows, cfg, start, rules=rules)
    for d in days:
        crowd = d["signal"]["swarm"]
        if crowd:
            crowd["cap_interval"] = group_interval(crowd, d["snapshot"]["sigma"])
    scenarios = {}
    for name, changes in [("free",dict(slip=0,commission=0,transfer=0,tax=0,minimum=0)), ("double",dict(slip=cfg.slip*2))]:
        scenarios[name] = replay(rows, cfg.model_copy(update=changes), start, rules=rules, free=name=="free")[-1]["nav"]-1
    benchmarks = {"index":dict(available=True,net=days[-1]["index"]-1)}
    for name in ("hold","equal"):
        fills = [d[name+"_execution"] for d in days if d[name+"_execution"]]
        value = days[-1][name]
        benchmarks[name] = dict(available=value is not None, net=value-1 if value is not None else None,
                                reason=None if value else fills[-1]["error"] if fills else "未到次日开盘",
                                entry_date=next((t["date"] for t in fills if t["quantity"]),None))
    orders = [d["execution"] for d in days if d["execution"]]
    stats = dict(buy_signals=sum(d["signal"]["signal"]=="BUY" for d in days),
                 orders=len({t["order_id"] for t in orders+[days[-1]["pending"]] if t}),
                 buys=sum(t["side"]=="BUY" and bool(t["quantity"]) for t in orders),
                 rejected=sum(t["status"]=="拒绝" for t in orders),
                 lot_short=sum(t.get("budget") is not None for t in orders),
                 deferred=sum(t["status"]=="顺延" for t in orders), pending=int(bool(days[-1]["pending"])))
    costs = {k:sum(o.get(k,0) for o in orders) for k in ("commission","tax","transfer","slip")}
    realized = sum(o.get("pnl") or 0 for o in orders)
    costs.update(realized=realized,unrealized=days[-1]["assets"]-cfg.capital-realized)
    first_block = next((dict(day=d["date"],reason=d["execution"]["error"])
                        for d in days if d["execution"] and d["execution"].get("error")),None)
    if not stats["buy_signals"]:
        first_block = dict(day=days[0]["date"],reason=days[0]["signal"]["reason"])
    return dict(benchmark_reason={k:v.get("reason") for k,v in benchmarks.items()},first_block=first_block,
                qualification=evidence.qualification(days),costs=costs,benchmarks=benchmarks,trade_stats=stats,risk_events=[x for d in days for x in d["risk_events"]],
                config=cfg.model_dump(), rules=rules, coverage=coverage, days=days, scenarios=scenarios,
                metrics=metrics(days, cfg.capital), checksum=digest(days), status="completed")
