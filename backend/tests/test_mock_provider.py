import unittest
from datetime import datetime, timedelta

from app.providers import mock


class MockProviderTests(unittest.TestCase):
    def test_intraday_series_uses_two_trading_sessions_and_matches_close(self):
        for index in mock.overview("1M")["indices"]:
            points = index["intraday"]
            times = [datetime.fromisoformat(point["timestamp"]) for point in points]
            self.assertEqual(len(points), 122)
            self.assertEqual([times[i].strftime("%H:%M") for i in (0, 60, 61, 121)],
                             ["09:30", "11:30", "13:00", "15:00"])
            self.assertTrue(all(time.utcoffset() == timedelta(hours=8) for time in times))
            self.assertEqual(points[-1]["close"], index["price"])
            self.assertGreater(len({point["close"] for point in points}), 100)

    def test_search_orders_exact_code_and_limits_results(self):
        results = mock.search(" 600519 ", 2)
        self.assertEqual(results[0]["code"], "600519")
        self.assertLessEqual(len(results), 2)
        self.assertEqual(mock.search("不存在", 8), [])

    def test_quote_and_history_share_the_closing_snapshot(self):
        quote = mock.quote("600519")
        history = mock.history("600519", "1M")
        self.assertEqual(quote["price"], history["data"][-1]["close"])
        self.assertEqual(quote["open"], history["data"][-1]["open"])
        self.assertEqual(quote["volume"], history["data"][-1]["volume"])
        self.assertEqual(len(history["data"]), 22)

    def test_overview_industry_samples_match_market_breadth(self):
        overview = mock.overview("3M")
        self.assertEqual(len(overview["indices"]), 3)
        self.assertEqual(len(overview["featured"]), 4)
        self.assertTrue(all(len(index["trend"]) == 64 for index in overview["indices"]))
        self.assertEqual(len(overview["sectors"]), 5)
        stocks = []
        for sector in overview["sectors"]:
            members = sector["stocks"]
            self.assertEqual(len(members), 3)
            self.assertTrue(all(stock["industry"] == sector["name"] for stock in members))
            leader = max(members, key=lambda stock: stock["change_percent"])
            self.assertEqual(sector["leader"]["code"], leader["code"])
            self.assertEqual(sector["estimated_turnover"], sum(stock["estimated_turnover"] for stock in members))
            stocks.extend(members)
        self.assertEqual({stock["code"] for stock in stocks}, {stock["code"] for stock in mock.search("", 20)})
        self.assertEqual(overview["breadth"], {"advancing": 7, "unchanged": 2, "declining": 6, "total": 15})

    def test_peers_use_consistent_history_and_exclude_the_current_stock(self):
        stock = mock.quote("600519")
        self.assertEqual({peer["code"] for peer in stock["peers"]}, {"000568", "000858"})
        for row in [stock, *stock["peers"]]:
            year = mock.history(row["code"], "1Y")["data"]
            month = mock.history(row["code"], "1M")["data"]
            self.assertEqual(month, year[-22:])
            expected = round((year[-1]["close"] / year[-21]["close"] - 1) * 100, 2)
            self.assertEqual(row["return_20d"], expected)
        self.assertEqual(stock["previous_close"], mock.history(stock["code"], "1M")["data"][-2]["close"])

    def test_bar_dates_are_ascending_and_unique(self):
        dates = [bar["date"] for bar in mock.history("002594", "1Y")["data"]]
        self.assertEqual(dates, sorted(set(dates)))
        self.assertEqual(len(dates), 252)

    def test_market_movers_and_extremes_match_history(self):
        overview = mock.overview("1M")
        highs = lows = 0
        for sector in overview["sectors"]:
            self.assertEqual(sector["return_20d"], round(sum(row["return_20d"] for row in sector["stocks"]) / len(sector["stocks"]), 2))
            for row in sector["stocks"]:
                bars = mock.history(row["code"], "1Y")["data"]
                quote = mock.quote(row["code"])
                volume_average = sum(bar["volume"] for bar in bars[-21:-1]) / 20
                self.assertEqual(row["relative_volume"], round(bars[-1]["volume"] / volume_average, 2))
                self.assertEqual(row["relative_volume"], quote["relative_volume"])
                self.assertEqual(row["amplitude_percent"], round((bars[-1]["high"] - bars[-1]["low"]) / quote["previous_close"] * 100, 2))
                highs += bars[-1]["high"] > max(bar["high"] for bar in bars[:-1])
                lows += bars[-1]["low"] < min(bar["low"] for bar in bars[:-1])
        self.assertEqual(overview["new_extremes"], {"high": highs, "low": lows})

    def test_breadth_timeline_matches_each_sample_on_the_latest_day(self):
        overview = mock.overview("1M")
        timeline = overview["breadth_history"]
        self.assertEqual(len(timeline), 60)
        self.assertEqual([row["date"] for row in timeline], sorted({row["date"] for row in timeline}))
        latest = timeline[-1]
        counts = {"high": 0, "low": 0}
        for sector in overview["sectors"]:
            for row in sector["stocks"]:
                bars = mock.history(row["code"], "1M")["data"]
                self.assertEqual(bars[-1]["date"], latest["date"])
                counts["high"] += bars[-1]["high"] > max(bar["high"] for bar in bars[-21:-1])
                counts["low"] += bars[-1]["low"] < min(bar["low"] for bar in bars[-21:-1])
        self.assertEqual({key: latest[key] for key in counts}, counts)

    def test_community_and_editorial_symbols_reference_the_sample_universe(self):
        editorial = mock.overview("1M")["editorial"]
        self.assertTrue(editorial["ipo"])
        for section in ("ideas", "community", "news"):
            with self.subTest(section=section):
                self.assertTrue(editorial[section])
                self.assertTrue(all(row["code"] in mock.STOCKS for row in editorial[section]))


if __name__ == "__main__":
    unittest.main()
