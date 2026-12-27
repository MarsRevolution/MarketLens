import json
from typing import Literal
from fastapi import APIRouter
from fastapi.responses import Response
from pydantic import BaseModel,Field
from app.providers.market_bars import clock
from app.strategy import forward,phases,plans,alerts
from .strategy import get_run,fail,VERSION

router = APIRouter(prefix="/api")


def download(data,name):
    return Response(json.dumps(data,ensure_ascii=False,indent=2),media_type="application/json",
                    headers={"Content-Disposition":f'attachment; filename="{name}.json"'})


class Registration(BaseModel):
    expected_active_id: str | None
    preview_hash: str
    request_key: str = Field(min_length=1,max_length=128)


@router.get("/paper/forward")
def forward_status(key: str|None=None):
    with phases.database() as db:
        key = key or phases.active(db)
    if not key:
        return {"id":None,"active_id":None,"plans":[]}
    p = forward.status(key)
    if not p:
        fail("未找到计划",404)
    return p


@router.post("/paper/forward/preflight")
def preview():
    return forward.preview()


@router.post("/paper/forward")
def register(req: Registration|None=None):
    try:
        return forward_status(forward.register(req.model_dump() if req else None))
    except ValueError as exc:
        fail(str(exc),409)


class Revision(BaseModel):
    expected_revision: int = Field(ge=0)


@router.post("/paper/forward/{key}/{action}")
def control(key:str,action:Literal["pause","resume","archive"],req:Revision|None=None):
    with phases.database() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT payload FROM forward_plan WHERE id=?",(key,)).fetchone()
        if not row:
            fail("计划不存在",404)
        plan = json.loads(row[0])
        state,rev = phases.control(db,plan)
        if state=="ARCHIVED" or req and req.expected_revision!=rev:
            fail("计划已封存或版本已变化",409)
        if action!="archive" and forward.compatibility(plan)["compatibility"]!="compatible":
            fail("版本不一致，请另行登记",409)
        db.execute("UPDATE forward_plan SET paused=? WHERE id=?",(action!="resume",key))
        db.execute("INSERT OR REPLACE INTO forward_state VALUES(?,?,?)",(key,rev+1,action=="archive"))
        if action=="archive":
            alerts.archive(db,key)
    return forward_status(key)


@router.get("/paper/forward/{key}/export")
def export_fixed(key:str):
    data = forward.status(key,True)
    if not data:
        fail("计划不存在",404)
    with phases.database() as db:
        data["risks"] = list(alerts.events(db,key))
    return download(data,"forward-"+key[:12])


class Source(BaseModel):
    source_run_id: str
    config_hash: str


class NewPlan(Source):
    name: str = Field(min_length=1,max_length=64)
    request_key: str = Field(min_length=1,max_length=128)
    preview_hash: str
    accept_strict: bool = False


@router.post("/paper/plans/preflight")
def preflight(req:Source):
    try:
        return plans.preflight(get_run(req.source_run_id),req.config_hash,VERSION)
    except ValueError as exc:
        fail(str(exc),409)


@router.post("/paper/plans")
def create(req:NewPlan):
    try:
        return detail(plans.create(req,get_run(req.source_run_id),VERSION))
    except ValueError as exc:
        fail(str(exc),409)


@router.get("/paper/plans")
def listing():
    with phases.database() as db:
        return [plans.status(db,r[0]) for r in db.execute("SELECT id FROM paper_plans ORDER BY rowid DESC")]


@router.get("/paper/plans/{key}")
def detail(key:str):
    with phases.database() as db:
        p = plans.status(db,key,True)
        if not p:
            fail("账户不存在",404)
        return p


class Action(Revision):
    action: Literal["pause","resume","archive"]


@router.post("/paper/plans/{key}/actions")
def change(key:str,req:Action):
    with phases.database() as db:
        db.execute("BEGIN IMMEDIATE")
        p = plans.status(db,key)
        if not p:
            fail("账户不存在",404)
        if req.expected_revision!=p["revision"] or p["state"]=="ARCHIVED":
            fail("账户已封存或版本过期",409)
        if req.action!="archive" and p["state"] in ("LOCKED","REVIEW"):
            fail("请保留原账并另建计划",409)
        state = {"pause":"PAUSED","resume":"RUNNING","archive":"ARCHIVED"}[req.action]
        db.execute("UPDATE paper_plans SET state=?,revision=revision+1 WHERE id=?",(state,key))
        if state=="ARCHIVED":
            alerts.archive(db,key)
    return detail(key)


@router.get("/paper/plans/{key}/days/{day}")
def by_day(key:str,day:str):
    p = detail(key)
    records = {k:next((r for r in p[k] if r["day"]==day),None) for k in ("opens","history")}
    if not any(records.values()):
        fail("当日无账本",404)
    return records


@router.get("/paper/plans/{key}/export")
def export_plan(key:str):
    return download(detail(key),"plan-"+key[:12])


@router.get("/risks")
def risks(scope:str|None=None,account:str|None=None,level:str="",status:str="",symbol:str="",
          start:str="",end:str="",unread:bool=False,cursor:int=0,limit:int=100):
    account,scope = account or None,scope or None
    with phases.database() as db:
        runs = dict(db.execute("SELECT id,run FROM paper_accounts")) if db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='paper_accounts'").fetchone() else {}
        items = [r for r in alerts.events(db,account,scope)
                 if (not level or level==r["level"]) and (not status or status==r["state"] or status=="ACTIVE" and r["state"] in ("OPEN","ONGOING"))
                 and (not symbol or symbol==r["symbol"]) and (not unread or not r["ack_at"])
                 and (not start or r["last_day"]>=start) and (not end or r["first_day"]<=end)]
    for item in items:
        item.update(run_id=runs.get(item["account"]),day=item["last_day"],event_id=item["id"],
                    order_id=item["details"].get("order_id"))
    items.sort(key=lambda r:(r["last_day"],r["id"]),reverse=True)
    items.sort(key=lambda r:r["level"]!="block")
    stop = cursor+min(500,max(1,limit))
    return dict(items=items[cursor:stop],total=len(items),next_cursor=stop if stop<len(items) else None)


@router.post("/risks/{eid}/ack")
def ack(eid:str):
    with phases.database() as db:
        db.execute("UPDATE risk_events SET ack_at=coalesce(ack_at,?),actor='local' WHERE id=?",(clock().isoformat(),eid))
        row = db.execute("SELECT * FROM risk_events WHERE id=?",(eid,)).fetchone()
        if not row:
            fail("未找到风险事件",404)
        return dict(row)


@router.get("/paper/forward/{key}/days/{day}")
def fixed_day(key:str,day:str):
    with phases.database() as db:
        phases_by_code = {}
        for code,phase,payload in db.execute("SELECT code,phase,payload FROM forward_log WHERE plan=? AND day=?",(key,day)):
            phases_by_code.setdefault(code,{})[phase] = json.loads(payload)
        if not phases_by_code:
            fail("当日无阶段记录",404)
        return phases_by_code
