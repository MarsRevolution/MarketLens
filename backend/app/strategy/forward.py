"""Prospective paper accounts. Unique phase records, no reconstructed signals."""
from pathlib import Path
from functools import lru_cache
import ast
from urllib.request import Request, urlopen
import json
import os

from app.analysis import anchor, forecast, kit_adapter, signals, store
from app.analysis.align import boundary, FREEZE
from app.providers import intel, market_bars
from .decision import Config
from .market_data import POOL, dividends, limits, TABLE
from .snapshot import digest, snapshots
from .walk import feedback
from .retrieval import model
from .swarm import rulebook

from .phases import active, attempts, control, database, heartbeat, records
from . import alerts, evidence, monitor
from .daily import advance
from .scheduler import cycle, loop

GROUPS = "ABCDE"


def build_id():
    return digest([p.read_text("utf8") for p in sorted(Path(__file__).parent.glob("*.py"))])


@lru_cache(maxsize=64)
def behavior_hash(source):
    return digest(ast.dump(ast.parse(source)))


def protocol():
    files = [Path(__file__).with_name(n+".py") for n in
             ("decision","swarm","broker","ledger","retrieval","snapshot","forward","market_data","walk",
              "daily","risk","phases","scheduler","alerts","plans","evidence")]
    files += [Path(x.__file__) for x in (anchor, signals, forecast, kit_adapter, intel, market_bars)]
    behavior = [behavior_hash(p.read_text("utf8")) for p in files]
    return dict(code_hash=digest(behavior), evidence=evidence.EXTRACTOR, model=kit_adapter.MODEL_VERSION,
                signals=signals.VERSION, retrieval=model()[1], rules=rulebook(), seed=91000, device=kit_adapter.default_device(),
                codes=list(POOL), strategies=list(GROUPS), sessions=120, min_closed=30,
                defaults=Config(strict_limits=True).model_dump(exclude={"batch","code","strategy","start","end"}))


def training():
    """Freeze the last development fold; no test outcomes are used for feedback."""
    from statistics import median
    result = {}
    for code,rows in snapshots().items():
        rows = [evidence.select(r) for r in rows]
        train = rows[-115:-40]
        valid = rows[-35:-5]
        if len(train)!=75 or len(valid)!=30:
            raise ValueError("开发期缺少连续训练样本")
        info = feedback(train+valid,Config(code=code),{})
        result[code] = dict(info,target=median(r["sigma"] for r in train if r["sigma"]),
                            start=train[0]["date"],end=valid[-1]["date"],hash=digest(train+valid))
    return result


def compatibility(plan):
    try:
        current = protocol()
        kit_adapter.environment()
    except (ValueError,OSError,RuntimeError):
        return dict(compatibility="unknown",diff=[dict(key="model",label="模型或推理环境无法核验")])
    saved = plan["settings"]
    labels = dict(evidence="证据协议",code_hash="交易引擎",model="模型",signals="融合计算",retrieval="检索",rules="规则",
                  device="设备",defaults="默认参数",seed="种子",codes="股票池",strategies="分组")
    diff = [dict(key=k,label=labels.get(k,k),before=saved.get(k),after=current.get(k))
            for k in sorted(set(saved)|set(current)) if saved.get(k)!=current.get(k)]
    if plan.get("personal") and plan.get("effective_config_hash")!=digest(plan["config"]):
        diff.append(dict(key="config",label="实际配置摘要"))
    if not plan.get("personal") and not diff and digest([current,plan["training"]])!=plan["id"]:
        diff.append(dict(key="training",label="冻结训练摘要"))
    return dict(compatibility="mismatch" if diff else "compatible",diff=diff)


