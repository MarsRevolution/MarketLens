import tempfile
import time
import unittest
from contextlib import closing
from datetime import date,timedelta
from pathlib import Path
from unittest.mock import patch

from app.routers import demand as d
from app.analysis import free_batches as fb


class DemandTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db=patch.object(d.hs,"DB_PATH",Path(tmp.name)/"test.db")
        db.start()
        self.addCleanup(db.stop)

    def test_invalid_inputs(self):
        for arguments in [dict(code="00001"),dict(code="80000x"),dict(code="600036",start="2026-01-01"),
                          dict(code="600036",start="2025-06-01",end="2025-01-01"),
                          dict(code="600036",start="2025-06-01",end="2999-01-01")]:
            with self.assertRaises(ValueError):
                d.Query(**arguments)

    def test_dedup_and_cache_expiry(self):
        q=d.Query(code="000002")
        with patch.object(d.workers,"submit") as submit:
            job=d.submit(q)
            self.assertEqual(job["id"],d.submit(q)["id"])
            self.assertEqual(submit.call_count,1)
            with closing(d.database()) as db,db:
                db.execute("UPDATE demand_jobs SET status='done',updated=?",(time.time()-181,))
            self.assertNotEqual(job["id"],d.submit(q)["id"])
            self.assertEqual(submit.call_count,2)

    def test_gc_does_not_remove_reports(self):
        d.save_cache("600036",{})
        with closing(d.database()) as db,db:
            db.execute("UPDATE demand_cache SET updated=0")
            db.execute("INSERT INTO demand_batches VALUES('release','{}',NULL)")
        d.cleanup()
        with closing(d.database()) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM demand_cache").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT count(*) FROM demand_batches").fetchone()[0],1)

    @staticmethod
    def quotes():
        days=[]
        day=date(2024,1,1)
        while day<=date(2025,5,30):
            if day.weekday()<5:
                price=10+len(days)%5*.1
                days.append(dict(time=day.isoformat(),open=price,close=price,high=price,low=price,volume=10000))
            day+=timedelta(days=1)
        return days

    def test_arbitrary_stock_and_immutable_custom_release(self):
        req=d.Query(code="002415",start="2025-05-12",end="2025-05-30",mode="analog")
        def texts(data,*args,**kwargs):
            data["texts"].append(dict(code=req.code,source="eastmoney_news",title="业绩预增",
                clean_content="净利润同比增长50%",url="https://example.org/a",body_kind="summary",
                time_precision="second",published_at="2025-05-13T09:00:00+08:00",
                seen_at="2025-06-02T09:00:00+08:00",version_effective_at="2025-06-02T09:00:00+08:00",
                verified_original=False,verification="Archived search result; first observation only"))
        with patch.object(d.feed,"network_ready",return_value=True),patch.object(d,"security_name",return_value="测试"), \
             patch.object(d.market_bars,"read_cache",return_value=None),patch.object(d.feed,"extend_texts",side_effect=texts), \
             patch.object(d.bar_sources,"tencent_daily",return_value=self.quotes()) as source, \
             patch.object(d.feed.provider,"corporate_actions",return_value=(set(),"source")):
            data,actions,notes=d.gather(req,lambda *_:None)
            self.assertEqual(source.call_count,2)
            cached,_,_=d.gather(req.model_copy(update={"offline":True}),lambda *_:None)
            self.assertEqual(source.call_count,2)
        self.assertEqual(cached["bars"],data["bars"])
        result=d.backtest(data,req,actions,notes,lambda *_:None)
        self.assertEqual(result["days"],15)
        self.assertEqual(result["text_days"],0)
        self.assertEqual(fb.catalog()["batches"],[])
        self.assertTrue(fb.catalog(result["batch"])["batches"][0]["custom"])
        self.assertEqual(set(result["groups"]),{"A","B"})
        data["bars"][req.code][-2]["corporate_action"]="unknown"
        with self.assertRaisesRegex(ValueError,"权益"):
            d.backtest(data,req,actions,notes,lambda *_:None)

    def test_only_fetch_tail(self):
        bars=self.quotes()
        old=[dict(trade_date=r["time"],close=r["close"]) for r in bars[:-1]]
        with patch.object(d.bar_sources,"tencent_daily",return_value=bars[-6:]) as fetch:
            result=d.prices({"002415":old},"002415",date(2025,5,12),date(2025,5,30),True,[])
        self.assertEqual(fetch.call_args.args[1],old[-5]["trade_date"])
        self.assertEqual(result[-1]["trade_date"],"2025-05-30")

    def test_new_listing_keeps_articles(self):
        now=d.market_bars.clock()
        day=now.date().isoformat()
        data=dict(end=day,names={"002415":"测试"},sessions=[day],
                  bars={"002415":[dict(close=10,trade_date=day,source="sina")],"benchmark":[]},
                  texts=[dict(title="测试",source="eastmoney_news",body_kind="title",
                              url="https://example.org/1",published_at=now.isoformat(),
                              seen_at=now.isoformat(),version_effective_at=now.isoformat())])
        with patch.object(d.extract_v43,"extract_version",return_value=([],[])):
            result=d.latest(data,d.Query(code="002415"),[],lambda *_:None)
        self.assertEqual(len(result["articles"]),1)
        self.assertIsNone(result["p"])
        self.assertEqual(result["signal"],"NONE")

    def test_cash_only(self):
        import pandas as pd
        row={"除权除息日":"2025-05-08","股权登记日":"2025-05-07","进度":"实施",
             "送股":0,"转增":0,"派息":5}
        output={}
        d.feed.provider.extract_cash_actions(pd.DataFrame([row,dict(row,转增=2,除权除息日="2025-05-09")]),
                                               "除权除息日","source","002415",output)
        self.assertEqual(len(output),1)
        self.assertEqual(output["002415","2025-05-08"]["cash"],.5)
