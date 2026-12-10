import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.providers import bar_sources, market_bars
from app.providers.indicators import enrich


CST = timezone(timedelta(hours=8))


class IndicatorTests(unittest.TestCase):
    def test_ma_and_macd_seed_and_scale(self):
        rows = [{"close": float(value)} for value in range(1, 41)]
        enrich(rows)
        self.assertIsNone(rows[3]["ma5"])
        self.assertEqual(rows[4]["ma5"], 3.0)
        self.assertAlmostEqual(rows[25]["dif"], sum(range(15, 27)) / 12 - sum(range(1, 27)) / 26)
        self.assertIsNone(rows[32]["macd_hist"])
        self.assertIsNotNone(rows[33]["macd_hist"])
        self.assertAlmostEqual(rows[33]["macd_hist"], 2 * (rows[33]["dif"] - rows[33]["dea"]))

    def test_normalize_end_timestamps_and_rejects_invalid_rows(self):
        now = datetime(2026, 12, 9, 12, tzinfo=CST)
        raw = [
            {"time": "2026-12-09 11:30", "open": "10", "high": "11", "low": "9", "close": "10.5", "volume": "100", "amount": "1050"},
            {"time": "2026-12-09 11:32", "open": "10", "high": "11", "low": "9", "close": "10.5", "volume": "100"},
            {"time": "2026-12-09 11:35", "open": "10", "high": "9", "low": "11", "close": "10.5", "volume": "100"},
        ]
        rows, bad = bar_sources.normalize(raw, "5m", now)
        self.assertEqual(len(rows), 1)
        self.assertEqual(bad, 2)
        self.assertEqual(rows[0]["bar_end"], "2026-12-09T11:30:00+08:00")
        self.assertTrue(rows[0]["is_closed"])


class MarketBarsTests(unittest.TestCase):
    def test_volume_spike_requires_twenty_prior_rows_and_reports_evidence(self):
        rows = [{"volume": 100.0, "is_closed": True} for _ in range(20)] + [
            {"volume": 1000.0, "is_closed": False},
            {"volume": 250.0, "is_closed": True}, {"volume": 80.0, "is_closed": True},
        ]
        market_bars.mark_volume_spikes(rows)
        self.assertIsNone(rows[19]["volume_spike"])
        self.assertIsNone(rows[20]["volume_spike"])
        self.assertEqual(rows[21]["volume_spike"], {
            "volume": 250.0, "baseline_volume": 100.0, "ratio": 2.5, "threshold": 2.0,
        })
        self.assertIsNone(rows[22]["volume_spike"])

    def test_comparison_uses_shared_dates_and_shared_first_close(self):
        now = datetime(2026, 12, 9, 16, tzinfo=CST)
        rows = [
            {"trade_date": "2026-12-07", "close": 100, "is_closed": True},
            {"trade_date": "2026-12-08", "close": 110, "is_closed": True},
            {"trade_date": "2026-12-09", "close": 121, "is_closed": True},
        ]
        value = {"rows": rows, "source": "sina", "fetched_at": now.isoformat(), "failed": False}
        index = {"trend": [{"date": "2026-12-08", "close": 200},
                            {"date": "2026-12-09", "close": 190}]}
        with patch.object(market_bars, "load", return_value=(value, False)), \
             patch.object(market_bars.live, "_cached", return_value=index):
            response = market_bars.comparison("600519", "1M")
        self.assertEqual(response["start_date"], "2026-12-08")
        self.assertEqual([row["trade_date"] for row in response["data"]], ["2026-12-08", "2026-12-09"])
        self.assertEqual(response["data"][0]["stock_return"], 0)
        self.assertEqual(response["data"][0]["benchmark_return"], 0)
        self.assertAlmostEqual(response["data"][1]["stock_return"], 10)
        self.assertAlmostEqual(response["data"][1]["benchmark_return"], -5)

    def test_gap_detection_closes_cutoff_and_indicator_alignment(self):
        now = datetime(2026, 12, 9, 10, 0, tzinfo=CST)
        rows = []
        for minute in (575, 585, 590):
            end = datetime(2026, 12, 9, minute // 60, minute % 60, tzinfo=CST)
            rows.append({"trade_date": "2026-12-09", "date": "2026-12-09", "bar_end": end.isoformat(),
                         "open": 10, "high": 11, "low": 9, "close": 10 + minute / 10000,
                         "volume": 100, "amount": None})
        value = {"rows": rows, "source": "sina", "fetched_at": now.isoformat(), "failed": False,
                 "bad_rows": 0, "version": "test"}
        with patch.object(market_bars, "load", return_value=(value, False)), \
             patch.object(market_bars, "clock", return_value=now), \
             patch.object(market_bars, "trading_dates", return_value=["2026-12-09"]):
            response = market_bars.bars("600519", "5m", "3M", "2026-12-09")
        self.assertEqual(response["data_status"], "partial")
        self.assertTrue(response["gaps"])
        self.assertTrue(all(row["is_closed"] for row in response["data"]))
        self.assertEqual(response["data"][-1]["ma5"], None)
        self.assertEqual(response["source"], "sina")


if __name__ == "__main__":
    unittest.main()
