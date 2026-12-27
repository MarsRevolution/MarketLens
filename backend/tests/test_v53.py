import json
import os
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from threading import Event
from unittest.mock import patch
from fastapi import HTTPException

from app.analysis import history_store
from app.routers import paper, strategy
from app.strategy import daily, forward, phases, plans, risk, scheduler
from app.strategy.decision import Config
from app.strategy.ledger import run
from app.strategy.walk import compare


def row(day):
    return dict(date=day,code="600036",name="招商银行",index=100,p=.6,p0=.6,S=.3,D=0,I=.2,
                sigma=.01,events=[],bar=dict(trade_date=day,open=10,low=9,high=11,close=10,volume=100,
                                            lower=9,upper=11,corporate_action="no"))


class Accounting(unittest.TestCase):
    def test_cents(self):
        for capital in (100000,10000000):
            for pct in (5,8):
                for diff in (-.01,0,.01):
                    result = risk.drawdown(capital*(100-pct)/100+diff,capital*100)
                    self.assertEqual(bool(result["lock"]),pct==8 and diff<=0)
                    self.assertEqual(result["half"],pct==5 and diff<=0 or pct==8 and diff>0)
        self.assertEqual(risk.cents(1.005),101)

    def test_recovery_retains_lock_and_pending_exit(self):
        rows = [row(f"2026-01-0{i}") for i in range(1,6)]
        rows[1]["bar"]["close"]=9.2
        rows[2]["bar"]["volume"]=0
        rows[3]["bar"]["suspended"]=True
        cfg = Config(start=rows[0]["date"],end=rows[-1]["date"],cap=1,commission=0,transfer=0,tax=0,slip=0)
        data = run(rows,cfg)
        a,b,c,d,e = data["days"]
        self.assertEqual(b["signal"]["signal"],"SELL")
        self.assertEqual(c["signal"]["signal"],"HOLD")
        self.assertEqual(c["pending"]["order_id"],d["pending"]["order_id"])
        self.assertEqual(e["execution"]["quantity"],10000)
        self.assertEqual(e["lock"],b["lock"])
        self.assertEqual(e["signal"]["signal"],"HOLD")
        self.assertTrue(data["benchmarks"]["hold"]["available"])
        self.assertEqual(data["benchmarks"]["hold"]["net"],0)
        self.assertEqual(data["trade_stats"]["orders"],2)

    def test_semantics(self):
        r=row("2026-01-01")
        r["S"]=None
        items=risk.evaluate(r,Config(),risk.drawdown(95000,10000000),dict(swarm={"polar":.75}),None)
        self.assertEqual([i["code"] for i in items],["DD_HALF","SENTIMENT_MISSING","POLAR_HIGH"])
        self.assertIsNone(items[1]["actual"])
        self.assertNotIn("回撤",items[1]["resolution"])
        self.assertEqual(items[2]["actual"],.75)

    def test_folds(self):
        rows=[row(str(i)) for i in range(125)]
        self.assertEqual(compare(rows[:123])["reason_code"],"INSUFFICIENT_SESSIONS")
        self.assertEqual(compare(rows)["valid_folds"],1)
        rows[-1]["bar"]["corporate_action"]="unknown"
        self.assertEqual(compare(rows)["reason_code"],"UNRESOLVED_ACTION")


