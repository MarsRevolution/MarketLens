import unittest
from io import BytesIO
from unittest.mock import patch

from app.providers import live
from app.providers.live import _row


class LiveProviderTests(unittest.TestCase):
    def test_eastmoney_quote_fields_are_normalized_to_market_contract(self):
        item = _row({"f12": "600519", "f14": "贵州茅台", "f2": 1470.58, "f3": 0.81,
                     "f4": 11.8, "f5": 38560, "f6": 1086622066, "f7": 2.4,
                     "f9": 20.1, "f10": 1.2, "f12": "600519", "f14": "贵州茅台",
                     "f15": 1486.43, "f16": 1450.1, "f17": 1464.33, "f18": 1458.78,
                     "f20": 1840000000000, "f100": "白酒"})
        self.assertEqual((item["code"], item["exchange"], item["industry"]), ("600519", "SH", "白酒"))
        self.assertEqual(item["volume"], 3856000)
        self.assertEqual(item["estimated_turnover"], 1086622066)
        self.assertFalse(item["is_mock"])

    def test_search_distinguishes_stock_from_index_and_accepts_beijing_suffix(self):
        rows = [{"f12": "000001", "f14": "平安银行"},
                {"f12": "920002", "f14": "万达轴承"}]
        with patch.object(live, "_ensure_market_snapshot"), patch.object(
            live, "_market_snapshot", {"rows": rows}
        ), patch.object(live, "_cache", {}):
            self.assertEqual([item["exchange"] for item in live.search("000001", 8)], ["SZ"])
            self.assertEqual(live.search("sh000001", 8), [])
            self.assertEqual(live.search("920002.BJ", 8)[0]["exchange"], "BJ")

    def test_market_snapshot_reads_all_pages_and_counts_unpriced_listings(self):
        rows = [{"f12": f"{600000 + offset:06d}", "f2": None} for offset in range(100)]
        with patch.object(live, "urlopen", return_value=BytesIO(b'"101"')), patch.object(
            live, "_sina_market_page", side_effect=lambda page: rows if page == 1 else [{"f12": "920002"}]
        ) as fetch, patch.object(live, "_market_snapshot", {"rows": []}), patch.object(
            live, "_market_refresh_after", 0
        ), patch.object(live, "_market_refreshing", True), patch.object(live, "_overview_cache", {}):
            live._refresh_market_snapshot()
            self.assertEqual(sorted(call.args[0] for call in fetch.call_args_list), [1, 2])
            self.assertEqual(live._market_snapshot["expected"], 101)
            self.assertTrue(live._market_snapshot["complete"])
            self.assertEqual(len(live._market_snapshot["rows"]), 101)

    def test_beijing_history_uses_its_exchange_symbol(self):
        data = b'[{"day":"2026-12-04","open":"47.16","close":"44.11","high":"47.90","low":"44.07","volume":"1328900"}]'
        with patch.object(live, "urlopen", return_value=BytesIO(data)) as request:
            self.assertEqual(live._bars("920002")[0]["close"], 44.11)
            self.assertIn("symbol=bj920002", request.call_args.args[0].full_url)


if __name__ == "__main__":
    unittest.main()
