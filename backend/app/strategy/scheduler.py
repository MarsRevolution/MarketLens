import json
import logging
import os
import time
from concurrent.futures import ThreadPoolExecutor

from app.providers import market_bars
from . import phases, alerts, monitor
from .risk import event

LOG = logging.getLogger(__name__)


def process(plan,code,now,sessions):
    from .forward import advance
    stamp = market_bars.clock()
    if stamp.date()!=now.date():
        return
    now = stamp
    day = now.date().isoformat()
    with phases.database() as db:
        if db.execute("""SELECT 1 FROM risk_events WHERE account=? AND symbol=? AND segment='gap'
                         AND state IN ('OPEN','ONGOING')""",(plan["id"],code)).fetchone():
            return
    try:
        if day not in sessions:
            message = monitor.calendar(now,sessions)
        else:
            message = advance(plan,code,day,now,sessions)
    except Exception as exc:
        message = "待核验 · "+type(exc).__name__
    if message:
        with phases.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if phases.control(db,plan)!=("RUNNING",plan["revision"]):
                return
            phases.health(db,plan["id"],code,message)
            if message.startswith("待复核"):
                scope = "personal" if plan.get("personal") else "fixed"
                alerts.record(db,scope,plan["id"],code,"gap",day,[event("DATA_GAP",message)],"gap")


def cycle(pool=None):
    from .forward import compatibility
    now = market_bars.clock()
    with phases.database() as db:
        db.execute("INSERT OR REPLACE INTO scheduler_heartbeat VALUES(1,?)",(now.isoformat(),))
        plans = [json.loads(r[0]) for r in db.execute("SELECT payload FROM forward_plan WHERE id=?",(phases.active(db),))]
        plans.extend(json.loads(r[0]) for r in db.execute("SELECT payload FROM paper_plans WHERE state!='ARCHIVED'"))
        for plan in plans:
            plan["state"],plan["revision"] = phases.control(db,plan)
    sessions = None
    for plan in plans:
        if plan["state"]=="ARCHIVED":
            continue
        check = compatibility(plan)
        personal = plan.get("personal")
        enabled = os.getenv("V53_PERSONAL_SCHEDULER","0")=="1" if personal else os.getenv("V5_SCHEDULER","1")=="1"
        items = []
        if check["compatibility"]!="compatible":
            items.append(event("PROTOCOL_CHANGED","、".join(x["label"] for x in check["diff"]),diff=check["diff"]))
        day = now.date().isoformat()
        with phases.database() as db:
            db.execute("BEGIN IMMEDIATE")
            if phases.control(db,plan)!=(plan["state"],plan["revision"]):
                continue
            alerts.record(db,"personal" if personal else "fixed",plan["id"],
                          plan["config"]["code"] if personal else "五股","protocol",day,items,"protocol")
        if not enabled or plan["state"]!="RUNNING" or items:
            continue
        if sessions is None:
            try:
                sessions = market_bars.trading_dates() if now.weekday()<5 else []
            except Exception:
                sessions = []
            with phases.database() as db:
                db.execute("INSERT OR REPLACE INTO paper_calendar VALUES(?,?,?)",(day,monitor.calendar(now,sessions),now.isoformat()))
        with phases.database() as db:
            db.execute("""INSERT INTO paper_beats VALUES(?,?,?,?,1) ON CONFLICT(day,plan)
                          DO UPDATE SET last_at=excluded.last_at,ticks=ticks+1""",(day,plan["id"],now.isoformat(),now.isoformat()))
        for code in [plan["config"]["code"]] if personal else plan["settings"]["codes"]:
            if pool:
                pool.submit(process,plan,code,now,sessions)
            else:
                process(plan,code,now,sessions)


def loop():
    with ThreadPoolExecutor(max_workers=8) as pool:
        while True:
            try:
                cycle(pool)
            except Exception:
                LOG.exception("paper cycle failed")
            time.sleep(120)
