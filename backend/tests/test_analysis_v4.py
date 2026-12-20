import sys
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.analysis.align import availability, resolve_session
from app.analysis.extract import collect_events
from app.analysis.intraday import reaction_window
from app.analysis.debate import build as build_debate
from app.analysis import fusion
from app.analysis import llm_extract, signals
from app.analysis import store
from app.providers import intel

CHINA = timezone(timedelta(hours=8))
DAYS = ["2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11", "2026-12-14", "2026-12-15", "2026-12-16"]


def text_version(*, id=1, title="贵州茅台公告", body="", source="cninfo_announcement",
                 kind="body", published="2026-12-16T10:00:00+08:00",
                 seen="2026-12-16T10:01:00+08:00", precision="second", url=""):
    return {
        "version_id": id, "intel_id": id, "title": title, "clean_content": body,
        "source": source, "url": url or f"https://example.com/{id}",
        "body_kind": kind, "published_at": published, "seen_at": seen,
        "time_precision": precision,
    }


class AnalysisV4Tests(unittest.TestCase):
    def test_session_uses_confirmed_exchange_days_and_exact_close_belongs_next(self):
        self.assertEqual(resolve_session(datetime(2026, 12, 8, 14, 59, tzinfo=CHINA), DAYS), "2026-12-08")
        self.assertEqual(resolve_session(datetime(2026, 12, 8, 15, 0, tzinfo=CHINA), DAYS), "2026-12-09")
        self.assertEqual(resolve_session(datetime(2026, 12, 11, 15, 1, tzinfo=CHINA), DAYS), "2026-12-14")
        self.assertIsNone(resolve_session(datetime(2026, 12, 20, 15, 0, tzinfo=CHINA), DAYS))

    def test_date_only_estimated_conflicted_and_archived_times_are_excluded(self):
        value = text_version(published="2026-12-16", seen="2026-12-16T10:00:00+08:00", precision="date")
        available, reason = availability(value)
        self.assertEqual((available, reason), (datetime(2026, 12, 17, tzinfo=CHINA), None))
        value["time_precision"] = "estimated"
        self.assertEqual(availability(value)[1], "estimated_time")
        value = text_version(seen="2026-12-16T09:00:00+08:00")
        self.assertEqual(availability(value)[1], "time_conflict")
        value = text_version(seen="2026-12-20T10:00:00+08:00")
        self.assertEqual(availability(value)[1], "archive_backfill")

    def test_source_precision_distinguishes_date_placeholders_from_exact_midnight(self):
        self.assertEqual(intel._publication("2026-12-16", "eastmoney_news"), ("2026-12-16", "date"))
        published, precision = intel._publication("2026-12-16T00:00:00+08:00", "eastmoney_news")
        self.assertEqual(precision, "second")
        self.assertEqual(published, "2026-12-16T00:00:00+08:00")

    def test_weighted_events_cluster_duplicates_and_reject_negation(self):
        first = text_version(id=1, title="贵州茅台公司公告", body="公司已签订年度采购合同，公司未签订补充合同。")
        second = text_version(id=2, title="贵州茅台已签订年度采购合同", body="公司已签订年度采购合同。",
                              source="eastmoney_news", kind="body", url="https://news.example.com/c")
        result = collect_events("600519", "贵州茅台", "2026-12-16", DAYS,
                                [first, second], datetime(2026, 12, 16, 15, 30, tzinfo=CHINA))
        self.assertEqual(len(result["events"]), 1)
        self.assertEqual(result["events"][0]["sentiment"], 1)
        self.assertEqual(result["events"][0]["body_kind"], "body")
        self.assertEqual(result["events"][0]["weight"], 1)
        self.assertEqual(len(result["events"][0]["sources"]), 2)
        self.assertEqual(result["score"], 100)

    def test_rules_capture_uncertainty_numbers_proposed_stage_and_explicit_negation(self):
        version = text_version(body="公司拟签订总额10亿元采购合同，但公司尚未回购股份。预计原材料成本上升。")
        result = collect_events("600519", "贵州茅台", "2026-12-16", DAYS,
                                [version], datetime(2026, 12, 16, 15, 30, tzinfo=CHINA))
        self.assertEqual([(item["type"], item["stage"], item["sentiment"], item["numbers"]) for item in result["events"]],
                         [("contract", "proposed", .5, ("10亿元",)), ("cost", "proposed", -.5, ())])

    def test_target_issuer_disposal_is_not_misclassified_as_its_own_share_reduction(self):
        version = text_version(source="eastmoney_news", title="宁德时代处置湖南裕能股份",
                               body="宁德时代减持湖南裕能股份。")
        result = collect_events("300750", "宁德时代", "2026-12-16", DAYS,
                                [version], datetime(2026, 12, 16, 15, 30, tzinfo=CHINA))
        self.assertEqual(len(result["events"]), 1)
        event = result["events"][0]
        self.assertEqual(event["type"], "disposal")
        self.assertEqual(event["subject"], "宁德时代")
        self.assertEqual(event["target_company"], "宁德时代")
        self.assertEqual(event["object"], "湖南裕能股份")
        self.assertIsNone(event["sentiment"])
        self.assertEqual(result["negative_count"], 0)

    def test_structured_event_roles_allow_unknown_sentiment_without_scoring_it(self):
        version = text_version(source="eastmoney_news", title="宁德时代出售湖南裕能股权",
                               body="宁德时代出售湖南裕能股权。")
        value = {"type": "disposal", "quote": "宁德时代出售湖南裕能股权。", "stage": "completed",
                 "subject": "宁德时代", "object": "湖南裕能股权", "target_company": "宁德时代",
                 "sentiment": None, "impact_strength": None, "duration_days": None,
                 "confidence": .9, "relevance": .9}
        [event] = llm_extract.checked(value, version, "300750", "宁德时代")
        enriched = signals.enrich(event, "2026-12-16T15:00:00+08:00")
        result = signals.aggregate([enriched])
        self.assertEqual(event["subject"], "宁德时代")
        self.assertEqual(event["object"], "湖南裕能股权")
        self.assertIsNone(result["S"])
        self.assertIsNone(result["positive_share"])

    def test_article_body_weights_and_public_discussion_weights(self):
        for source, expected in (("eastmoney_news", .8), ("eastmoney_guba", .3)):
            version = text_version(source=source, body="公司已签订采购合同。")
            result = collect_events("600519", "贵州茅台", "2026-12-16", DAYS,
                                    [version], datetime(2026, 12, 16, 15, 30, tzinfo=CHINA))
            self.assertEqual(len(result["events"]), 1)
            self.assertAlmostEqual(result["events"][0]["weight"], expected)

    def test_date_only_events_do_not_create_minute_windows(self):
        result = reaction_window({"time_precision": "date"}, [])
        self.assertEqual(result["status"], "precision_insufficient")

    def test_reaction_window_is_six_complete_bars_and_uses_first_open(self):
        start = datetime(2026, 12, 8, 10, 0, tzinfo=CHINA)
        bars = [{"bar_end": (start + timedelta(minutes=5 * i)).isoformat(),
                 "open": 100 + i, "close": 101 + i, "is_closed": True} for i in range(1, 7)]
        result = reaction_window({"time_precision": "second", "available_at": start.isoformat()}, bars)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["first_open"], 101)
        self.assertAlmostEqual(result["return_pct"], (107 / 101 - 1) * 100, places=4)
        incomplete = reaction_window({"time_precision": "minute",
                                      "available_at": start.replace(hour=14, minute=59).isoformat()}, bars)
        self.assertNotEqual(incomplete["status"], "complete")

    def test_versions_preserve_each_full_text_upgrade_without_rewriting_old_body(self):
        initial = {"source": "eastmoney_news", "title": "公告", "raw_content": "摘要",
                   "body_kind": "summary", "url": "https://example.com/story",
                   "published_at": "2026-12-16 10:00"}
        upgrade = {**initial, "raw_content": "公司拟签订采购合同。", "body_kind": "body"}
        with tempfile.TemporaryDirectory() as temporary, patch.object(intel, "DB_PATH", Path(temporary) / "intel.db"):
            inserted, _, _ = intel._store_items("600519", "600519", [initial])
            intel._store_items("600519", "600519", [upgrade])
            versions = store.versions("600519", datetime.now(CHINA))
        self.assertEqual(inserted, 1)
        self.assertEqual([(item["body_kind"], item["clean_content"]) for item in versions],
                         [("summary", "摘要"), ("body", "公司拟签订采购合同。")])
        self.assertLess(versions[0]["seen_at"], versions[1]["seen_at"])

    def test_analysis_evidence_resolves_to_frozen_source_and_market_snapshot(self):
        initial = {"source": "cninfo_announcement", "title": "贵州茅台签订采购合同公告",
                   "raw_content": "公司已签订年度采购合同。", "body_kind": "body",
                   "url": "https://example.com/contract", "published_at": "2026-12-16T10:00:00+08:00"}
        prior = {"trade_date": "2026-12-15", "close": 100, "open": 100, "volume": 100}
        today = {"trade_date": "2026-12-16", "close": 102, "open": 100, "volume": 120}
        series = lambda rows: {"source": "sina", "status": "ok", "fetched_at": "2026-12-16T15:10:00+08:00",
                               "version": "v1", "rows": rows}
        inputs = {"code": "600519", "date": "2026-12-16", "name": "贵州茅台",
                  "calendar_source": "sina", "sessions": DAYS, "previous_session": "2026-12-15",
                  "text_cutoff": "2026-12-16T15:00:00+08:00", "freeze_at": "2026-12-16T15:30:00+08:00",
                  "collection": "manual", "stock": series([prior, today]),
                  "benchmark": series([{**prior, "close": 100}, {**today, "close": 101}]),
                  "stock_minutes": series([]), "benchmark_minutes": series([]),
                  "flow": {"source": "eastmoney_akshare", "status": "unavailable", "fetched_at": None,
                           "main_net_amount": None}}
        with tempfile.TemporaryDirectory() as temporary, patch.object(intel, "DB_PATH", Path(temporary) / "intel.db"):
            intel._store_items("600519", "600519", [initial])
            with closing(intel._db()) as connection:
                connection.execute("UPDATE intel_versions SET seen_at = '2026-12-16T02:01:00+00:00'")
                connection.commit()
            frozen_at = datetime(2026, 12, 16, 15, 32, tzinfo=CHINA)
            snapshot = store.save_snapshot(inputs, datetime(2026, 12, 16, 15, 20, tzinfo=CHINA))
            report = fusion.publish(snapshot, "frozen", frozen_at)
            evidence = store.evidence(report["id"], report["events"][0]["ref"])
            market_evidence = store.evidence(report["id"], "M1")
            frozen, dates = store.read_report("600519", "2026-12-16")
            self.assertEqual(frozen["id"], report["id"])
            self.assertEqual(dates, ["2026-12-16"])
        self.assertEqual(report["status"], "evidence_limited")
        self.assertAlmostEqual(report["market"]["excess_pct"], 1)
        self.assertEqual(evidence["version"]["clean_content"], "公司已签订年度采购合同。")
        self.assertEqual(market_evidence["market"]["stock_close"], 102)

    def test_debate_quotes_only_report_evidence_ids(self):
        event = {"id": "E1", "ref": "E1", "type": "contract", "quote": "signed", "sentiment": 1}
        result = build_debate({"events": [event], "market": {"excess_pct": 1}})
        refs = {item["id"] for item in result["evidence"]}
        for argument in result["rounds"][0]["arguments"]:
            self.assertTrue(set(argument["evidence_ids"]) <= refs)
        self.assertIsNone(result["judge"]["winner"])


if __name__ == "__main__":
    unittest.main()
