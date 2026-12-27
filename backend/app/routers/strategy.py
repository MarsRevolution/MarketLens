"""Immutable runs and transactional paper replay cursors."""
import json
import uuid
from functools import lru_cache
import zlib
from contextlib import contextmanager, closing
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.analysis import history_store, free_batches
from app.strategy.snapshot import snapshots, digest, audit, BATCH
from app.strategy.decision import Config, decide
from app.strategy.ledger import run
from app.strategy.walk import compare
from app.strategy.swarm import rulebook

router = APIRouter(prefix="/api")
from app.strategy.retrieval import model
from app.strategy import alerts, evidence, research
from app.analysis import kit_adapter, signals
VERSION = "v5.4-evidence-3"
EVIDENCE = "ordered-events-v3"


@contextmanager
def database():
    with closing(history_store.db()) as db, db:
        db.executescript(evidence.SCHEMA+alerts.SCHEMA+"""
          CREATE TABLE IF NOT EXISTS strategy_versions(
            version_id TEXT PRIMARY KEY,source_run_id TEXT,config_json TEXT,config_hash TEXT,
            engine_version TEXT,rule_hash TEXT,model_version TEXT,evidence_schema TEXT,created_at TEXT DEFAULT CURRENT_TIMESTAMP);
          CREATE TABLE IF NOT EXISTS strategy_runs(id TEXT PRIMARY KEY, data BLOB NOT NULL);
          CREATE TABLE IF NOT EXISTS paper_accounts(id TEXT PRIMARY KEY, run TEXT NOT NULL,
            cursor INTEGER NOT NULL, paused INTEGER NOT NULL);
        """)
        yield db


def fail(message, status=422):
    raise HTTPException(status, detail={"message": message})


def check_mode(cfg):
    if not cfg.batch.startswith("free-"):
        return
    rows=source(cfg.batch).get(cfg.code)
    if not rows:
        fail("不在历史样本范围内")
    mode=rows[0]["model"]
    if mode=="price2025" and cfg.strategy!="A":
        fail("2025 年对照只支持纯盘面")
    if mode=="analog" and cfg.strategy not in ("A","B"):
        fail("相似行情组只支持纯盘面与融合规则")


def source(batch):
    try:
        return free_batches.load(batch) if batch.startswith('free-') else snapshots(batch)
    except (ValueError, KeyError) as exc:
        fail(str(exc))


@router.get("/strategy/batches")
def batches(batch: str = ""):
    return free_batches.catalog(batch)


@router.get("/strategy/catalog")
def catalog(batch: str = BATCH):
    return {k:dict(name=v[0]["name"], dates=[r["date"] for r in v], coverage=audit(v)) for k,v in source(batch).items()}


@router.get("/strategy/walk/{code}")
def walk(code: str, batch: str=BATCH, visibility_mode: Literal["strict","reconstructed"]="reconstructed", role_policy: Literal["verified_actor_v1","archived"]="verified_actor_v1"):
    rows = source(batch).get(code)
    if rows and rows[0].get("model") in ("analog","price2025"):
        fail("相似行情组仅支持盘面和融合对照")
    if not rows:
        fail("不在历史样本范围内")
    return compare([evidence.select(r,visibility_mode,role_policy) for r in rows])


class Preview(BaseModel):
    config: Config
    date: str
    shares: int = Field(default=0, ge=0)
    cash: float = Field(default=100000, ge=0, allow_inf_nan=False)
    entry: float = Field(default=0, ge=0, allow_inf_nan=False)


@router.post("/strategy/preview")
def preview(req: Preview):
    cfg = req.config
    check_mode(cfg)
    if cfg.strategy == "E":
        fail("反馈策略请运行滚动验证")
    rows = [r for r in source(cfg.batch).get(cfg.code, []) if r["date"] <= req.date]
    if not rows or rows[-1]["date"] != req.date or not rows[-1]["bar"].get("close") or req.shares and not req.entry:
        fail("请核对样本日期、行情与持仓成本")
    mv = req.shares*rows[-1]["bar"]["close"]
    rows = evidence.prepare(rows,cfg.model_copy(update={"end":req.date}))
    return dict(snapshot=rows[-1], applicable_range=dict(start=rows[0]["date"],end=rows[-1]["date"]),
                assumption="输入持仓" if req.shares else "假设空仓", peak_source="未关联账户，未校验历史回撤锁", signal=decide(rows, cfg, req.shares, req.entry, mv/(mv+req.cash or 1)))


