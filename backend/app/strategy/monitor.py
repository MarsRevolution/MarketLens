"""Derive status from committed phases. Reading a dashboard never polls a provider."""
from datetime import datetime, time
import json
from ..providers import market_bars

SCHEMA = """
CREATE TABLE IF NOT EXISTS paper_calendar(day TEXT PRIMARY KEY,state TEXT,stamp TEXT);
CREATE TABLE IF NOT EXISTS paper_beats(day TEXT,plan TEXT,first_at TEXT,last_at TEXT,ticks INTEGER,
 PRIMARY KEY(day,plan));
"""
NAMES = {"open":"开盘","observe":"资讯观察","archive":"收盘归档","close":"收盘结算"}
STATES = {"LOCKED":"版本锁定","REVIEW":"缺口待复核","PAUSED":"已暂停","ARCHIVED":"已封存"}


def calendar(now,sessions):
    day = now.date().isoformat()
    if day in sessions:
        return "交易日"
    return "休市" if now.weekday()>=5 or sessions and sessions[-1]>day else "日历待核实"


def schedule(now,calendar_state,done,needs_news=True,attempts=0,blocked=None,pending=False):
    def result(phase=None,start=None,end=None,message=None):
        def stamp(t):
            return now.replace(hour=t[0],minute=t[1],second=0,microsecond=0).isoformat() if t else None
        return dict(next_phase=phase,window_start=stamp(start),deadline=stamp(end),
                    calendar_state=calendar_state,blocked_by=message,
                    next_due=message or f"{start[0]:02}:{start[1]:02} {NAMES[phase]}")
    clock = now.time()
    if blocked or calendar_state!="交易日":
        return result(message=blocked or calendar_state)
    if "close" in done:
        return result(message="今日已结算，等待下一确认交易日")
    if "open" not in done:
        if clock>=time(15,1) or pending and clock>time(9,45):
            return result(message="开盘缺口待复核")
        return result("open",(9,31),(9,45))
    if needs_news and "observe" not in done and attempts<3 and clock<time(14,59):
        return result("observe",(14,35),(14,59))
    if "archive" not in done:
        return result("archive",(15,1),(15,30)) if clock<time(15,30) else result(message="归档缺口待复核")
    return result("close",(15,30))


def status(db,plan,code,last,complete=False,gap=False):
    now = market_bars.clock()
    day = now.date().isoformat()
    cal = db.execute("SELECT state FROM paper_calendar WHERE day=?",(day,)).fetchone()
    beat = plan["heartbeat_at"]
    age = max(0,int((now-datetime.fromisoformat(beat)).total_seconds())) if beat else None
    plan.update(heartbeat_age_s=age,server_time=now.isoformat())
    idx = (plan["id"],code,day)
    phases = {r[0]:r[1] for r in db.execute(
        "SELECT phase,status FROM phase_runs WHERE plan=? AND code=? AND day=?",idx)}
    attempts = db.execute("SELECT count(*) FROM phase_attempts WHERE plan=? AND code=? AND day=? AND phase='observe'",idx).fetchone()[0]
    state = "REVIEW" if gap and plan["state"]=="RUNNING" else plan["state"]
    why = STATES.get(state)
    if not why:
        if complete:
            why = "窗口已结束"
        elif not plan["scheduler_enabled"]:
            why = "调度未启用"
        elif age is None or age>240:
            why = "未见心跳" if age is None else "心跳过期，可能离线"
        elif day<=plan["registered"][:10]:
            why = "登记后首个确认交易日生效"
    pending = bool(last and any(v["book"].get("pending") for v in last["results"].values()))
    done = {k for k,v in phases.items() if v=="DONE"}
    return dict(stages=phases,heartbeat_age_s=age,**schedule(now,cal[0] if cal else calendar(now,[]),done,
                plan.get("config",{}).get("strategy")!="A",attempts,why,pending))


def earliest(accounts):
    active = sorted((a["window_start"],code,a["next_due"]) for code,a in accounts.items() if a["window_start"])
    return active[0][1]+" · "+active[0][2] if active else " / ".join(sorted({a["next_due"] for a in accounts.values()}))


def receipts(db,plan,code):
    # Only operational observations are exported. No simulated tick can sign off A06.
    key = plan["id"]
    table = "paper_journal" if plan.get("personal") else "forward_log"
    days = {}
    for day,phase,payload in db.execute(f"SELECT day,phase,payload FROM {table} WHERE plan=? AND code=? ORDER BY day",(key,code)):
        days.setdefault(day,{})[phase] = json.loads(payload)
    beats = {r["day"]:dict(r) for r in db.execute("SELECT * FROM paper_beats WHERE plan=?",(key,))}
    required = {"open","archive","close"}
    if plan.get("config",{}).get("strategy")!="A":
        required.add("observe")
    result = []
    previous = None
    for day in sorted(days.keys() | beats.keys()):
        record = days.get(day,{})
        close = record.get("close",{}).get("results",{})
        opened = record.get("open",{}).get("results",{})
        calendar_row = db.execute("SELECT state FROM paper_calendar WHERE day=?",(day,)).fetchone()
        calendar_state = calendar_row[0] if calendar_row else "日历待核实"
        if not record and calendar_state!="交易日":
            continue
        missing = required-record.keys()
        if day not in beats:
            missing.add("heartbeat")
        checks = {}
        if previous:
            for arm,order in previous["pending"].items():
                execution = opened.get(arm,{}).get("execution")
                expected = (order or {}).get("order_id")
                actual = (execution or {}).get("order_id")
                status = "missing" if arm not in opened else "mismatch" if expected!=actual else "matched" if expected else "no_order"
                checks[arm] = dict(source_day=previous["day"],expected=expected,actual=actual,status=status)
        result.append(dict(day=day,calendar_state=calendar_state,heartbeat=beats.get(day),missing=sorted(missing),reconciliation=checks,
                     timestamps={phase:entry.get("stamp") for phase,entry in record.items()},
                     risks={k:v.get("risk_events") for k,v in close.items()},
                     sources=record.get("observe",{}).get("sources"),phases=sorted(record),
                     orders={k:v.get("execution") for k,v in opened.items()},
                     pending={k:v.get("pending") for k,v in close.items()},
                     excluded={k:v.get("exclusion_reasons",[]) for k,v in close.items()}))
        if close:
            previous = result[-1]
    return result