def holdings(db,key):
    positions = []
    if key:
        for code in POOL:
            row = db.execute("""SELECT day,payload FROM forward_log WHERE plan=? AND code=? AND phase IN ('open','close')
                                ORDER BY day DESC,phase ASC LIMIT 1""",(key,code)).fetchone()
            if row:
                for group,item in json.loads(row[1])["results"].items():
                    book = item["book"]
                    if book["shares"] or book["pending"]:
                        positions.append(dict(code=code,group=group,day=row[0],shares=book["shares"],pending=book["pending"]))
    return positions


def preview():
    with database() as db:
        old = active(db)
        positions = holdings(db,old)
        plan = json.loads(db.execute("SELECT payload FROM forward_plan WHERE id=?",(old,)).fetchone()[0]) if old else None
    settings = protocol()
    result = compatibility(plan) if plan else dict(compatibility="new",diff=[])
    try:
        kit_adapter.environment()
    except ValueError:
        result.update(compatibility="unknown",diff=[dict(key="model",label="推理环境无法核验")])
    return dict(**result,expected_active_id=old,positions=positions,preview_hash=digest([old,settings,positions]))


def register(request=None):
    settings = protocol()
    if request:
        with database() as db:
            prior = db.execute("SELECT hash,result FROM requests WHERE key=?",(request["request_key"],)).fetchone()
            if prior:
                if prior[0]!=digest(request):
                    raise ValueError("同键参数冲突")
                return prior[1]
    info = preview()
    old = info["expected_active_id"]
    if info["compatibility"]=="unknown":
        raise ValueError("无法核验模型环境")
    if old and not request:
        if info["compatibility"]=="compatible":
            return old
        raise ValueError("请先预览并确认重新登记")
    if request and any(request[k]!=info[k] for k in ("expected_active_id","preview_hash")):
        raise ValueError("预览过期，请重新核对")
    fixed = training()
    if request:
        fixed = dict(fixed,registration=request["request_key"])
    key = digest([settings,fixed])
    plan = dict(id=key,build_id=build_id(),registered=market_bars.clock().isoformat(),settings=settings,training=fixed)
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        if request:
            prior = db.execute("SELECT hash,result FROM requests WHERE key=?",(request["request_key"],)).fetchone()
            if prior and prior[0]==digest(request):
                return prior[1]
            if prior or digest([active(db),protocol(),holdings(db,old)])!=request["preview_hash"]:
                raise ValueError("预览过期或请求冲突")
            db.execute("INSERT INTO requests VALUES(?,?,?)",(request["request_key"],digest(request),key))
        elif active(db)!=old:
            raise ValueError("活动计划已更新")
        db.execute("INSERT INTO forward_plan(id,payload) VALUES (?,?)",(key,json.dumps(plan)))
        db.execute("INSERT OR REPLACE INTO active_forward VALUES(1,?)",(key,))
        if old:
            alerts.archive(db,old)
    return key


def quote(code, day, index=False):
    symbol = ("sh" if index or code.startswith("6") else "sz")+code
    url = "https://qt.gtimg.cn/q="+symbol
    with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0"}),timeout=8) as response:
        fields = response.read().decode("gb18030").split("~")
    if len(fields)<36 or fields[2]!=code or fields[30][:8]!=day.replace("-",""):
        raise ValueError("行情未更新到交易日")
    if index:
        if fields[30][8:12] < "1500" or not float(fields[3])>0:
            raise ValueError("指数尚未闭合")
        return float(fields[3])
    if len(fields)<=48 or fields[30][8:12]<"0930":
        raise ValueError("开盘未确认")
    op,lo,hi = map(float,(fields[5],fields[48],fields[47]))
    if not 0<lo<=op<=hi or hi<=lo:
        raise ValueError("停牌或限价待核验")
    return dict(trade_date=day,open=op,lower=lo,upper=hi,limit_source=url,
                quote_ts=fields[30],pre_close=float(fields[4]),source=url)


