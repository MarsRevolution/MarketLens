"""Risk episodes are append-only observations with separate read receipts."""
import json
from .snapshot import digest
from app.providers.market_bars import clock

SCHEMA = """
CREATE TABLE IF NOT EXISTS risk_events(
 id TEXT PRIMARY KEY,scope TEXT,account TEXT,symbol TEXT,segment TEXT,kind TEXT,object TEXT,
 first_day TEXT,last_day TEXT,state TEXT,ack_at TEXT,actor TEXT,resolved_at TEXT,archived_at TEXT);
CREATE INDEX IF NOT EXISTS risk_owner ON risk_events(account,symbol,segment,state,last_day);
CREATE TABLE IF NOT EXISTS risk_occurrences(
 event TEXT,day TEXT,phase TEXT,payload TEXT,PRIMARY KEY(event,day,phase));
"""


def record(db,scope,account,symbol,segment,day,items,phase="close"):
    args = (account,symbol,segment)
    current = {(r["kind"],r["object"]):r for r in db.execute(
        """SELECT * FROM risk_events WHERE account=? AND symbol=? AND segment=?
        AND state IN ('OPEN','ONGOING')""",args)}
    for item in items:
        kind = item["code"]
        obj = item["details"].get("order_id","")
        prev = current.pop((kind,obj),None)
        eid = prev["id"] if prev else digest([scope,*args,kind,obj,day,phase])
        db.execute("""INSERT OR IGNORE INTO risk_events VALUES(?,?,?,?,?,?,?,?,?,'OPEN',NULL,NULL,NULL,NULL)""",
                   (eid,scope,*args,kind,obj,day,day))
        if db.execute("INSERT OR IGNORE INTO risk_occurrences VALUES(?,?,?,?)",
                      (eid,day,phase,json.dumps(item,ensure_ascii=False))).rowcount and prev:
            db.execute("UPDATE risk_events SET last_day=?,state='ONGOING' WHERE id=?",(day,eid))
    for prev in current.values():
        if prev["kind"]!="DD_LOCK":
            db.execute("UPDATE risk_events SET state='RESOLVED',resolved_at=? WHERE id=?",(day,prev["id"]))


def archive(db,key):
    db.execute("""UPDATE risk_events SET state='ARCHIVED',archived_at=? WHERE account=?
                  AND state IN ('OPEN','ONGOING')""",(clock().isoformat(),key))


def events(db,account=None,scope=None):
    sql = """SELECT * FROM risk_events WHERE (? IS NULL OR account=?) AND (? IS NULL OR scope=?)
             ORDER BY last_day DESC,id"""
    for row in db.execute(sql,(account,account,scope,scope)):
        details = [dict(json.loads(r["payload"]),date=r["day"],phase=r["phase"]) for r in db.execute(
            "SELECT * FROM risk_occurrences WHERE event=? ORDER BY day,phase",(row["id"],))]
        yield {**details[-1],**dict(row),"count":len(details),"occurrences":details}
