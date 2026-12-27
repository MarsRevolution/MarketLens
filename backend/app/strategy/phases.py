"""Shared durable scheduler. No provider calls while holding SQLite write locks."""
import json
import time
from contextlib import closing, contextmanager
from app.analysis import history_store
from app.providers import market_bars
from . import alerts, monitor, evidence
from .snapshot import digest
from .risk import event, execution_risks

SCHEMA = monitor.SCHEMA + evidence.SCHEMA + alerts.SCHEMA + """
CREATE TABLE IF NOT EXISTS forward_plan(id TEXT PRIMARY KEY, payload TEXT NOT NULL, paused INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS forward_log(plan TEXT,code TEXT,day TEXT,phase TEXT,payload TEXT NOT NULL,
 PRIMARY KEY(plan,code,day,phase));
CREATE TABLE IF NOT EXISTS forward_health(plan TEXT,code TEXT,message TEXT,stamp TEXT,PRIMARY KEY(plan,code));
CREATE TABLE IF NOT EXISTS active_forward(slot INTEGER PRIMARY KEY,id TEXT);
INSERT OR IGNORE INTO active_forward SELECT 1,id FROM forward_plan ORDER BY rowid DESC LIMIT 1;
CREATE TABLE IF NOT EXISTS forward_state(id TEXT PRIMARY KEY,revision INTEGER,archived INTEGER);
CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,hash TEXT,result TEXT);
CREATE TABLE IF NOT EXISTS paper_plans(id TEXT PRIMARY KEY,payload TEXT,state TEXT,revision INTEGER);
CREATE TABLE IF NOT EXISTS paper_journal(plan TEXT,code TEXT,day TEXT,phase TEXT,payload TEXT,
 PRIMARY KEY(plan,code,day,phase));
CREATE TABLE IF NOT EXISTS phase_runs(plan TEXT,code TEXT,day TEXT,phase TEXT,lease INTEGER,expires REAL,
 status TEXT,input_hash TEXT,PRIMARY KEY(plan,code,day,phase));
CREATE TABLE IF NOT EXISTS phase_attempts(plan TEXT,code TEXT,day TEXT,phase TEXT,lease INTEGER,stamp TEXT,
 status TEXT,detail TEXT,PRIMARY KEY(plan,code,day,phase,lease));
CREATE TABLE IF NOT EXISTS scheduler_heartbeat(slot INTEGER PRIMARY KEY,stamp TEXT);
"""


@contextmanager
def database():
    with closing(history_store.db()) as db, db:
        db.executescript(SCHEMA)
        yield db


def active(db):
    row = db.execute("SELECT id FROM active_forward WHERE slot=1").fetchone()
    return row[0] if row else None


def heartbeat(db):
    row = db.execute("SELECT stamp FROM scheduler_heartbeat WHERE slot=1").fetchone()
    return row[0] if row else None


def control(db,plan):
    key = plan["id"]
    if plan.get("personal"):
        return tuple(db.execute("SELECT state,revision FROM paper_plans WHERE id=?",(key,)).fetchone())
    row = db.execute("""SELECT paused,coalesce(revision,0),archived FROM forward_plan
                        LEFT JOIN forward_state USING(id) WHERE id=?""",(key,)).fetchone()
    return ("ARCHIVED" if row[2] or key!=active(db) else "PAUSED" if row[0] else "RUNNING",row[1])


def records(db,key,code,phase,personal=False):
    table = "paper_journal" if personal else "forward_log"
    return [json.loads(r[0]) for r in db.execute(
        f"SELECT payload FROM {table} WHERE plan=? AND code=? AND phase=? ORDER BY day",(key,code,phase))]


def attempts(db,key,code=None):
    rows = db.execute("""SELECT * FROM phase_attempts WHERE plan=? AND (? IS NULL OR code=?)
                         ORDER BY stamp, rowid""",(key,code,code))
    return [dict(r,detail=json.loads(r["detail"])) for r in rows]