def opening_bar(code,day,previous):
    bar = quote(code,day)
    if (bar.get("trade_date")!=day or bar.get("code",code)!=code or not 0<bar["lower"]<=bar["open"]<=bar["upper"]
            or not bar["pre_close"]>0):
        raise ValueError("开盘标的、日期或价格异常")
    action = None
    if os.getenv("TUSHARE_TOKEN"):
        ref = limits(code,day,day).get(day)
        if not ref or any(abs(bar[k]-ref[k])>.001 for k in ("upper","lower")):
            raise ValueError("双源限价不一致")
        action = dividends(code,day,day).get(day)
    else:
        from app.analysis.history_import import corporate_actions
        dates, _ = corporate_actions(code)
        if day in dates:
            raise ValueError("权益日待补原始分配明细")
    if action:
        if previous and action["record"]!=previous["date"]:
            raise ValueError("登记日不匹配")
        bar.update(corporate_action="yes",action=action)
    else:
        if previous and abs(previous["bar"]["close"]-bar["pre_close"])>.005:
            raise ValueError("昨收变动，需复核公司行动")
        bar["corporate_action"]="no"
    # Persist only after all independent-source and corporate-action checks
    # have succeeded.  Invalid candidates must never become reusable data.
    with database() as db:
        db.execute(TABLE)
        db.execute("BEGIN IMMEDIATE")
        fields = {k:bar[k] for k in ("upper","lower","pre_close","limit_source")}
        prior = db.execute("SELECT payload FROM execution_data WHERE code=? AND day=? AND kind='limits'",(code,day)).fetchone()
        if prior and any(abs(json.loads(prior[0])[k]-bar[k])>.001 for k in ("upper","lower")):
            raise ValueError("与已核验限价冲突")
        db.execute("INSERT OR IGNORE INTO execution_data VALUES(?,?,?,?,?)",
                   (code,day,"limits",json.dumps(fields),market_bars.clock().isoformat()))
    return bar


def frozen(code, day, bar, index=None):
    end = boundary(day,FREEZE)
    inputs = anchor.build(code,end,"frozen")
    last = inputs["bars"][-1]
    if (last["trade_date"]!=day or abs(last["open"]-bar["open"])>.001
            or not bar["lower"]<=last["low"]<=last["high"]<=bar["upper"]):
        raise ValueError("开收盘快照不一致")
    data = dict(bar,close=last["close"],high=last["high"],low=last["low"],volume=last["volume"])
    events = []
    for e in inputs["events"]:
        version = store.version(e["version_id"]) if e.get("version_id") else None
        if not version:
            continue
        event = dict(e,code=code,seen_at=version["seen_at"],time_precision=version["time_precision"],
                     version_effective_at=version["seen_at"],
                     verified=version["source"]=="cninfo_announcement" and bool(version["url"]) and
                     version["url"].startswith("https://static.cninfo.com.cn/"))
        events.append(event)
    device = kit_adapter.default_device()
    value = forecast.latest(inputs["input_hash"],91000,device)
    if not value:
        value = forecast.publish(inputs,kit_adapter.infer(dict(inputs,device=device),91000),91000)
    if value["model"]["model_version"]!=kit_adapter.MODEL_VERSION:
        raise ValueError("模型与预注册版本不一致")
    kit = value["horizons"]["5"]["kit"]
    events = [signals.enrich(e,inputs["anchor_ts"]) for e in events]
    calc = signals.fuse(kit,signals.aggregate(events),5)
    row = dict(date=day,code=code,name=inputs["name"],strict=True,bar=data,index=index or quote("000300",day,True),
                model_version=value["model"]["model_version"],path_hash=value.get("path_hash"),forecast={k:kit[k] for k in ("mu","p_kit","sigma")},
                sample_id=value["id"],input_hash=inputs["input_hash"],events=events,sigma=kit["sigma"],
                median=kit["bands"]["q50"][-1]/last["close"]-1,tail=kit["bands"]["q05"][-1]/last["close"]-1,
                **{k:calc[k] for k in ("p","p0","S","D","I")})
    return evidence.select(row,"strict")