@router.get("/strategy/forecasts/{forecast_id}")
def forecast_signal(forecast_id: str):
    """Preview the actual report even if the symbol has no historical batch."""
    from app.analysis import forecast
    value = forecast.read(forecast_id)
    if not value:
        fail("未找到预测报告", 404)
    horizon = value["horizons"]["5"]
    calc = horizon["calculation"]
    row = dict(code=value["code"], date=value["anchor_ts"][:10],
               name=value["name"],events=value["events"],forecast=horizon["kit"],
               bar={"close":value["anchor_close"]}, p=calc["p"], S=calc.get("S"))
    row = evidence.select(row,"strict" if value["mode"]=="frozen" else "reconstructed")
    signal = decide([row], Config(code=row["code"]))
    signal.update(anchor_ts=value["anchor_ts"], status="PREVIEW", mode=value["mode"],
                  forecast_id=forecast_id, input_hash=value["input_hash"],assumption="假设空仓",evidence=row["evidence_manifest"])
    return signal


def read(db, rid):
    row = db.execute("SELECT data FROM strategy_runs WHERE id=?", (rid,)).fetchone()
    if not row:
        fail("未找到回测", 404)
    return json.loads(zlib.decompress(row[0]))


@router.post("/strategy/runs")
def create(cfg: Config):
    rows = source(cfg.batch).get(cfg.code)
    if not rows:
        fail("不在历史样本范围内")
    check_mode(cfg)
    if cfg.strategy == "E":
        fail("反馈策略请运行滚动验证")
    rules = rulebook()
    config_hash = digest(cfg.model_dump())
    data_hash = digest([r for r in rows if r["date"]<=cfg.end])
    first = rows[0]
    mode = first.get("model","kit")
    versions = {r.get("model_version") for r in rows if cfg.start<=r["date"]<=cfg.end}
    model_version = free_batches.VERSION if mode!="kit" else (
        next(iter(versions)) if len(versions)==1 and None not in versions else "unverified")
    rid = digest([VERSION, EVIDENCE, evidence.EXTRACTOR, signals.VERSION, model_version, model()[1], rules, config_hash, data_hash])
    with database() as db:
        if not db.execute("SELECT 1 FROM strategy_runs WHERE id=?", (rid,)).fetchone():
            try:
                result = run(rows, cfg, rules)
            except ValueError as exc:
                fail(str(exc))
            snapshots_used = [d["snapshot"] for d in result["days"]]
            evidence.record(db,snapshots_used)
            manifest_hash = digest([data_hash,model_version,cfg.strict_limits,
                                    [r["evidence_manifest"]["selected_hash"] for r in snapshots_used]])
            result.update(manifest_hash=manifest_hash,run_id=rid,version=VERSION,engine_version=VERSION,config_hash=config_hash,
                          data_hash=data_hash,evidence_schema=EVIDENCE,model=mode,model_version=model_version)
            db.execute("""INSERT OR IGNORE INTO strategy_versions VALUES(?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)""",
                       (rid,rid,cfg.model_dump_json(),config_hash,VERSION,digest(rules),model_version,EVIDENCE))
            db.execute("INSERT OR IGNORE INTO strategy_runs VALUES (?,?)",
                       (rid, zlib.compress(json.dumps(result, ensure_ascii=False).encode())))
        else:
            result = read(db,rid)
    return {k:result[k] for k in ("run_id","status","config_hash","engine_version","evidence_schema",
                                    "manifest_hash","qualification","benchmark_reason","first_block","coverage","benchmarks","trade_stats","risk_events")}