def health(db,key,code,message):
    db.execute("INSERT OR REPLACE INTO forward_health VALUES(?,?,?,?)",
               (key,code,message,market_bars.clock().isoformat()))


def run_phase(plan,code,day,phase,build):
    key = plan["id"]
    idx = (key,code,day,phase)
    personal = plan.get("personal",False)
    table = "paper_journal" if personal else "forward_log"
    where = " WHERE plan=? AND code=? AND day=? AND phase=?"
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        state,rev = control(db,plan)
        if state!="RUNNING" or rev!=plan.get("revision",0):
            return None
        done = db.execute(f"SELECT payload FROM {table}"+where,idx).fetchone()
        if done:
            return json.loads(done[0])
        prev = db.execute("SELECT * FROM phase_runs"+where,idx).fetchone()
        if prev and prev["expires"]>time.time():
            return None
        if prev and prev["status"]=="BUSY":
            db.execute("UPDATE phase_attempts SET status='EXPIRED'"+where+" AND lease=?",(*idx,prev["lease"]))
        lease = 1 if not prev else prev["lease"]+1
        db.execute("INSERT OR REPLACE INTO phase_runs VALUES(?,?,?,?,?,?,'BUSY',NULL)",
                   (*idx,lease,time.time()+ (720 if phase=="close" else 115)))
        db.execute("INSERT INTO phase_attempts VALUES(?,?,?,?,?,?,'BUSY','{}')",
                   (*idx,lease,market_bars.clock().isoformat()))
    try:
        value = build()
        good = not value.get("failed")
        payload = json.dumps(value,ensure_ascii=False,allow_nan=False)
        detail = value if phase=="observe" else {"late":value.get("late",False)}
        if phase=="close":
            detail.update(input_hash=value["row"].get("input_hash"),sample_id=value["row"].get("sample_id"))
    except Exception as exc:
        good = False
        detail = {"error":str(exc)[:120] if isinstance(exc,ValueError) and not any(
            x in str(exc) for x in ("/","\\","KiT 推理失败")) else type(exc).__name__}
    from .forward import compatibility
    compatible = compatibility(plan)["compatibility"]=="compatible"
    with database() as db:
        db.execute("BEGIN IMMEDIATE")
        owner = db.execute("SELECT lease,expires FROM phase_runs"+where,idx).fetchone()
        valid = compatible and owner[0]==lease and owner[1]>=time.time() and control(db,plan)==("RUNNING",rev)
        status = "STALE" if not valid else "DONE" if good else "FAILED"
        db.execute("UPDATE phase_attempts SET status=?,detail=?"+where+" AND lease=?",
                   (status,json.dumps(detail),*idx,lease))
        if owner[0]==lease:
            db.execute("UPDATE phase_runs SET status=?,expires=0,input_hash=?"+where,
                       (status,digest(value) if good else None,*idx))
        if not valid:
            return None
        scope = "personal" if personal else "fixed"
        if not good:
            message = detail.get("error","必要资讯源未完成")
            health(db,key,code,"待核验 · "+message)
            alerts.record(db,scope,key,code,phase,day,[event("DATA_GAP",message,
                          effects=["BLOCK_ENTRY"] if phase=="observe" else ["BLOCK_"+phase.upper()])],phase+str(lease))
            return None
        db.execute(f"INSERT INTO {table} VALUES(?,?,?,?,?)",(*idx,payload))
        if phase=="close" and "evidence_manifest" in value["row"]:
            evidence.record(db,[value["row"]])
        alerts.record(db,scope,key,code,phase,day,[],phase)
        for group,result in value.get("results",{}).items():
            items = result.get("risk_events",[]) if phase=="close" else execution_risks(result["execution"])
            alerts.record(db,scope,key,code,group+"-"+phase,day,
                          [x for x in items if phase!="close" or x["code"] not in ("LOT_SHORT","EXEC_BLOCK")],phase)
        health(db,key,code,{"open":"开盘已处理","observe":"资讯观察完成","archive":"日线已归档","close":"已完成收盘结算"}[phase])
        return value
