"""Personal A/B plans. A source run contributes parameters only."""
import json
import os
import uuid
import subprocess
from datetime import timedelta
from app.analysis import kit_adapter, anchor
from app.analysis.align import boundary
from app.providers import market_bars,intel
from . import forward, phases, alerts, monitor
from .decision import Config
from .snapshot import digest


def probe(cfg):
    checks = []
    def check(name,fn):
        try:
            ok = bool(fn())
        except Exception:
            ok = False
        if not ok:
            checks.append(name)
    def device():
        home,python,_ = kit_adapter.environment()
        script = "import torch, pandas, numpy, kit_v1.infer"
        if kit_adapter.default_device()=="cuda":
            script += "; assert torch.cuda.is_available()"
        return subprocess.run([python,"-c",script],cwd=home,capture_output=True,timeout=30).returncode==0
    check("KiT 推理环境",device)
    check("交易日历",lambda:market_bars.trading_dates()[-1]>=(market_bars.clock().date()-timedelta(days=7)).isoformat())
    def warmup():
        data,stale = market_bars.load(cfg.code,"1d")
        days = [d for d in market_bars.trading_dates() if boundary(d)<=market_bars.clock()]
        series = {r["trade_date"] for r in data["rows"] if r["is_closed"]}
        return not stale and len(days)>=anchor.CONTEXT and set(days[-anchor.CONTEXT:])<=series
    check("250 日行情预热",warmup)
    def limits():
        day = market_bars.trading_dates()[-1]
        quote = forward.quote(cfg.code,day)
        if os.getenv("TUSHARE_TOKEN"):
            ref = forward.limits(cfg.code,day,day)[day]
            return all(abs(ref[k]-quote[k])<.001 for k in ("upper","lower"))
        return True
    check("原始限价",limits)
    def actions():
        if os.getenv("TUSHARE_TOKEN"):
            day = market_bars.trading_dates()[-1]
            forward.dividends(cfg.code,day,day)
        else:
            from app.analysis.history_import import corporate_actions
            corporate_actions(cfg.code)
        return True
    check("权益来源",actions)
    if cfg.strategy=="B":
        check("新闻与公告来源",lambda:not any("未取得正文" not in e for e in intel.collect_items(cfg.code,1)[1]))
    return checks


def preflight(run,expected,version):
    cfg = Config(**run["config"])
    if run.get("config_hash")!=expected or digest(run["config"])!=expected:
        raise ValueError("配置摘要不一致")
    errors = []
    if run.get("engine_version")!=version or run["status"]!="completed":
        errors.append("请使用当前版本重新回测")
    if cfg.strategy not in ("A","B"):
        errors.append("仅支持单股 A/B")
    if run.get("model")!="kit" or run.get("model_version")!=kit_adapter.MODEL_VERSION:
        errors.append("每日服务仅支持当前 KiT 版本，无法替换来源模型")
    if not errors:
        errors = probe(cfg)
    settings = forward.protocol()
    plan_config = cfg.model_copy(update={"strict_limits":True,"visibility_mode":"strict",
                                        "role_policy":"verified_actor_v1"}).model_dump()
    changes = {k:[run["config"].get(k),v] for k,v in plan_config.items() if run["config"].get(k)!=v}
    return dict(available=not errors,errors=errors,strict_change=not cfg.strict_limits,
                source_config_hash=expected,effective_config_hash=digest(plan_config),effective_diff=changes,
                scheduler_enabled=os.getenv("V53_PERSONAL_SCHEDULER","0")=="1",
                config=plan_config,settings=settings,source_run_id=run["run_id"],config_hash=expected,
                preview_hash=digest([run["run_id"],expected,plan_config,settings,errors]),
                start_rule="登记后首个确认交易日，初始空仓，收盘决策，次日开盘执行")


def create(req,run,version):
    data = req.model_dump()
    def existing(db):
        row = db.execute("SELECT hash,result FROM requests WHERE key=?",(req.request_key,)).fetchone()
        if row and row[0]!=digest(data):
            raise ValueError("同键异参")
        return row and row[1]
    with phases.database() as db:
        key = existing(db)
        if key:
            return key
    info = preflight(run,req.config_hash,version)
    if info["preview_hash"]!=req.preview_hash or not info["available"]:
        raise ValueError("预检已过期或条件不满足，请重新预检")
    if info["strict_change"] and not req.accept_strict:
        raise ValueError("请确认每日模式使用原始限价")
    with phases.database() as db:
        db.execute("BEGIN IMMEDIATE")
        key = existing(db)
        if key:
            return key
        key = uuid.uuid4().hex
        now = market_bars.clock()
        plan = dict(info,id=key,name=req.name,personal=True,build_id=forward.build_id(),registered=now.isoformat(),
                    initial_cash=info["config"]["capital"],cost_source="冻结回测参数",effective_day=None)
        db.execute("INSERT INTO paper_plans VALUES(?,?,'RUNNING',1)",(key,json.dumps(plan)))
        db.execute("INSERT INTO requests VALUES(?,?,?)",(req.request_key,digest(data),key))
        return key


def status(db,key,detail=False):
    row = db.execute("SELECT * FROM paper_plans WHERE id=?",(key,)).fetchone()
    if not row:
        return None
    plan = json.loads(row["payload"])
    code = plan["config"]["code"]
    group = plan["config"]["strategy"]
    opened = phases.records(db,key,code,"open",True)
    closed = phases.records(db,key,code,"close",True)
    last = closed[-1] if closed else None
    intraday = opened and (not last or opened[-1]["day"]>last["day"])
    current = opened[-1] if intraday else last
    health = db.execute("SELECT message,stamp FROM forward_health WHERE plan=? AND code=?",(key,code)).fetchone()
    state = row["state"]
    plan.update(forward.compatibility(plan))
    if state!="ARCHIVED":
        if plan["compatibility"]!="compatible":
            state = "LOCKED"
        elif db.execute("SELECT 1 FROM risk_events WHERE account=? AND segment='gap' AND state IN ('OPEN','ONGOING')",(key,)).fetchone():
            state = "REVIEW"
    if detail:
        plan["archives"] = phases.records(db,key,code,"archive",True)
        plan["observations"] = phases.records(db,key,code,"observe",True)
    plan.update(state=state,revision=row["revision"],heartbeat_at=phases.heartbeat(db),
                scheduler_enabled=os.getenv("V53_PERSONAL_SCHEDULER","0")=="1",
                effective_day=opened[0]["day"] if opened else None,health=dict(health) if health else None,
                last_success=last["stamp"] if last else None,last=last["day"] if last else None,
                current=current["results"][group] if current else None,
                valuation=last["results"][group] if last else None)
    plan.update(monitor.status(db,plan,code,last))
    if detail:
        plan.update(history=closed,opens=opened,attempts=phases.attempts(db,key),receipts=monitor.receipts(db,plan,code),
                    risks=list(alerts.events(db,key)))
    return plan
