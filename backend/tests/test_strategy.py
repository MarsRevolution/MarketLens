import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app.analysis import history_store
from app.strategy.broker import Account
from app.strategy.decision import Config, decide
from app.strategy.ledger import metrics, run
from app.strategy.snapshot import snapshots, visible
from app.strategy.swarm import aggregate, review
from app.routers import strategy as api


def row(i, p=.55, s=.2, close=10):
    return dict(date=f"2026-01-{i:02}", code="600036", name="招商银行", index=100,
                bar=dict(open=10,close=close,volume=100,upper=11,lower=9,corporate_action="no"),
                p=p, p0=.56, S=s, D=0, I=.5, sigma=.02, events=[])


class StrategyTests(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(start="2026-01-01", end="2026-01-04")
        self.rows = [row(1),row(2,.45),row(3,s=None),row(4)]

    def test_rules(self):
        self.assertEqual(decide([row(1)],self.cfg)["signal"],"BUY")
        self.assertEqual(decide([row(1,s=None)],self.cfg)["signal"],"HOLD")
        self.assertEqual(decide([row(1,.45,None)],self.cfg,100,10)["signal"],"SELL")
        self.assertEqual(decide([row(1,.3,None,9.6)],self.cfg,100,10)["reason"],"触发止损")
        self.assertEqual(decide([row(1,.3,None,10.8)],self.cfg,100,10)["reason"],"触发止盈")
        self.assertEqual(decide([row(1)],self.cfg,dd=.05)["target_weight"],.3)
        self.assertEqual(decide([row(1)],self.cfg,dd=.08)["signal"],"HOLD")
        for kw in [dict(entry=.45),dict(cap=1.2),dict(stop=0),dict(take=-1),dict(slip=float("nan"))]:
            with self.assertRaises(ValueError):
                Config(**kw)

    def test_calendar_and_fees(self):
        data = run(self.rows,self.cfg)
        self.assertEqual(data["metrics"]["closed"],1)
        for d in data["days"]:
            self.assertAlmostEqual(d["cash"]+d["market_value"],d["assets"])
            if d["execution"]:
                self.assertGreater(d["date"],d["execution"]["signal_date"])
        self.assertEqual(data["days"][-1]["pending"]["side"],"BUY")
        self.assertEqual(data["days"][1]["frozen"],5900)
        self.assertAlmostEqual(data["days"][1]["execution"]["fee"],5900*10.01*.00026)
        self.assertAlmostEqual(data["days"][2]["execution"]["fee"],5900*9.99*.00076)
        cfg = self.cfg.model_copy(update={"minimum":5})
        a=Account(1200)
        a.order("1","BUY",1,"")
        self.assertEqual(a.execute("2",dict(open=10),cfg)["commission"],5)
        a.order("2","SELL",0,"")
        self.assertEqual(a.execute("2",dict(open=10),cfg)["quantity"],0)
        for d,b in [("3",dict(open=9,lower=9)),("4",dict(suspended=True)),("5",{})]:
            self.assertEqual(a.execute(d,b,cfg)["status"],"顺延")
        self.assertEqual(a.execute("6",dict(open=10),cfg)["quantity"],100)
        self.assertIsNone(a.execute("7",dict(open=10),cfg))

    def test_rejected(self):
        for bar,cash in [({"open":11,"upper":11,"lower":9},10000),({"open":10},10000),
                         ({"open":10,"upper":11,"lower":9},900)]:
            a=Account(cash)
            a.order("1","BUY",1,"")
            self.assertEqual(a.execute("2",bar,Config(strict_limits=True))["status"],"拒绝")
            self.assertIsNone(a.pending)
            self.assertEqual(a.cash,cash)
        a.order("2","SELL",0,"")
        self.assertEqual(a.execute("3",dict(open=10),self.cfg)["quantity"],0)

    def test_zero_volume_bar_never_fills(self):
        a = Account(10000)
        a.order("1", "BUY", 1, "")
        fill = a.execute("2", dict(open=10, lower=9, upper=11, volume=0), self.cfg)
        self.assertEqual(fill["quantity"], 0)
        self.assertEqual(fill["error"], "成交量为零")

    def test_daily_constraints(self):
        bar = dict(trade_date="2026-01-02",open=10,low=9,high=11,close=10,volume=100,
                   lower=9,upper=11,limit_source="sample",source="sample",lot_size=200,
                   fees=dict(minimum=30,tax=.0005,transfer=0,commission=0),fee_source="sample",
                   adjustment="none",seen_at="2026-01-02T16:00:00+08:00",corporate_action="no",
                   corporate_action_source="sample")
        spec = dict(codes=["600036"],start=self.cfg.start,end=self.cfg.end,sessions=[bar["trade_date"]],
                    bars={"600036":[bar]},texts=[])
        self.rows[1]["bar"]=history_store.normalize(spec)["bars"]["600036"][0]
        fill=run(self.rows,self.cfg)["days"][1]["execution"]
        self.assertEqual((fill["quantity"],fill["commission"]),(5800,30))
        bar["upper"]=10
        with self.assertRaises(ValueError):
            history_store.normalize(spec)

    def test_drawdown(self):
        days=run([row(i,s=None) for i in range(1,5)],self.cfg)["days"]
        self.assertIsNone(metrics(days,100000)["win_rate"])
        self.assertTrue(all(d["nav"]==1 and d["dd"]==0 for d in days))
        for d,n in zip(days,[1,1.2,.9,1.1]):
            d.update(nav=n,dd=1-n/max(1.2 if n!=1 else 1,n))
        self.assertAlmostEqual(metrics(days,100000)["drawdown"],.25)

    def test_cutoff(self):
        day="2026-01-01"
        self.assertFalse(visible(dict(published_at=day+"T15:00:00+08:00"),day))
        self.assertFalse(visible(dict(published_at=day),day))
        self.assertTrue(visible(dict(published_at=day+"T14:59:59+08:00"),day))
        self.assertFalse(visible(dict(published_at=day,seen_at="2026-01-03",version_effective_at=day),"2026-01-02",True))
        a=run(self.rows,self.cfg)
        self.rows[-1]["bar"]["close"]=12
        self.assertEqual(a["days"][0]["signal"],run(self.rows,self.cfg)["days"][0]["signal"])

    def test_crowd(self):
        for votes,polar in [([0]*36,0),([1,-1]*18,1)]:
            v=aggregate([dict(weight=1,group=i%6,vote=x,position=.5) for i,x in enumerate(votes)],.02,.02)
            self.assertEqual((v["mu"],v["polar"]),(0,polar))
        rule={"code":"600036","id":"R1","from":"2026-01-02","to":"2026-01-03"}
        self.assertEqual(review(row(2),[],[rule])["refs"],["R1"])
        self.assertEqual(review(row(1),[],[rule])["refs"],[])
        one=row(1)
        one["events"]=[dict(published_at="2026-01-02",id="future")]
        self.assertEqual(review(one,[],[])["refs"],[])

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(history_store,"DB_PATH",Path(tmp)/"test.db"), patch.object(api,"source",return_value={"600036":self.rows}):
            rid=api.create(self.cfg)["run_id"]
            self.assertEqual(api.create(self.cfg)["run_id"],rid)
            aid=api.account(api.NewAccount(run_id=rid))["id"]
            a=api.step(aid,api.Step(cursor=0))
            self.assertEqual(api.step(aid,api.Step(cursor=0)),a)
            api.step(aid,api.Step(cursor=1,action="pause"))
            self.assertEqual(api.step(aid,api.Step(cursor=1))["cursor"],1)
            self.assertEqual(api.get_day(rid,"2026-01-02"),a["day"])

    @unittest.skipUnless(os.getenv("V5_HISTORY"),"Requires V4 replay database")
    def test_prototype(self):
        rows=snapshots()["600036"]
        data=run(rows,Config())
        self.assertAlmostEqual(data["days"][-1]["assets"],103025.40,places=2)
        self.assertEqual(len(data["days"]),81)
        self.assertEqual([d["date"] for d in data["days"] if d["execution"]],["2026-08-31","2026-09-07"])
        if data["coverage"]["missing_limits"] == len(data["days"]):
            self.assertEqual(run(rows,Config(strict_limits=True))["metrics"]["net"],0)
        self.assertEqual(run(rows,Config(entry=.65))["metrics"]["closed"],0)
