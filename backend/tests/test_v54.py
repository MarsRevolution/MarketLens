import os
import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime

from app.routers import strategy as api
from app.strategy import evidence, monitor, research
from app.strategy.snapshot import digest, visible


DAY = "2026-08-27"
STAMP = DAY+"T14:59:59+08:00"
LOAN = "铂科新材(300811.SZ)获招商银行深圳分行不超1.8亿元股票回购专项贷款承诺"


def event(title, **kwargs):
    return dict(dict(id="E1", version_id="V1", type="buyback", subject="招商银行",
                     title=title, quote=title, published_at=STAMP, version_effective_at=STAMP,
                     seen_at=STAMP, effective_weight=.2, sentiment=1), **kwargs)


class Qualification(unittest.TestCase):
    def test_roles(self):
        loan = event(LOAN)
        bank = evidence.attribution(loan,"600036","招商银行")
        self.assertEqual((bank["actor"],bank["lender"],bank["reason"]),("300811","600036","ACTOR_MISMATCH"))
        issuer = evidence.attribution(loan,"300811","铂科新材")
        self.assertEqual((issuer["actor"],issuer["decision"]),("300811","accept"))
        other = event("铂科新材(300811.SZ)拟回购股份，招商银行提供服务")
        self.assertEqual(evidence.attribution(other,"600036","招商银行")["decision"],"exclude")

    def test_dedup_and_stage(self):
        e = event("招商银行拟回购股份",stage="plan")
        row = dict(code="600036",name="招商银行",date=DAY,bar={},
                   events=[e,dict(e,version_id="V2"),dict(e,version_id="V3",stage="done")],
                   forecast=dict(mu=.01,sigma=.01,p_kit=.5))
        before = digest(row)
        filtered = evidence.select(row,"strict")
        self.assertEqual([x["version_id"] for x in filtered["events"]],["V1","V3"])
        duplicate = filtered["evidence_manifest"]["events"][1]
        self.assertEqual((duplicate["reasons"],duplicate["representative"]),(["DUPLICATE"],"V1"))
        self.assertEqual(digest(row),before)

    def test_cutoff(self):
        e = event(LOAN)
        self.assertTrue(visible(e,DAY,True))
        for field in ("published_at","seen_at","available_at","version_effective_at"):
            for value in (DAY,DAY+"T07:00:00Z","invalid"):
                with self.subTest(field=field,value=value):
                    self.assertFalse(visible(dict(e,**{field:value}),DAY,True))
        self.assertFalse(visible(dict(e,time_precision="date"),DAY,True))
        late = dict(e,seen_at="2026-12-19T08:00:00+08:00")
        self.assertTrue(visible(late,DAY))
        self.assertFalse(visible(late,DAY,True))

    def test_schedule(self):
        now = datetime.fromisoformat(DAY+"T14:35:00+08:00")
        accounts = {"B":monitor.schedule(now,"交易日",{"open"},False),
                    "A":monitor.schedule(now,"交易日",{"open"}),
                    "C":monitor.schedule(now,"交易日",set(),pending=True)}
        self.assertEqual(monitor.earliest(accounts),"A · 14:35 资讯观察")
        self.assertEqual(monitor.earliest(dict(reversed(accounts.items()))),monitor.earliest(accounts))
        self.assertIsNone(accounts["C"]["next_phase"])
        for state in ("休市","日历待核实"):
            self.assertEqual(monitor.schedule(now,state,set())["blocked_by"],state)

    def test_pair_requires_same_window(self):
        base = dict(config={"start":DAY},engine_version="1",data_hash="1",model_version="1",
                    rules={},days=[dict(date=DAY)])
        pair = research.compare(base,dict(base,config={"start":"2026-08-26"}))
        self.assertEqual(pair["blocked_by"],["start"])
        self.assertNotIn("delta",pair)

    def test_receipts_do_not_infer_fills(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            db.executescript(monitor.SCHEMA+"CREATE TABLE forward_log(plan,code,day,phase,payload);")
            def write(day,phase,results):
                db.execute("INSERT INTO forward_log VALUES('plan','600036',?,?,?)",
                           (day,phase,json.dumps(dict(results=results))))
            order = dict(order_id=DAY+"-BUY")
            write(DAY,"close",dict(A=dict(pending=None),B=dict(pending=order),C=dict(pending=order)))
            write("2026-08-28","open",dict(A=dict(execution=None),B=dict(execution=order),C=dict(execution=None)))
            receipts = monitor.receipts(db,{"id":"plan"},"600036")
            checks = receipts[-1]["reconciliation"]
            self.assertEqual([checks[k]["status"] for k in "ABC"],["no_order","matched","mismatch"])
            self.assertIn("heartbeat",receipts[-1]["missing"])


@unittest.skipUnless(os.getenv("V5_HISTORY"),"Requires archived KiT batches")
class Archive(unittest.TestCase):
    def test_strict_original(self):
        stocks = api.source(api.BATCH)
        events = [(e,r["date"]) for rows in stocks.values() for r in rows for e in r["events"]]
        self.assertEqual(len(events),2815)
        self.assertFalse(any(visible(e,d,True) for e,d in events))
        result = api.run(stocks["600036"],api.Config(visibility_mode="strict"))
        self.assertEqual(result["trade_stats"]["buy_signals"],0)
        self.assertTrue(all(d["signal"]["S"] is None for d in result["days"]))

    def test_loan_counterfactual(self):
        cfg = api.Config(batch="free-f2d2edeb8649415a69deec3d5d6f")
        rows = api.source(cfg.batch)[cfg.code]
        old = api.run(rows,cfg.model_copy(update={"role_policy":"archived"}))
        new = api.run(rows,cfg)
        self.assertAlmostEqual(old["metrics"]["net"],.022021,places=6)
        self.assertAlmostEqual(new["metrics"]["net"],.012423,places=6)
        self.assertEqual(new["qualification"]["exclusions"],{"ACTOR_MISMATCH":10})
        self.assertEqual([(d["date"],d["signal"]["signal"]) for d in new["days"]
                          if d["signal"]["signal"]!="HOLD"],[("2026-08-31","BUY"),("2026-09-03","SELL")])
        for left,right in zip(old["days"],new["days"]):
            a,b = left["snapshot"],right["snapshot"]
            self.assertEqual((a["bar"],a["path_hash"]),(b["bar"],b["path_hash"]))
            self.assertEqual([e for e in a["events"] if e["id"]!="Eb39c87cadc32bbe0"],b["events"])
            if left["date"]==DAY:
                self.assertEqual((left["signal"]["signal"],right["signal"]["signal"]),("BUY","HOLD"))
