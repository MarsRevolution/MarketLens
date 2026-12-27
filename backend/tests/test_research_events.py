import copy
from datetime import date,timedelta
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from app.analysis import research_events as research,history_store as hs
from app.strategy import diagnostics as diag


def item(title):
    stamp="2026-12-13T09:00:00+08:00"
    return dict(title=title,clean_content=title,body_hash=title,version_id="v",intel_id="i",
                source="eastmoney_news",url="https://example.org/news",body_kind="title",
                published_at=stamp,seen_at=stamp,time_precision="second")


class EvidenceTests(unittest.TestCase):
    def event(self,title):
        return research.listing_stop(item(title),"002415","海康威视")

    def test_verify_stop(self):
        for title in ["海康威视否认终止分拆上市","传闻海康威视终止分拆上市",
                      "别家公司终止分拆机器人上市","海康威视终止合作，子公司上市",
                      "海康威视子公司未撤回上市申请","海康威视终止分拆上市？"]:
            self.assertIsNone(self.event(title))
        e=self.event("海康威视 终止分拆 海康 机器人上市")
        self.assertEqual(e["stage"],"announced")
        self.assertLess(e["sentiment"],0)

    def test_syndication_and_update(self):
        a=self.event("海康威视拟终止分拆海康机器人上市")
        b=self.event("海康威视终止分拆机器人子公司上市")
        c=self.event("海康威视终止分拆海康机器人创业板上市")
        d=self.event("海康威视终止分拆其他业务上市")
        self.assertEqual(research.dedup([a,b,c,d]),[b,d])

    def test_llm_budget_and_evidence_validation(self):
        v=item("海康威视披露新进展")
        with tempfile.TemporaryDirectory() as tmp,patch.object(hs,"DB_PATH",Path(tmp)/"data.db"), \
             patch.object(research.extract_v43,"extract_version",return_value=([],[])), \
             patch.object(research.llm_extract,"request",return_value={"type":"contract","quote":"虚构"}) as request:
            research.Extractor()(v,"002415","海康威视")
            request.assert_not_called()
            extract=research.Extractor(3)
            for _ in range(2):
                self.assertFalse(extract(v,"002415","海康威视")[0])
            self.assertEqual(request.call_count,1)
            self.assertEqual(extract.stats["failed"],1)

    def test_calibration_no_future(self):
        rows=[dict(date=(date(2025,1,1)+timedelta(days=i)).isoformat(),p=.3+(i%7)*.05,
                   bar=dict(close=10+i%13,volume=100,corporate_action="no")) for i in range(90)]
        out=diag.walk(rows)
        self.assertIsNone(out[43]["calibrated"])
        self.assertEqual(out[44]["n"],40)
        other=copy.deepcopy(rows)
        for r in other[60:]:
            r["bar"]["close"]=999
            r["p"]=.99
        self.assertEqual(diag.walk(other)[:60],out[:60])
        rows[12]["bar"]["corporate_action"]="yes"
        self.assertIsNone(diag.target(rows,10))
        self.assertIsNone(diag.target(rows,85))