@router.get("/strategy/runs/{rid}")
def get_run(rid: str):
    with database() as db:
        return read(db, rid)


@router.get("/strategy/runs/{rid}/diagnostics")
def diagnostics(rid: str):
    from app.strategy.diagnostics import evaluate
    saved=get_run(rid)
    cfg=Config(**saved["config"])
    rows=[day["snapshot"] for day in saved["days"]]
    if cfg.strategy!="B" or not rows or rows[0].get("model")=="price2025":
        fail("请切换至融合规则查看诊断")
    try:
        return evaluate(rows,cfg)
    except ValueError as exc:
        fail(str(exc))


@router.get("/strategy/runs/{rid}/days/{day}")
def get_day(rid: str, day: str):
    for d in get_run(rid)["days"]:
        if d["date"] == day:
            return d
    fail("日期不在区间内", 404)


@router.get("/strategy/runs/{rid}/export")
def export(rid: str):
    return Response(json.dumps(get_run(rid), ensure_ascii=False, indent=2), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="MarketLens-{rid[:12]}.json"'})


class NewAccount(BaseModel):
    run_id: str
    config_hash: str | None = None


@router.post("/paper/accounts")
def account(req: NewAccount):
    aid = uuid.uuid4().hex
    with database() as db:
        result = read(db, req.run_id)
        if req.config_hash is not None and req.config_hash!=result.get("config_hash"):
            fail("配置摘要不一致，请重新运行",409)
        d = result["days"][0]
        alerts.record(db,"history",aid,result["config"]["code"],"history",d["date"],d.get("risk_events",[]))
        db.execute("INSERT INTO paper_accounts VALUES (?,?,0,0)", (aid,req.run_id))
    return paper(aid)


def state(db, aid):
    row = db.execute("SELECT * FROM paper_accounts WHERE id=?", (aid,)).fetchone()
    if not row:
        fail("未找到账户", 404)
    data = read(db, row["run"])
    day = data["days"][row["cursor"]]
    events = day.get("risk_events")
    if events is None:
        events = [dict(message=t,level="legacy",actual=None,resolution="历史记录缺少结构化数值") for t in day.get("alerts",[])]
    return dict(id=aid, run_id=row["run"], config=data["config"], cursor=row["cursor"],
                paused=bool(row["paused"]), day=day,alerts=events,version=data.get("version"),total=len(data["days"]),
                finished=row["cursor"] == len(data["days"])-1)


@router.get("/paper/accounts/{aid}")
def paper(aid: str):
    with database() as db:
        return state(db, aid)


class Step(BaseModel):
    cursor: int = Field(ge=0)
    action: Literal["step","pause","resume","previous","seek"] = "step"
    target: int | None = Field(default=None,ge=0)


@router.post("/paper/accounts/{aid}/step")
def step(aid: str, req: Step):
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        old = state(db, aid)
        if req.cursor == old["cursor"]:
            if req.action in ("pause","resume"):
                db.execute("UPDATE paper_accounts SET paused=? WHERE id=?", (req.action=="pause", aid))
            elif not old["paused"]:
                pos = req.target if req.action=="seek" else req.cursor+(-1 if req.action=="previous" else 1)
                if pos is not None and 0<=pos<old["total"]:
                    days = read(db,old["run_id"])["days"]
                    seen = db.execute("SELECT max(day) FROM risk_occurrences JOIN risk_events ON event=id WHERE account=?",(aid,)).fetchone()[0]
                    for d in days[req.cursor+1:pos+1]:
                        if not seen or d["date"]>seen:
                            alerts.record(db,"history",aid,old["config"]["code"],"history",d["date"],d.get("risk_events",[]))
                    db.execute("UPDATE paper_accounts SET cursor=? WHERE id=?", (pos,aid))
        return state(db, aid)



class Resolve(BaseModel):
    code: str = Field(pattern=r"^[0-9]{6}$")
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    forecast_id: str | None = None
    job_id: str | None = None
    batch: str = BATCH


@router.post("/strategy/resolve")
def resolve(req: Resolve):
    from app.analysis import forecast
    from . import demand
    origin = {}
    if req.forecast_id and req.job_id:
        fail("请选择一个来源")
    if req.forecast_id:
        report = forecast.read(req.forecast_id)
        if report:
            origin = dict(code=report["code"],anchor=report["anchor_ts"],input_hash=report["input_hash"],
                          model="kit",version=report["model"]["model_version"],path_hash=report.get("path_hash"))
    elif req.job_id:
        try:
            job = demand.status(req.job_id).get("result") or {}
        except HTTPException as exc:
            if exc.status_code!=404:
                raise
            job = {}
        if job:
            origin = dict(code=job["code"],anchor=job.get("end") or job.get("as_of"),batch=job.get("batch"),
                          model=job.get("mode") or job.get("model"),input_hash=job.get("input_hash"))
    candidates = []
    for batch in dict.fromkeys([req.batch,origin.get("batch"),BATCH]+[x["id"] for x in batches()["batches"]]):
        if not batch:
            continue
        try:
            rows = source(batch).get(req.code,[])
        except HTTPException:
            continue
        match = next((r for r in rows if r["date"]==req.date and r.get("input_hash")),None)
        if not match:
            continue
        item = dict(batch=batch,start=rows[0]["date"],end=rows[-1]["date"],model=match.get("model","kit"),
                    anchor=match.get("anchor_ts"),input_hash=match["input_hash"],version=match.get("model_version"),
                    path_hash=match.get("path_hash"))
        exact = origin.get("code")==req.code and ((origin.get("batch")==batch and origin.get("anchor")==req.date
                and all(not origin.get(k) or origin[k]==item[k] for k in ("model","input_hash"))) or
                all(origin.get(k) and origin[k]==item[k] for k in ("model","version","anchor","input_hash","path_hash")))
        mismatch = [k for k in ("model","version","anchor","input_hash","path_hash")
                    if not origin.get(k) or origin.get(k)!=item.get(k)]
        if origin.get("code")!=req.code:
            mismatch.append("code")
        candidates.append(dict(item,exact=exact,mismatch_fields=[] if exact else mismatch,visibility_mode="reconstructed"))
    exact = next((c for c in candidates if c["exact"]),None)
    return dict(status="exact" if exact else "candidates" if candidates else "missing",match=exact,
                origin=origin,candidates=candidates,code=req.code,date=req.date,
                message="请选择批次另建重建回测，或按需补齐历史")


@router.get("/paper/accounts")
def accounts():
    with database() as db:
        return [dict(r) for r in db.execute("SELECT * FROM paper_accounts ORDER BY rowid DESC")]


@lru_cache(maxsize=256)
def legacy_version(path,key):
    with database() as db:
        old = read(db,key)
        return dict(id=key,config=old["config"],version=old["version"])


@router.get("/strategy/runs")
def versions():
    with database() as db:
        path = db.execute("PRAGMA database_list").fetchone()[2]
        rows = db.execute("""SELECT r.id,v.config_json,v.engine_version FROM strategy_runs r
                             LEFT JOIN strategy_versions v ON r.id=v.version_id ORDER BY r.rowid DESC""")
        results = []
        for key,cfg,engine in rows:
            if engine:
                results.append(dict(id=key,config=json.loads(cfg),version=engine))
            else:
                results.append(legacy_version(path,key))
        return results


class Pair(BaseModel):
    left_run_id: str
    right_run_id: str
    mode: Literal["paired"] = "paired"


@router.post("/strategy/compare")
def comparison(req: Pair):
    return research.compare(get_run(req.left_run_id),get_run(req.right_run_id))


class Experiment(BaseModel):
    run_ids: list[str] = Field(min_length=1,max_length=30)


@router.post("/strategy/research")
def study(req: Experiment):
    runs = [get_run(key) for key in req.run_ids]
    if any(r.get("engine_version")!=VERSION for r in runs):
        fail("需要当前版本的冻结运行",409)
    try:
        return research.report(runs)
    except ValueError as exc:
        fail(str(exc))