class Simulation(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        def mock(obj,name,**kw):
            patcher=patch.object(obj,name,**kw)
            self.addCleanup(patcher.stop)
            return patcher.start()
        mock(history_store,"DB_PATH",new=Path(tmp.name)/"lab.db")
        self.clock=mock(forward.market_bars,"clock",return_value=datetime.fromisoformat("2026-01-04T18:00:00+08:00"))
        mock(forward.kit_adapter,"environment",return_value=True)
        mock(forward,"training",return_value={code:dict(weights={},cases=[],target=.01) for code in forward.POOL})
        self.days=["2026-01-05","2026-01-06","2026-01-07"]
        self.calendar=mock(forward.market_bars,"trading_dates",return_value=self.days)
        self.original_opening=forward.opening_bar
        self.market=mock(forward,"opening_bar",side_effect=lambda c,d,p:row(d)["bar"])
        self.fetch=mock(daily.intel,"fetch",return_value=dict(fetched=0,errors=[]))
        mock(daily,"archive",side_effect=lambda c,d,o:dict(day=d,index=100,bar=row(d)["bar"]))
        mock(forward,"frozen",side_effect=lambda c,d,b,i:row(d))
        mock(plans,"probe",return_value=[])
        self.rows=[dict(row(d),model_version=forward.kit_adapter.MODEL_VERSION) for d in self.days]
        mock(strategy,"source",return_value={"600036":self.rows})
        env=patch.dict(os.environ,V53_PERSONAL_SCHEDULER="1",V5_SCHEDULER="1")
        env.start()
        self.addCleanup(env.stop)

    def source(self):
        data=strategy.create(Config(start=self.days[0],end=self.days[-1],cap=.30))
        return paper.Source(source_run_id=data["run_id"],config_hash=data["config_hash"])

    def test_unverified_model_cannot_register(self):
        self.rows[0].pop("model_version")
        info=paper.preflight(self.source())
        self.assertFalse(info["available"])
        self.assertIn("当前 KiT", "".join(info["errors"]))

    def create(self,name="one"):
        src=self.source()
        info=paper.preflight(src)
        req=paper.NewPlan(**src.model_dump(),name=name,request_key=name,accept_strict=True,preview_hash=info["preview_hash"])
        result=paper.create(req)
        self.assertEqual(result["id"],paper.create(req)["id"])
        return result

    def tick(self,i,hour):
        self.clock.return_value=datetime.fromisoformat(self.days[i]+"T"+hour+":00+08:00")
        scheduler.cycle()

    def test_protocol(self):
        registered=forward.register()
        old=forward.protocol()
        with patch.object(forward,"protocol",return_value=dict(old,code_hash="changed")):
            self.assertEqual(paper.forward_status()["state"],"LOCKED")
            self.tick(0,"09:32")
            self.market.assert_not_called()
            preview=paper.preview()
            req=paper.Registration(**preview,request_key="next")
            new=paper.register(req)
            self.assertNotEqual(new["id"],registered)
            self.assertEqual(paper.register(req)["id"],new["id"])
            self.assertEqual(paper.forward_status(registered)["state"],"ARCHIVED")
            with self.assertRaises(HTTPException):
                paper.register(req.model_copy(update={"request_key":"stale"}))
        with patch.object(forward.kit_adapter,"environment",side_effect=ValueError):
            self.assertEqual(paper.forward_status()["compatibility"],"unknown")

    def test_account_retry_close_and_gap(self):
        p=self.create()
        key=p["id"]
        self.assertIsNone(p["current"])
        self.assertGreater(strategy.get_run(p["source_run_id"])["days"][-1]["shares"],0)
        self.fetch.side_effect=[dict(fetched=1,errors=["巨潮资讯公告: TimeoutError"]),dict(fetched=0,errors=[])]
        for h in ["09:31","14:35","14:38","15:01","15:30","15:32"]:
            self.tick(0,h)
        self.assertEqual(self.fetch.call_args.kwargs["only"],["巨潮资讯公告"])
        self.assertEqual(paper.detail(key)["current"]["pending"]["weight"],.30)
        self.tick(1,"09:32")
        self.tick(1,"09:33")
        p=paper.detail(key)
        self.assertEqual(len(p["opens"]),2)
        self.assertEqual(p["current"]["book"]["shares"],2900)
        self.assertTrue(p["valuation"]["eligible"])
        self.assertEqual(paper.forward_status()["id"],None)
        self.tick(2,"09:32")
        p=paper.detail(key)
        self.assertEqual(p["state"],"REVIEW")
        self.assertEqual(p["current"]["book"]["shares"],2900)

    def test_outage(self):
        key=self.create()["id"]
        self.fetch.side_effect=TimeoutError()
        for h in ["09:31","14:35","14:37","14:39","14:41","15:01","15:31"]:
            self.tick(0,h)
        p=paper.detail(key)
        self.assertEqual(self.fetch.call_count,3)
        self.assertIsNone(p["current"]["pending"])
        self.assertFalse(p["current"]["eligible"])
        self.assertEqual(p["current"]["exclusion_reasons"],["NO_OBSERVATION"])
        self.assertNotIn("observe",[a["phase"] for a in p["attempts"] if a["status"]=="DONE"])

    def test_pause_calendar(self):
        key=self.create()["id"]
        def change(op,n):
            return paper.change(key,paper.Action(action=op,expected_revision=n))
        change("pause",1)
        with self.assertRaises(HTTPException):
            change("resume",1)
        self.tick(0,"09:31")
        self.market.assert_not_called()
        change("resume",2)
        self.calendar.side_effect=TimeoutError()
        self.tick(0,"09:32")
        self.assertIn("日历",paper.detail(key)["health"]["message"])
        self.calendar.side_effect=None
        self.tick(0,"09:33")
        self.assertEqual(len(paper.detail(key)["opens"]),1)
        change("archive",3)
        with self.assertRaises(HTTPException):
            change("resume",4)

    def test_lease_takeover(self):
        p=self.create()
        started,release=Event(),Event()
        def run_task(fn):
            return phases.run_phase(p,"600036",self.days[0],"open",fn)
        def slow():
            started.set()
            release.wait(4)
            return dict(day=self.days[0],marker="old")
        with ThreadPoolExecutor(max_workers=2) as pool:
            stale=pool.submit(run_task,slow)
            self.assertTrue(started.wait(3))
            self.assertIsNone(run_task(slow))
            with phases.database() as db:
                db.execute("UPDATE phase_runs SET expires=0")
            run_task(lambda:dict(day=self.days[0],marker="new"))
            release.set()
            self.assertIsNone(stale.result())
        self.assertEqual(run_task(slow)["marker"],"new")
        with phases.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM paper_journal").fetchone()[0],1)

    def test_rollback(self):
        p=self.create()
        with phases.database() as db:
            db.execute("""CREATE TRIGGER abort_phase AFTER INSERT ON paper_journal
                          BEGIN SELECT raise(ABORT,'test'); END""")
        with self.assertRaises(sqlite3.IntegrityError):
            daily.advance(p,"600036",self.days[0],datetime.fromisoformat(self.days[0]+"T09:32:00+08:00"),self.days)
        with phases.database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM paper_journal").fetchone()[0],0)
            db.execute("DROP TRIGGER abort_phase")
            db.execute("UPDATE phase_runs SET expires=0")
        self.tick(0,"09:33")
        self.assertEqual(len(paper.detail(p["id"])["opens"]),1)

    def test_receipt(self):
        self.rows[0]["S"]=self.rows[1]["S"]=None
        src=self.source()
        with self.assertRaises(HTTPException):
            strategy.account(strategy.NewAccount(run_id=src.source_run_id,config_hash="bad"))
        key=strategy.account(strategy.NewAccount(run_id=src.source_run_id,config_hash=src.config_hash))["id"]
        event=paper.risks(scope="history",account=key)["items"][0]
        receipt=paper.ack(event["id"])
        self.assertEqual(paper.ack(event["id"]),receipt)
        self.assertIn("BLOCK_ENTRY",strategy.step(key,strategy.Step(cursor=0))["day"]["effects"])
        strategy.step(key,strategy.Step(cursor=1))
        saved=paper.risks(scope="history",account=key)["items"][0]
        self.assertEqual((saved["count"],saved["state"]),(2,"RESOLVED"))

    def test_conflict(self):
        with patch.object(forward,"quote",return_value=dict(row(self.days[0])["bar"],pre_close=10,limit_source="test")),patch.dict(os.environ,TUSHARE_TOKEN="test"),patch.object(forward,"limits",return_value={self.days[0]:dict(lower=9,upper=12)}):
            with phases.database() as db:
                db.execute(forward.TABLE)
            with self.assertRaises(ValueError):
                self.original_opening("600036",self.days[0],None)
            with phases.database() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM execution_data").fetchone()[0],0)

    def test_late_observation_and_missed_open(self):
        key=self.create()["id"]
        self.tick(0,"09:55")
        self.tick(0,"14:59")
        self.fetch.assert_not_called()
        self.tick(0,"15:05")
        self.tick(0,"15:30")
        first=paper.detail(key)["current"]
        self.assertEqual(first["exclusion_reasons"],["LATE_OPEN","NO_OBSERVATION"])
        self.assertIsNone(first["pending"])
        for h in ["09:31","14:36","15:01","15:30"]:
            self.tick(1,h)
        self.assertEqual(paper.detail(key)["current"]["pending"]["side"],"BUY")
        self.tick(2,"09:46")
        self.assertEqual(paper.detail(key)["state"],"REVIEW")
        self.assertEqual(len(paper.detail(key)["opens"]),2)

    def test_pending_phase_cancelled_by_pause(self):
        p=self.create()
        started,release=Event(),Event()
        def delayed(*args):
            started.set()
            release.wait(4)
            return row(self.days[0])["bar"]
        self.market.side_effect=delayed
        with ThreadPoolExecutor(max_workers=1) as pool:
            work=pool.submit(self.tick,0,"09:32")
            self.assertTrue(started.wait(3))
            paper.change(p["id"],paper.Action(action="pause",expected_revision=1))
            release.set()
            work.result()
        self.assertFalse(paper.detail(p["id"])["opens"])

    def test_multiple_plans_and_holiday(self):
        a,b=self.create("a"),self.create("b")
        scheduler.cycle()
        self.market.assert_not_called()
        paper.change(a["id"],paper.Action(action="pause",expected_revision=1))
        self.tick(0,"09:31")
        self.assertEqual(len(paper.detail(a["id"])["opens"]),0)
        self.assertEqual(len(paper.detail(b["id"])["opens"]),1)

    def test_failed_inference_reuses_archive(self):
        key=self.create()["id"]
        with patch.object(forward,"frozen",side_effect=[TimeoutError(),row(self.days[0])]) as infer:
            for h in ["09:31","14:38","15:05","15:30","15:34","15:37"]:
                self.tick(0,h)
            self.assertEqual(infer.call_count,2)
            self.assertEqual(infer.call_args_list[0],infer.call_args_list[1])
        p=paper.detail(key)
        self.assertEqual((len(p["archives"]),len(p["history"])),(1,1))
        self.assertEqual([x["status"] for x in p["attempts"] if x["phase"]=="close"],["FAILED","DONE"])
