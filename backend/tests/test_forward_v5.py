import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch
from app.analysis import history_store
from app.strategy import forward, market_data
from app.strategy.broker import Account
from app.strategy.decision import Config
from app.strategy.retrieval import embed
from app.strategy.swarm import review
from app.strategy.ledger import replay
from app.strategy.snapshot import visible


def sample(day):
    return dict(code="600036",date=day,name="招商银行",
                bar=dict(trade_date=day,open=10,close=10,low=9,high=11,lower=9,upper=11,
                         volume=100,corporate_action="no"),
                p=.6,p0=.6,S=.6,I=.8,D=.1,sigma=.02,median=.03,tail=-.01,
                events=[],index=100,strict=True)


class EvidenceTests(unittest.TestCase):
    def test_publications(self):
        actions = market_data.local_actions()
        self.assertEqual(len(actions),9)
        event = actions["300750","2026-04-22"]
        self.assertNotEqual(event["cash"],event["reference"])
        bar = market_data.enrich("300750",dict(trade_date=event["ex"],low=90,high=98),
                                dict(trade_date=event["record"],close=100),actions,{},True)
        self.assertEqual(bar["estimated_limits"]["base"],93.09)
        self.assertNotIn("upper",bar)
        self.assertFalse(market_data.unresolved(bar))

    def test_csv_atomic(self):
        from app.strategy.import_limits import load
        with tempfile.TemporaryDirectory() as tmp, patch.object(history_store,"DB_PATH",Path(tmp)/"test.db"):
            path=Path(tmp)/"limits.csv"
            universe={"600036":[sample("2026-01-05")]}
            content="ts_code,trade_date,up_limit,down_limit\n600036.SH,20260105,11,9\n"
            path.write_text(content+"600036.SH,20260105,11,9\n")
            with self.assertRaises(ValueError):
                load(path,universe)
            path.write_text(content)
            self.assertEqual(load(path,universe)["added"],1)
            self.assertEqual(load(path,universe)["added"],0)

    def test_exchange_data(self):
        with patch.object(market_data,"query",return_value=[
                dict(ts_code="600036.SH",trade_date="20260828",up_limit=44,down_limit=36,pre_close=40)]):
            limits = market_data.limits("600036","2026-08-28","2026-08-28")
            self.assertEqual(limits["2026-08-28"]["lower"],36)
            with self.assertRaises(ValueError):
                market_data.limits("000001","2026-08-28","2026-08-28")

    def test_pay_later(self):
        days=[sample(f"2026-01-0{i}") for i in range(1,6)]
        days[1]["p"]=.4
        days[2]["bar"].update(open=9.5,close=9.5,action=dict(bonus=0,transfer=0,cash=.5,pay=days[3]["date"]))
        book = replay(days,Config(commission=0,slip=0,tax=0,transfer=0))
        self.assertEqual(book[2]["equity"]["due"],3000)
        self.assertEqual(book[2]["execution"]["pnl"],0)
        self.assertEqual(book[2]["assets"],100000)
        self.assertEqual(book[3]["equity"]["paid"],3000)
        self.assertEqual(book[3]["equity"]["due"],0)

    def test_transfer_lock(self):
        book=Account(0,shares=100,entry=12,cost=1200,adjusted_basis=1200)
        book.order("1","SELL",0,"test")
        book.settle("2",dict(action=dict(bonus=.1,transfer=.1,cash=0,listing="3")))
        self.assertEqual((book.entry,book.shares),(10,120))
        self.assertEqual(book.execute("2",dict(open=10),Config())["quantity"],0)
        self.assertEqual(book.execute("3",dict(open=10),Config())["quantity"],120)

    def test_hybrid(self):
        self.assertGreater(embed("套现")@embed("减持"),embed("套现")@embed("分红"))
        x=sample("2026-01-07")
        t="2026-01-06T10:00:00+08:00"
        e=dict(id="one",label="减持",title="大股东套现",subject=x["name"],published_at=t,seen_at=t,
               available_at=t,version_effective_at=t,verified=True,sentiment=-1)
        x["events"]=[e]
        a=review(x,[],[])
        x["events"] += [dict(e,id="future",seen_at="2026-01-08"),dict(e,id="other",code="000001")]
        self.assertEqual(a,review(x,[],[]))
        self.assertEqual(a["refs"],["one"])
        self.assertEqual(a["cap"],.2)
        self.assertIn("cosine",a["retrieval"]["hits"][0])
        self.assertFalse(visible(dict(e,seen_at="2026-01-07T15:00:00+08:00"),x["date"],True))


class ScheduleTests(unittest.TestCase):
    def test_forward(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(history_store,"DB_PATH",Path(tmp)/"lab.db"), \
                patch.object(forward.market_bars,"clock",return_value=datetime.fromisoformat("2026-01-04T18:00:00+08:00")), \
                patch.object(forward,"opening_bar",side_effect=lambda c,d,p:sample(d)["bar"]), \
                patch.object(forward.intel,"fetch",return_value={"fetched":0,"errors":[]}), \
                patch.object(forward.kit_adapter,"environment",return_value=True), \
                patch("app.strategy.daily.archive",side_effect=lambda c,d,o:dict(day=d,index=100,bar=sample(d)["bar"])), \
                patch.object(forward,"frozen",side_effect=lambda c,d,b,i:sample(d)):
            with patch.object(forward,"training",return_value={"600036":dict(weights={},cases=[],target=.02)}):
                key=forward.register()
            self.assertEqual(key,forward.register())
            plan=forward.status(key,True)
            sessions=["2026-01-05","2026-01-06","2026-01-07"]
            def tick(day,hour):
                return forward.advance(plan,"600036",day,datetime.fromisoformat(day+"T"+hour+":00+08:00"),sessions)
            tick("2026-01-04","15:30")
            self.assertEqual(forward.status(key)["accounts"]["600036"]["days"],0)
            tick(sessions[0],"09:31")
            tick(sessions[0],"14:35")
            tick(sessions[0],"15:01")
            tick(sessions[0],"15:30")
            tick(sessions[1],"09:31")
            tick(sessions[1],"09:32")
            tick(sessions[1],"15:01")
            tick(sessions[1],"15:30")
            tick(sessions[1],"15:32")
            account=forward.status(key,True)["accounts"]["600036"]
            self.assertEqual((account["days"],len(account["opens"])),(2,2))
            self.assertEqual(account["opening"]["results"]["B"]["execution"]["quantity"],5900)
            self.assertFalse(account["sufficient"]["B"])
            json.dumps(account,allow_nan=False)
            sessions.append("2026-01-08")
            self.assertFalse(account["history"][-1]["results"]["B"]["eligible"])
            self.assertTrue(account["history"][-1]["results"]["A"]["eligible"])
            self.assertIn("待复核",tick(sessions[3],"15:30"))
            resumed=forward.status(key,True)["accounts"]["600036"]
            self.assertEqual((resumed["days"],len(resumed["history"])),(2,2))
            self.assertEqual(resumed["books"]["B"]["book"]["shares"],5900)
            self.assertFalse(resumed["sufficient"]["B"])
