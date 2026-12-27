import os
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch, Mock

from app.analysis import free_batches as batches, free_feed as feed
from app.strategy.snapshot import visible


class FreeFeedTests(unittest.TestCase):
    def test_failed_originals_do_not_starve_the_queue(self):
        recent=dict(code="000001",url="https://site/new",published_at="2026-12-25")
        older=dict(recent,url="https://site/old",published_at="2026-12-01")
        with tempfile.TemporaryDirectory() as tmp,patch.object(batches.hs,"DB_PATH",Path(tmp)/"test.db"):
            with batches.closing(batches.db()) as db,db:
                info='{"sources":[{"task":"body/000001","status":"failed","article":"site/new"}]}'
                db.execute("INSERT INTO free_jobs(status,info) VALUES('completed',?)",(info,))
                failed=batches.failed_bodies(db)
        self.assertEqual(feed.body_queue([recent,older],failed,1),[older])
        self.assertEqual(feed.body_queue([recent,recent,older],failed,3),[older,recent])
        self.assertEqual(feed.body_queue([recent],failed,0),[])
        self.assertEqual(feed.body_queue([recent,older],{},1),[recent])

    def test_failover_with_invalid_and_empty_pages(self):
        log=[]
        unused=Mock()
        result=feed.fetch_chain(log,"quotes",[("down",Mock(side_effect=TimeoutError)),
            ("empty",lambda:[]),("partial",lambda:[1]),("backup",lambda:[1,2]),("unused",unused)],
            lambda rows:len(rows)==2)
        self.assertEqual(result,[1,2])
        self.assertEqual([x["status"] for x in log],["failed"]*3+["ok"])
        unused.assert_not_called()

    def test_conflicting_overlap_and_stale_response(self):
        def raw(day,price):
            return dict(time=day,open=price,close=price,low=price,high=price,volume=1000)
        day="2026-01-05"
        end="2026-01-06"
        old=dict(trade_date=day,close=10,corporate_action="no")
        data=dict(start=day,codes=["000001"],sessions=[day],bars={"benchmark":[old],"000001":[old]})
        log=[]
        with patch.object(feed.bar_sources,"sina",return_value=[raw(day,11),raw(end,11)]), \
             patch.object(feed.bar_sources,"tencent_daily",return_value=[raw(day,10),raw(end,10)]), \
             patch.object(feed.provider,"corporate_actions",return_value=({end},"source")):
            feed.extend_prices(data,end,log)
        self.assertEqual(data["sessions"],[day,end])
        self.assertEqual(data["bars"]["000001"][-1]["source"],"tencent")
        self.assertEqual(data["bars"]["000001"][-1]["corporate_action"],"yes")
        with patch.object(feed.bar_sources,"sina",return_value=[raw(day,10)]), \
             patch.object(feed.bar_sources,"tencent_daily",side_effect=TimeoutError), \
             patch.object(feed.bar_sources,"eastmoney",return_value=[]):
            feed.extend_prices(data,"2026-01-07",log)
        self.assertEqual(data["sessions"],[day,end])
        self.assertEqual(log[-1]["status"],"retained")

    def test_delayed_index_uses_fresher_backup(self):
        days=["2026-01-05","2026-01-06","2026-01-07"]
        data=dict(start=days[0],sessions=days[:1],codes=[],
                  bars={"benchmark":[dict(trade_date=days[0],close=10)]})
        quotes=[dict(time=d,open=10,high=10,low=10,close=10,volume=1) for d in days]
        with patch.object(feed.bar_sources,"sina",return_value=quotes[:2]), \
             patch.object(feed.bar_sources,"tencent_daily",return_value=quotes):
            feed.extend_prices(data,days[-1],[])
        self.assertEqual(data["sessions"],days)
        self.assertEqual(data["bars"]["benchmark"][-1]["source"],"tencent")

    def test_archive_during_outage(self):
        day="2026-01-05"
        data=dict(start=day,end=day,codes=["000001"],sessions=[day],texts=[],
                  bars={k:[dict(trade_date=day)] for k in ("000001","benchmark")})
        with patch.object(feed.hs,"read",return_value=data),patch.object(feed.hs,"save",return_value={"id":"id"}), \
             patch.object(feed,"cached",return_value=[]),patch.object(feed,"local_texts",return_value=[]), \
             patch("urllib.request.getproxies",return_value={"https":"http://localhost:1234"}), \
             patch.object(feed.socket,"create_connection",side_effect=TimeoutError),patch.object(feed,"extend_prices") as prices:
            info=feed.build()
        prices.assert_not_called()
        self.assertEqual(info["end"],day)
        self.assertEqual(info["sources"][-1]["status"],"retained")

    def test_schedule_retries_and_success(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(batches.hs,"DB_PATH",Path(tmp)/"data.db"):
            now=feed.timestamp("2026-01-05T17:00:00+08:00")
            self.assertFalse(batches.claim_refresh(now-timedelta(minutes=1)))
            self.assertTrue(batches.claim_refresh(now))
            self.assertFalse(batches.claim_refresh(now))
            retry=now+timedelta(hours=2)
            self.assertTrue(batches.claim_refresh(retry))
            with batches.closing(batches.db()) as db,db:
                db.execute("INSERT INTO free_jobs(started,status,info) VALUES(?,?,?)",
                           (retry.isoformat(),"completed",'{"end":"2026-01-05","sources":[]}'))
            self.assertFalse(batches.claim_refresh(now+timedelta(hours=4)))
            self.assertFalse(batches.claim_refresh(now+timedelta(days=5)))

    def test_versions_and_duplicate_claims(self):
        a=dict(code="000001",source="eastmoney_news",url="https://site/a",title="item",
               seen_at="2026-02-02",body_kind="summary",clean_content="one")
        self.assertEqual(len(feed.unique_texts([a,dict(a,url="http://site/a?from=x"),
                                               dict(a,body_kind="body",clean_content="two")])),2)
        e=dict(url=a["url"],sentiment=.5,type="earnings",stage="final",effective_weight=.3)
        strong=dict(e,effective_weight=.8)
        weak=dict(e,sentiment=-.5)
        self.assertEqual(batches.distinct_events([e,strong,weak]),[strong,weak])
        self.assertNotEqual(feed.canonical("https://site/7x24/?id=1"),feed.canonical("https://site/7x24/?id=2"))

    def test_analog_uses_only_settled_paths(self):
        bars=[dict(close=20+i%13,volume=100+i,trade_date=(date(2025,1,1)+timedelta(days=i)).isoformat())
              for i in range(318)]
        bars[140]["corporate_action"]="yes"
        out=batches.analog(bars)
        self.assertEqual(len(set(out["neighbors"])),24)
        self.assertLessEqual(max(out["neighbors"]),bars[-6]["trade_date"])
        self.assertFalse(set(out["neighbors"]) & {b["trade_date"] for b in bars[135:160]})
        self.assertEqual(out,batches.analog(bars))
        with self.assertRaises(ValueError):
            batches.analog(bars[:240])

    def test_catalog_and_archive(self):
        with tempfile.TemporaryDirectory() as tmp,patch.object(batches.hs,"DB_PATH",Path(tmp)/"data.db"):
            info=dict(dataset="test",documents={},versions=0,bodies=0)
            row=dict(date="2026-01-05",events=[],bar={"corporate_action":"unknown"},S=None)
            self.assertIsNone(batches.publish("analog",{"000001":[]},info))
            with self.assertRaises(ValueError):
                batches.publish("analog",{"000001":[row,row]},info)
            report=batches.publish("analog",{"000001":[row]},info)
            self.assertTrue(report["stocks"]["000001"]["blocked"])
            key=report["id"]
            self.assertNotIn("batch",row)
            self.assertEqual(batches.load(key)["000001"][0]["batch"],key)
            self.assertEqual(batches.catalog()["batches"][0]["id"],key)
            batches.load.cache_clear()
            with self.assertRaises(ValueError):
                batches.load("free-missing")

    @unittest.skipUnless(os.getenv("V5_HISTORY")=="1","local full history only")
    def test_released_history(self):
        reports=batches.catalog()["batches"]
        if not reports:
            self.skipTest("no free batches")
        for b in reports:
            universe=batches.load(b["id"])
            self.assertEqual(b["samples"],sum(len(v) for v in universe.values()))
            for code,rows in universe.items():
                self.assertEqual(len(rows),b["days"])
                self.assertTrue(all(visible(e,r["date"]) for r in rows for e in r["events"]))
                self.assertTrue(all(r["date"]==r["bar"]["trade_date"] for r in rows))
                if b["mode"]=="price2025":
                    self.assertTrue(all(r["S"] is None and not r["events"] for r in rows))
                if b["mode"]=="kit":
                    self.assertTrue(all(r["forecast"]["path_id"] for r in rows))