def status(key, detail=False):
    with database() as db:
        row = db.execute("SELECT payload,paused FROM forward_plan WHERE id=?",(key,)).fetchone()
        if not row:
            return None
        result = json.loads(row[0])
        result.update(compatibility(result))
        state,revision = control(db,result)
        locked = result["compatibility"]!="compatible"
        if state!="ARCHIVED" and locked:
            state = "LOCKED"
        elif state!="ARCHIVED" and db.execute("SELECT 1 FROM risk_events WHERE account=? AND segment='gap' AND state IN ('OPEN','ONGOING')",(key,)).fetchone():
            state = "REVIEW"
        result.update(paused=bool(row[1]),accounts={},state=state,revision=revision,active_id=active(db),
                      heartbeat_at=heartbeat(db),blocked_reason=("计划版本不一致" if result["compatibility"]=="mismatch" else "无法核验") if locked else None,
                      scheduler_enabled=os.getenv("V5_SCHEDULER","1")=="1",effective_day=None,
                      last_success=None,next_due=None,plans=[x[0] for x in db.execute("SELECT id FROM forward_plan")])
        if detail:
            result["attempts"] = attempts(db,key)
        settings = result["settings"]
        if not detail:
            result.pop("training",None)
        for code in settings["codes"]:
            history = records(db,key,code,"close")
            opened = records(db,key,code,"open")
            if opened:
                result["effective_day"] = min(result["effective_day"] or opened[0]["day"],opened[0]["day"])
            gaps = records(db,key,code,"gap")
            current = [x for x in history if not gaps or x["day"]>gaps[-1]["day"]]
            health = db.execute("SELECT message,stamp FROM forward_health WHERE plan=? AND code=?",(key,code)).fetchone()
            last = current[-1] if current else None
            summary = {k: v["metrics"] for k,v in last["results"].items()} if last else {}
            if last:
                result["last_success"] = max(result["last_success"] or "",last["stamp"])
            gap = db.execute("SELECT 1 FROM risk_events WHERE account=? AND symbol=? AND segment='gap' AND state IN ('OPEN','ONGOING')",(key,code)).fetchone()
            status_plan = dict(result,state="RUNNING") if state=="REVIEW" and not gap else result
            timing = monitor.status(db,status_plan,code,last,len(history)>=settings["sessions"],gap)
            result.update(heartbeat_age_s=status_plan["heartbeat_age_s"],server_time=status_plan["server_time"])
            books = (opened[-1] if opened and (not last or opened[-1]["day"]>last["day"]) else last)
            result["accounts"][code] = dict(**timing,books=books["results"] if books else {},
                phases=[dict(r) for r in db.execute("SELECT day,phase,status,lease FROM phase_runs WHERE plan=? AND code=? ORDER BY day DESC,rowid DESC LIMIT 4",(key,code))],
                excluded={k:[h["day"] for h in current if not h["results"][k].get("eligible",True)] for k in settings["strategies"]},
                days=len(current),gaps=gaps,last=last["day"] if last else None,
                health=dict(health) if health else None,metrics=summary,
                opening=opened[-1] if opened else None,
                signals={k:v["signal"]["signal"] for k,v in last["results"].items()} if last else {},
                sufficient={k:not gaps and all(x["results"][k].get("eligible",True) for x in history) and len(history)>=settings["sessions"] and m["closed"]>=settings["min_closed"]
                            for k,m in summary.items()})
            if detail:
                result["accounts"][code].update(history=history,opens=opened,receipts=monitor.receipts(db,result,code),
                    observations=records(db,key,code,"observe"),archives=records(db,key,code,"archive"))
    result["blocked_symbols"] = {code:a["blocked_by"] for code,a in result["accounts"].items() if a["blocked_by"]}
    result["next_due"] = monitor.earliest(result["accounts"])
    return result
