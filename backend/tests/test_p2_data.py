import unittest
from datetime import date
from unittest.mock import patch

import akshare
from pandas import DataFrame

from app.providers import p2_data


class P2DataTests(unittest.TestCase):
    def test_limit_flags_distinguish_touched_and_closed(self):
        rows = [
            {"trade_date": "2026-12-08", "high": 11, "low": 9, "close": 10.5},
            {"trade_date": "2026-12-09", "high": 10.5, "low": 9.1, "close": 10},
        ]
        with patch.object(p2_data, "_tushare", return_value=[
            {"trade_date": "20261208", "up_limit": 11, "down_limit": 9},
            {"trade_date": "20261209", "up_limit": 11, "down_limit": 9},
        ]):
            status, reason = p2_data.attach_limits("600519", rows)
        self.assertEqual(status, "ok")
        self.assertFalse(reason)
        self.assertTrue(rows[0]["price_limit"]["upper_touched"])
        self.assertFalse(rows[0]["price_limit"]["close_at_upper"])
        self.assertFalse(rows[1]["price_limit"]["upper_touched"])
        self.assertFalse(rows[1]["price_limit"]["lower_touched"])

    def test_missing_tushare_token_marks_limit_data_uncovered(self):
        rows = [{"trade_date": "2026-12-08", "high": 10, "low": 9, "close": 9.5}]
        with patch.dict("os.environ", {}, clear=True), patch.object(p2_data, "_tushare", return_value=None):
            status, reason = p2_data.attach_limits("600519", rows)
        self.assertEqual(status, "not_configured")
        self.assertIn("未覆盖", reason)
        self.assertIsNone(rows[0]["price_limit"])

    def test_akshare_money_flow_keeps_yuan_amounts_and_missing_dates(self):
        daily = [{"date": "2026-12-08"}, {"date": "2026-12-09"}, {"date": "2026-12-10"}]
        frame = DataFrame([
            (date(2026, 12, 8), float("nan")),
            (date(2026, 12, 9), -95_000_000),
            (date(2026, 12, 10), 0),
        ], columns=["日期", "主力净流入-净额"])
        with patch.dict(p2_data._cache, clear=True), \
             patch.object(p2_data.live, "_cached", return_value=daily), \
             patch.object(akshare, "stock_individual_fund_flow", return_value=frame) as history, \
             patch.object(p2_data, "_tushare", side_effect=AssertionError("unexpected Tushare call")):
            result = p2_data.money_flow("600519", "1M")
        history.assert_called_once_with(stock="600519", market="sh")
        self.assertEqual(result["source"], "eastmoney")
        self.assertEqual(result["unit"], "CNY")
        self.assertEqual(result["data_status"], "partial")
        self.assertIsNone(result["data"][0]["main_net_amount"])
        self.assertEqual(result["data"][1]["main_net_amount"], -95_000_000)
        self.assertEqual(result["data"][2]["main_net_amount"], 0)

    def test_money_flow_can_show_akshare_data_without_daily_bars(self):
        with patch.dict(p2_data._cache, clear=True), \
             patch.object(p2_data.live, "_cached", return_value=[]), \
             patch.object(p2_data, "_akshare_money_flow", return_value={"20240102": 115_000}):
            result = p2_data.money_flow("600519", "1M")

        self.assertEqual(result["data_status"], "partial")
        self.assertEqual(result["data"][0]["main_net_amount"], 115_000)


if __name__ == "__main__":
    unittest.main()
