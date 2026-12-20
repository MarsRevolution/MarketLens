import tempfile
import unittest
from pathlib import Path
from datetime import date,timedelta
from unittest.mock import patch
from app.analysis import history_store as hs,replay,store,kit_adapter,replay_evaluate,llm_extract


class HistoricalReplayTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.patch=patch.object(hs,"DB_PATH",Path(self.temp.name)/"replay.db")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.days=[(date(2024,1,1)+timedelta(days=i)).isoformat() for i in range(420) if (date(2024,1,1)+timedelta(days=i)).weekday()<5]
        self.anchor=self.days[260]
        self.data={"codes":["600519"],"names":{"600519":"贵州茅台"},"start":self.anchor,"end":self.anchor,
                   "sessions":self.days,"bars":{"600519":[{"trade_date":day,"open":100,"close":100,"high":101,"low":99,"volume":200,
                       "source":"fixture","seen_at":"2026-01-01T00:00:00+08:00","adjustment":"none","corporate_action":"no","corporate_action_source":"fixture"} for day in self.days]},
                   "texts":[{"code":"600519","title":"贵州茅台公告","clean_content":"公司已签订采购合同。","source":"cninfo_announcement",
                       "url":"https://example.com/original","body_kind":"body","published_at":self.anchor+"T10:00:00+08:00",
                       "version_effective_at":self.anchor+"T10:00:00+08:00","seen_at":"2026-01-01T00:00:00+08:00",
                       "time_precision":"second","verified_original":True,"verification":"test fixture"}]}

    def test_time_cutoffs_and_future_label_separation(self):
        a=hs.normalize(self.data)
        one=replay.inputs(a,"600519",self.anchor)
        self.assertTrue(one["events"])
        self.assertEqual(one["events"][0]["seen_at"],"2026-01-01T00:00:00+08:00")
        self.data["bars"]["600519"][261].update(close=101)
        later=dict(self.data["texts"][0],url="https://example.com/future",version_effective_at=self.days[261]+"T10:00:00+08:00")
        self.data["texts"].append(later)
        b=hs.normalize(self.data)
        two=replay.inputs(b,"600519",self.anchor)
        self.assertEqual(one["input_hash"],two["input_hash"])
        self.assertEqual(replay.outcome(a,one,1)["label"],0)
        self.assertEqual(replay.outcome(b,two,1)["label"],1)
        self.data["bars"]["600519"][261]["corporate_action"]="yes"
        self.assertNotIn("label",replay.outcome(hs.normalize(self.data),two,1))

    def test_dataset_idempotency_batch_resume_four_horizons(self):
        key=hs.save(self.data)["id"]
        self.assertEqual(key,hs.save(self.data)["id"])
        cfg={"dataset_id":key,"stride":1,"limit_per_stock":1,"lookback":14,"device":"cpu","seed":1}
        job=replay.create(cfg)
        def infer(inputs,seed):
            return {"input_hash":inputs["input_hash"],"seed":seed,"anchor_close":inputs["anchor_close"],
                    "unit":"CNY/shares","model":kit_adapter.MODEL,"model_version":kit_adapter.MODEL_VERSION,
                    "paths":[[[100,101,99,100,200] for _ in range(20)] for _ in range(16)]}
        with patch.object(kit_adapter,"infer",side_effect=infer) as mock:
            replay.set_status(job,"queued"); replay.run(job)
            replay.set_status(job,"queued"); replay.run(job)
            self.assertEqual(mock.call_count,1)
        result=replay.samples(job)[0]
        self.assertEqual(set(result["prediction"]["horizons"]),{"1","3","5","20"})
        self.assertEqual(replay.status(job)["completed"],1)
        self.assertEqual(replay_evaluate.report(job)["horizons"]["1"]["sample_count"],1)
        self.assertEqual(replay_evaluate.report(job)["horizons"]["20"]["status"],"pending_validation")

    def test_unverified_news_excluded_and_bad_llm_quote_rejected(self):
        self.data["texts"][0]["verified_original"]=False
        a=hs.normalize(self.data)
        self.assertFalse(replay.inputs(a,"600519",self.anchor)["events"])
        value={"type":"contract","quote":"not in original","stage":"announced","sentiment":1,"confidence":.9,"relevance":.9}
        with self.assertRaises(ValueError): llm_extract.checked(value,a["texts"][0],"600519","贵州茅台")

    def test_publisher_reconstruction_only_opt_in_and_date_gate(self):
        from app.analysis.history_news import parse_article
        day=self.days[259]; title="贵州茅台签订采购合同"
        candidate={**self.data["texts"][0],"title":title,"source":"eastmoney_news",
                   "url":f"https://finance.eastmoney.com/a/{day.replace('-','')}123.html","published_at":day}
        html=f'<meta name="pubdate" content="{day} 12:10:00"><h1>{title}</h1><div id="ContentBody"><p>{"贵州茅台已签订采购合同。"*12}</p></div>'
        article=parse_article(html,candidate,"2026-01-01T00:00:00+08:00")
        self.assertFalse(article["verified_original"])
        # Navigation h1 must not hide the real article title in metadata.
        alternative=f'<meta charset="gb18030"><title>{title} _ 东方财富网</title><h1>财经首页</h1>'+html.replace(f'<h1>{title}</h1>',"")
        self.assertEqual(parse_article(alternative.encode("gb18030"),candidate,"2026-01-01T00:00:00+08:00")["title"],title)
        self.data["texts"]=[article]
        data=hs.normalize(self.data)
        self.assertFalse(replay.inputs(data,"600519",self.anchor)["events"])
        self.assertFalse(replay.inputs(data,"600519",day,reconstructed_news=True)["events"])
        self.assertTrue(replay.inputs(data,"600519",self.anchor,reconstructed_news=True)["events"])
        with self.assertRaises(ValueError):
            parse_article(html.replace(day,"2020-01-01"),candidate,"2026-01-01T00:00:00+08:00")

    def test_chronological_six_model_matched_subset(self):
        rows=[]
        for i,day in enumerate(self.days[:145]):
            for code, sentiment in (("600519",1),("000001",-1)):
                kit={"mu":0.01,"sigma":.02,"p_kit":.6,"terminal_returns":{"q05":-.1,"q50":.01,"q95":.1}}
                from app.analysis import signals
                news={"S":sentiment,"I":.5,"D":0,"positive_share":float(sentiment>0)}
                rows.append({"id":code+day,"code":code,"anchor_ts":day+"T15:30:00+08:00",
                             "target_ts":self.days[i+3]+"T15:00:00+08:00","label":int((i+int(sentiment>0))%2),
                             "actual_return":.01,"kit":kit,"calculation":signals.fuse(kit,news,3)})
        result=replay_evaluate.evaluate(rows,3)
        self.assertEqual(len(result["folds"]),3)
        for fold in result["folds"]:
            self.assertLess(fold["train_through"][:10],fold["calibration_start"])
            self.assertLess(fold["calibration_through"][:10],fold["test_days"][0])
            self.assertEqual(len(fold["matched_six_models"]),6)
            self.assertEqual(fold["matched_count"],20)

    def test_dividend_and_amount_bearing_earnings_extract(self):
        from app.analysis.extract import _extract_version
        base=hs.normalize(self.data)["texts"][0]
        earnings={**base,"source":"cninfo_announcement","title":"贵州茅台业绩报告",
                  "clean_content":"归属于上市公司股东的净利润 212.5 亿元，同比增长 14.5%。"}
        events,_=_extract_version(earnings,"600519","贵州茅台")
        self.assertTrue(any(e["type"]=="earnings" and e["sentiment"]>0 for e in events))
        dividend={**base,"source":"cninfo_announcement","title":"贵州茅台权益分派实施公告",
                  "clean_content":"A股每股现金红利25.60元（含税）"}
        events,_=_extract_version(dividend,"600519","贵州茅台")
        self.assertTrue(any(e["type"]=="dividend" for e in events))

    def test_tencent_unadjusted_only_and_lot_conversion(self):
        from app.providers import bar_sources
        import json
        from unittest.mock import MagicMock
        response=MagicMock()
        response.__enter__.return_value.read.return_value=json.dumps({"data":{"sh600519":{"day":[["2026-01-05","100","101","102","99","123"]]}}}).encode()
        with patch.object(bar_sources,"urlopen",return_value=response):
            rows=bar_sources.tencent_daily("sh600519","2026-01-01","2026-01-06")
            self.assertEqual(rows[0]["volume"],12300)
        response.__enter__.return_value.read.return_value=json.dumps({"data":{"sh600519":{"qfqday":[["2026-01-05","100","101","102","99","123"]]}}}).encode()
        with patch.object(bar_sources,"urlopen",return_value=response):
            with self.assertRaises(ValueError): bar_sources.tencent_daily("sh600519","2026-01-01","2026-01-06")

    def test_cninfo_historical_query_uses_org_id_and_rejects_empty(self):
        from app.analysis import history_import
        from urllib.parse import parse_qs
        from datetime import datetime, timezone
        ts = int(datetime(2026, 5, 8, tzinfo=timezone.utc).timestamp()*1000)
        record = {"secCode":"600519", "adjunctUrl":"finalpage/2026-05-08/123.PDF",
                  "announcementTime":ts,"announcementTitle":"2026年度公告"}
        with patch.object(history_import,"cninfo_stock_ids",return_value={"600519":"org-test"}), \
             patch.object(history_import.intel,"_request",return_value={"announcements":[record],"hasMore":False}) as req:
            rows=list(history_import.announcements("600519","2026-05-01","2026-05-31"))
            params=parse_qs(req.call_args.args[2].decode())
            self.assertEqual(params["stock"],["600519,org-test"])
            self.assertEqual(params["column"],["szse"])
            self.assertEqual(len(rows),1)
            self.assertTrue(rows[0]["verified_original"])
        with patch.object(history_import,"cninfo_stock_ids",return_value={"600519":"org-test"}), \
             patch.object(history_import.intel,"_request",return_value={"announcements":[],"hasMore":False}):
            with self.assertRaisesRegex(ValueError,"no matching"):
                list(history_import.announcements("600519","2026-05-01","2026-05-31"))
