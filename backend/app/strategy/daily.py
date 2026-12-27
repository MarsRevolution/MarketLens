from dataclasses import asdict
from datetime import time
from app.analysis import anchor
from app.analysis.align import FREEZE
from app.providers import intel,market_bars
from . import phases
from .broker import Account
from .decision import Config
from .ledger import open_session, close_session, metrics


SOURCES = ("东方财富新闻","东方财富公告","巨潮资讯公告")


def observe(code,previous,now):
    pending = [s for s in SOURCES if previous.get(s,{}).get("state","FAILED")=="FAILED"]
    try:
        result = intel.fetch(code,20,only=pending)
    except Exception as exc:
        result = dict(errors=[type(exc).__name__])
    errors = result.get("errors",[])
    stamp = market_bars.clock()
    late = stamp.date()==now.date() and stamp.time()>=time(14,59)
    sources = dict(previous)
    for name in pending:
        failed = [e for e in errors if "未取得正文" not in e and (name in e or not any(s in e for s in SOURCES))]
        count = result.get("counts",{}).get(name,0 if result.get("fetched")==0 else None)
        state = "FAILED" if failed or late else "EMPTY" if count==0 else "OK"
        sources[name] = dict(state=state,count=count,stamp=stamp.isoformat(),version=1,
                             error="来源请求失败" if failed else "超出窗口" if late else None,
                             partial=name==SOURCES[0] and any("未取得正文" in e for e in errors))
    return dict(day=now.date().isoformat(),sources=sources,late=late,
                failed=any(s["state"]=="FAILED" for s in sources.values()))


def archive(code,day,opening):
    from .forward import quote
    series = anchor.observe(code)
    bar = series["rows"][-1]
    if not bar["is_closed"] or bar["trade_date"]!=day or bar.get("observed_at")!=series["fetched_at"]:
        raise ValueError("收盘行情未闭合或已过期")
    op = opening["bar"]
    if (abs(bar["open"]-op["open"])>.001 or not op["lower"]<=bar["low"]<=bar["close"]<=bar["high"]<=op["upper"]
            or not bar["volume"]):
        raise ValueError("收盘价量与开盘快照冲突")
    index = quote("000300",day,True)
    if market_bars.clock()>=anchor.boundary(day,FREEZE):
        raise ValueError("超出归档窗口")
    return dict(day=day,index=index,version=series.get("version"),bar=bar,stamp=series["fetched_at"])


def settle(plan,code,day,opening,observed,archived,closed,configs):
    from .forward import frozen
    row = frozen(code,day,opening["bar"],archived["index"])
    if (row["date"]!=day or row["code"]!=code or not row["index"] or not row["bar"]["volume"] or
            any(row["bar"][k]!=archived["bar"][k] for k in anchor.FIELDS)):
        raise ValueError("冻结行情与归档不一致")
    row["news_gap"] = not observed
    if row.get("mode")=="reconstructed" or not row.get("strict",True):
        raise ValueError("禁止使用重建输入结算")
    rows = [x["row"] for x in closed]+[row]
    results = {}
    for k,cfg in configs.items():
        opened = opening["results"][k]
        book = Account(**opened["book"])
        feedback = dict(rules=plan["settings"]["rules"])
        if not plan.get("personal"):
            fixed = plan["training"][code]
            feedback.update(target=fixed["target"],cases=fixed["cases"] if k in "DE" else [],
                            weights=fixed["weights"] if k=="E" else {})
        original = Account(**closed[-1]["results"][k]["book"]) if closed else Account(cfg.capital)
        equity,fill = open_session(original,day,row["bar"],cfg)
        if fill!=opened["execution"] or equity!=opened["equity"] or asdict(original)!=opened["book"]:
            raise ValueError("开收盘成交对账失败")
        last = close_session(book,rows,cfg,feedback,opened["execution"],row["bar"]["close"],day)
        reasons = ["LATE_OPEN"] if opening["late"] else []
        if k!="A":
            if not observed:
                reasons.append("NO_OBSERVATION")
            elif any(s["partial"] for s in observed["sources"].values()):
                reasons.append("PARTIAL_TEXT")
        last.update(book=asdict(book),equity=opened["equity"],eligible=not reasons,exclusion_reasons=reasons,
                    hold=None,index=row["index"]/rows[0]["index"])
        last.pop("snapshot")
        last["metrics"] = metrics([d["results"][k] for d in closed]+[last],cfg.capital)
        results[k] = last
    return dict(day=day,row=row,results=results,stamp=market_bars.clock().isoformat(),
                exploratory=any(not r["eligible"] for r in results.values()))


def advance(plan,code,day,now,sessions):
    from .forward import opening_bar
    key,personal = plan["id"],plan.get("personal",False)
    start = plan["registered"][:10]
    if day<=start or day not in sessions or now.time()<time(9,31):
        return "等待下一交易日"
    with phases.database() as db:
        def read(phase):
            return phases.records(db,key,code,phase,personal)
        closed = read("close")
        completed = {x["day"] for x in closed}
        if day in completed:
            return "已完成收盘结算"
        if not personal and len(closed)>=plan["settings"]["sessions"]:
            return "窗口已结束"
        missing = sorted(d for d in sessions if start<d<day and d not in completed)
        if missing:
            return "待复核 · 缺少结算 "+missing[0]+"，请封存后另建"
        previous = closed[-1] if closed else None
        today = {phase:next((r for r in reversed(read(phase)) if r["day"]==day),None)
                 for phase in ("open","observe","archive")}
        tries = [a for a in phases.attempts(db,key,code) if a["day"]==day and a["phase"]=="observe"]
    if personal:
        cfg = Config(**plan["config"])
        configs = {cfg.strategy:cfg}
    else:
        configs = {k:Config(code=code,strategy=k,**plan["settings"]["defaults"]) for k in plan["settings"]["strategies"]}

    def open_day():
        bar = opening_bar(code,day,previous["row"] if previous else None)
        results = {}
        stamp = market_bars.clock()
        late = now.time()>time(9,45) or stamp.date()==now.date() and stamp.time()>time(9,45)
        for k,cfg in configs.items():
            account = Account(**previous["results"][k]["book"]) if previous else Account(cfg.capital)
            if late and account.pending:
                raise ValueError("错过开盘，禁止追填成交")
            equity,fill = open_session(account,day,bar,cfg)
            results[k] = dict(equity=equity,execution=fill,book=asdict(account))
        return dict(day=day,bar=bar,results=results,stamp=stamp.isoformat(),late=late)

    def run(name,fn):
        return phases.run_phase(plan,code,day,name,fn)
    opening = today["open"]
    if not opening:
        if now.time()>=time(15,1) or now.time()>time(9,45) and previous and any(
                v["book"]["pending"] for v in previous["results"].values()):
            return "待复核 · 错过开盘，不补成交"
        opening = run("open",open_day)
        if not opening:
            return None
    if time(14,35)<=now.time()<time(14,59) and not today["observe"] and list(configs)!=["A"]:
        if len(tries)>=3:
            return "资讯观察失败，等待收盘核对"
        prev = tries[-1]["detail"].get("sources",{}) if tries else {}
        return "资讯观察完成" if run("observe",lambda:observe(code,prev,now)) else None
    if now.time()<time(15,1):
        return "开盘已处理"
    if now.time()<FREEZE:
        return "已归档，等待冻结" if today["archive"] or run("archive",lambda:archive(code,day,opening)) else None
    if not today["archive"]:
        return "待复核 · 缺收盘归档"
    result = run("close",lambda:settle(plan,code,day,opening,today["observe"],today["archive"],closed,configs))
    return "已完成收盘结算" if result else None
