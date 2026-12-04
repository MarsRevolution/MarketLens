import contextlib
from datetime import datetime, timedelta
from io import BytesIO, StringIO
import sys
import tempfile
import unittest
import json
import sqlite3
from pathlib import Path
from unittest.mock import patch

from app.providers import article_text, intel, watch_polling, web_search


class IntelTests(unittest.TestCase):
    def test_clean_text_removes_markup_entities_and_disclaimer(self):
        self.assertEqual(intel.clean_text("<p>公司&nbsp;公告</p><p>免责声明：仅供参考</p>"), "公司 公告")

    def test_fetch_is_idempotent_and_stores_both_text_versions(self):
        item = {"source": "eastmoney_news", "title": "标题", "raw_content": "<p>正文&nbsp;内容</p>",
                "url": "https://example.com/a", "published_at": "2026-12-02 10:00"}
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.object(intel, "_eastmoney_news", return_value=[item]), \
                patch.object(intel, "_eastmoney_announcements", return_value=[]), \
                patch.object(intel, "_cninfo_announcements", return_value=[]):
            first = intel.fetch("600519")
            second = intel.fetch("600519")
            stored = intel.list_items("600519")["items"]
        self.assertEqual((first["inserted"], second["inserted"], second["skipped"]), (1, 0, 1))
        self.assertEqual((stored[0]["raw_content"], stored[0]["clean_content"]), ("<p>正文&nbsp;内容</p>", "正文 内容"))

    def test_full_articles_normalize_dates_and_deduplicate_across_sources(self):
        article = {"source": "eastmoney_news", "title": "<em>贵州茅台</em>发布公告", "raw_content": "摘要",
                   "body_kind": "summary", "url": "https://finance.eastmoney.com/a/202612000000000000.html",
                   "published_at": "2026-12-02T02:30:47Z"}
        mirror = {**article, "source": "cninfo_announcement", "published_at": "2026-12-02", "body_kind": "title"}
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.object(intel, "_eastmoney_news", return_value=[article]), \
                patch.object(intel, "_eastmoney_announcements", return_value=[]), \
                patch.object(intel, "_cninfo_announcements", return_value=[mirror]), \
                patch.object(intel, "article_body", return_value="<p>正文一</p><p>正文二</p>") as load:
            first = intel.fetch("SH600519")
            second = intel.fetch("600519.SH")
            rows = intel.list_items("600519.SH")["items"]
        self.assertEqual((first["inserted"], second["inserted"], second["skipped"]), (1, 0, 2))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["published_at"], "2026-12-02 10:30")
        self.assertEqual(rows[0]["raw_content"], "<p>正文一</p><p>正文二</p>")
        self.assertEqual(rows[0]["clean_content"], "正文一\n正文二")
        load.assert_called_once()

    def test_article_parser_extracts_only_the_article_container(self):
        parser = article_text._ArticleBody()
        parser.feed('<div>导航</div><div id="ContentBody"><p>甲&nbsp;乙</p><div><p>第二段</p></div></div><p>评论</p>')
        self.assertTrue(parser.complete)
        self.assertEqual("".join(parser.parts), "<p>甲&nbsp;乙</p><div><p>第二段</p></div>")
        self.assertEqual(article_text._article_url("http://finance.eastmoney.com/a/123.html?from=app"),
                         "https://finance.eastmoney.com/a/123.html")
        self.assertEqual(article_text._article_url("https://finance.eastmoney.com.example.org/a/123.html"), "")

    def test_deduplicates_original_article_url_when_titles_differ(self):
        item = {"source": "eastmoney_news", "title": "茅台上涨", "raw_content": "正文",
                "url": "https://example.com/a", "published_at": "2026-12-04 11:30"}
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"):
            self.assertEqual(intel.save_items("600519", [item], [])["inserted"], 1)
            self.assertEqual(intel.save_items("600519", [{**item, "title": "茅台 上涨"}], [])["skipped"], 1)
            with contextlib.closing(intel._db()) as conn, conn:
                conn.execute("""INSERT INTO stock_intel
                    (stock_code,query,source,title,raw_content,clean_content,url,content_hash,published_at,fetched_at)
                    SELECT stock_code,query,source,'茅台 上涨',raw_content,clean_content,url,'legacy-duplicate',
                           published_at,fetched_at FROM stock_intel""")
            self.assertEqual(intel.list_items("600519")["total"], 1)

    def test_new_intel_collector_keeps_and_upgrades_legacy_records(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"):
            with contextlib.closing(sqlite3.connect(intel.DB_PATH)) as conn, conn:
                conn.execute("""CREATE TABLE stock_intel (
                    id INTEGER PRIMARY KEY, stock_code TEXT, query TEXT, source TEXT, title TEXT, raw_content TEXT,
                    clean_content TEXT, url TEXT, content_hash TEXT UNIQUE, published_at TEXT, fetched_at TEXT)""")
                conn.execute("INSERT INTO stock_intel VALUES (1,?,?,?,?,?,?,?,?,?,?)", (
                    "600519", "600519", "eastmoney_news", "旧标题", "<p>旧摘要</p>", "旧摘要",
                    "https://finance.eastmoney.com/a/123.html", "legacy-hash", "2026-12-02T02:30:47Z",
                    "2026-12-03 10:00:00",
                ))
            self.assertEqual(intel.list_items("600519")["items"][0]["published_at"], "2026-12-02 10:30")
            record = dict(source="eastmoney_news", title="旧标题", raw_content="<p>更新后的完整正文</p>",
                          body_kind="body", url="https://finance.eastmoney.com/a/123.html", published_at="2026-12-02")
            self.assertEqual(intel.save_items("600519", [record], [])["inserted"], 0)
            stored = intel.list_items("600519")["items"]
            self.assertEqual([(item["id"], item["body_kind"], item["clean_content"]) for item in stored],
                             [(1, "body", "更新后的完整正文")])

    def test_cli_prints_ten_raw_bodies_and_second_run_inserts_zero(self):
        import runpy
        cli = runpy.run_path(str(Path(__file__).resolve().parents[2] / "adapter.py"))["main"]
        records = [dict(source="eastmoney_news", title=f"新闻 {i}", raw_content=f"<p>正文 {i}</p>",
                        body_kind="body", url=f"https://finance.eastmoney.com/a/{i}.html",
                        published_at="2026-12-02 10:00") for i in range(10)]
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.object(intel, "collect_items", return_value=(records, [])), \
                patch.object(sys, "argv", ["adapter.py", "600519"]), patch.object(sys, "path", sys.path.copy()):
            for expected in (10, 0):
                stdout, stderr = StringIO(), StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    self.assertEqual(cli(), 0)
                self.assertEqual(len(stdout.getvalue().splitlines()), 10)
                self.assertEqual(json.loads(stderr.getvalue())["inserted"], expected)

    def test_watchlist_polling_tracks_selected_stocks_and_removals(self):
        first, second = "a" * 32, "b" * 32
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.object(intel, "fetch", return_value={"fetched": 2, "errors": []}) as fetch:
            watch_polling.replace_watchlist(first, ["600519", "000001", "600519"])
            watch_polling.replace_watchlist(second, ["000001"])
            watch_polling.refresh_watchlists()
            self.assertEqual(sorted(call.args[0] for call in fetch.call_args_list), ["000001", "600519"])
            self.assertEqual([row["code"] for row in watch_polling.watch_status(first)["stocks"]], ["000001", "600519"])
            self.assertTrue(watch_polling.watch_status(second)["stocks"][0]["last_success"])
            watch_polling.replace_watchlist(first, [])
            fetch.reset_mock()
            watch_polling.refresh_watchlists()
            fetch.assert_called_once_with("000001", 12)
            self.assertEqual(watch_polling.watch_status(first)["stocks"], [])

    def test_guba_post_maps_real_engagement_and_source_link(self):
        from io import BytesIO
        from unittest.mock import patch
        payload = {"re": [{"post_id": 123, "post_title": " 真实讨论 ", "post_publish_time": "2026-12-02 10:00:00",
            "user_nickname": "投资者", "post_click_count": 87, "post_comment_count": 6,
            "stockbar_name": "贵州茅台吧"}]}
        class Response(BytesIO):
            def __enter__(self): return self
            def __exit__(self, *_args): self.close()
        with patch("app.providers.intel.urlopen", return_value=Response(json.dumps(payload).encode())):
            posts = intel._guba_posts("600519")
        self.assertEqual((posts[0]["title"], posts[0]["views"], posts[0]["comments"]), ("真实讨论", 87, 6))
        self.assertEqual(posts[0]["url"], "https://guba.eastmoney.com/news,600519,123.html")

    def test_guba_page_fallback_parses_embedded_article_list(self):
        from io import BytesIO
        class Response(BytesIO):
            def __enter__(self): return self
            def __exit__(self, *_args): self.close()
        page = '<script>var article_list={"re":[{"post_id":456,"post_title":"页面帖子","post_click_count":12,"post_comment_count":3,"post_publish_time":"2026-12-04 09:00"}]};</script>'
        with patch("app.providers.intel.urlopen", side_effect=[Response(b'{"re":[]}'), Response(page.encode("utf-8"))]):
            posts = intel._guba_posts("600519", 5)
        self.assertEqual((posts[0]["id"], posts[0]["title"], posts[0]["views"]), ("456", "页面帖子", 12))

    def test_busy_guba_preserves_successful_cache_and_reports_failure(self):
        from contextlib import nullcontext
        from io import BytesIO

        def respond(request, **_options):
            body = b'{"re":[],"me":"busy [00009]"}' if "GetData.aspx" in request.full_url else b"<title>Verification</title>"
            return nullcontext(BytesIO(body))

        previous = {"ideas": [{"id": "456"}], "community": [{"code": "600519"}],
                    "errors": [], "updated_at": "2026-12-04T10:00:00+08:00"}
        with patch.object(intel, "_community_cache", previous), patch.object(intel, "urlopen", side_effect=respond):
            state = intel.refresh_community()
        self.assertEqual(state["ideas"], [{"id": "456"}])
        self.assertEqual(state["updated_at"], "2026-12-04T10:00:00+08:00")
        self.assertTrue(state["errors"])
        self.assertTrue(all("00009" in error for error in state["errors"]))

    def test_guba_snapshot_survives_restart_and_busy_refresh(self):
        empty = {"ideas": [], "community": [], "errors": [], "updated_at": ""}
        result = {"ideas": [{"id": "123"}], "community": [{"code": "600519"}], "errors": []}
        busy = {**empty, "errors": ["600519: 股吧接口繁忙（00009）"]}
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"):
            with patch.object(intel, "_community_cache", empty.copy()), patch.object(intel, "community", return_value=result):
                timestamp = intel.refresh_community()["updated_at"]
            with patch.object(intel, "_community_cache", empty.copy()), patch.object(intel, "community", return_value=busy):
                intel.restore_community_cache()
                restored = intel.refresh_community()
                self.assertEqual(restored["ideas"], result["ideas"])
                self.assertEqual(restored["updated_at"], timestamp)
                self.assertEqual(restored["errors"], busy["errors"])
                self.assertTrue(restored["cached"])

    def test_fetch_aggregates_both_announcement_sources_and_ranks_by_relevance(self):
        news = {"source": "eastmoney_news", "title": "普通市场消息", "raw_content": "市场消息",
                "url": "https://example.com/news", "published_at": "2026-12-02 10:00"}
        eastmoney = {**news, "source": "eastmoney_announcement", "title": "贵州茅台业绩公告",
                     "url": "https://example.com/em"}
        cninfo = {**news, "source": "cninfo_announcement", "title": "贵州茅台回购公告",
                  "url": "https://example.com/cninfo"}
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.object(intel, "_eastmoney_news", return_value=[news]), \
                patch.object(intel, "_eastmoney_announcements", return_value=[eastmoney]), \
                patch.object(intel, "_cninfo_announcements", return_value=[cninfo]):
            result = intel.fetch("600519")
            items = intel.list_items("600519", sort="hot")["items"]
            announcements = intel.list_items("600519", source="announcement")["items"]
        self.assertEqual(result["fetched"], 3)
        self.assertEqual({item["source"] for item in items}, {"eastmoney_news", "eastmoney_announcement", "cninfo_announcement"})
        self.assertIn("公告", items[0]["title"])
        self.assertEqual({item["source"] for item in announcements}, {"eastmoney_announcement", "cninfo_announcement"})

    def test_hot_ranking_applies_limit_after_freshness_and_engagement(self):
        now = datetime.now(intel.CHINA_TIME)
        ordinary = dict(source="eastmoney_guba", title="普通讨论", raw_content="摘要",
                        url="https://example.com/ordinary", published_at=now.isoformat())
        popular = {**ordinary, "title": "贵州茅台股东讨论", "url": "https://example.com/popular",
                   "published_at": (now - timedelta(hours=25)).isoformat(), "views": 20, "comments": 5}
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"):
            intel.save_items("600519", [ordinary, popular], [])
            latest = intel.list_items("600519", "discussion", "time", limit=1)["items"][0]
            hottest = intel.list_items("600519", "discussion", "hot", limit=1)["items"][0]
        self.assertEqual(latest["title"], ordinary["title"])
        self.assertEqual(hottest["title"], popular["title"])
        self.assertGreater(hottest["score"], 5)

    def test_manual_fetch_merges_tavily_news_and_public_discussions(self):
        def respond(request, **_options):
            self.assertEqual(request.full_url, "https://api.tavily.com/search")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-key")
            query = json.loads(request.data)
            self.assertIn("贵州茅台", query["query"])
            snippet = {"title": "贵州茅台", "content": "<p>来源摘要</p>", "published_date": "Tue, 11 Mar 2025 17:00:00 GMT"}
            if query["topic"] == "news":
                self.assertIn("最新研报 催化", query["query"])
                rows = [{**snippet, "url": "https://example.com/report"}]
            else:
                self.assertIn("xueqiu.com", query["include_domains"])
                rows = [{**snippet, "url": "https://www.xueqiu.com/S/SH600519"},
                        {**snippet, "title": "贵州茅台雪球讨论", "url": "https://xueqiu.com/123/456?from=search"},
                        {**snippet, "title": "贵州茅台淘股吧讨论", "url": "https://tgb.cn/a/abc123"}]
            return BytesIO(json.dumps({"results": rows}).encode())

        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.dict("os.environ", {"TAVILY_API_KEY": "test-key"}), \
                patch.object(intel, "collect_items", return_value=([], [])), \
                patch.object(web_search, "urlopen", side_effect=respond):
            first = intel.fetch_with_search("600519")
            second = intel.fetch_with_search("600519")
            hotspots = intel.list_items("600519", source="hotspot")["items"]
            discussions = intel.list_items("600519", source="discussion")["items"]
        self.assertEqual((first["web_search"], first["inserted"], second["skipped"]), ("ok", 3, 3))
        self.assertEqual(hotspots[0]["published_at"], "2025-03-12 01:00")
        self.assertEqual(hotspots[0]["clean_content"], "来源摘要")
        self.assertEqual({item["source"] for item in discussions}, {"xueqiu_discussion", "taoguba_discussion"})
        self.assertTrue(all(item["views"] is None and item["comments"] is None for item in discussions))

    def test_hotspots_uses_search_api_and_stores_results(self):
        items = [{"source": "eastmoney_news", "title": "A股热点公告", "raw_content": "业绩公告",
                  "url": "https://example.com/hot", "published_at": "2026-12-02 10:00"}]
        with tempfile.TemporaryDirectory() as temp, patch.object(intel, "DB_PATH", Path(temp) / "intel.db"), \
                patch.object(intel, "_eastmoney_news", return_value=items), patch.object(intel, "_hotspot_cache", (0, {})):
            result = intel.hotspots(5)
            saved = intel.list_items("A股 热点")["items"]
        self.assertEqual(result["source"], "eastmoney_search_api")
        self.assertEqual(result["items"][0]["title"], "A股热点公告")
        self.assertEqual(len(saved), 1)

    def test_community_posts_and_symbols_are_ranked_by_real_engagement(self):
        posts = {
            "600519": [{"id": "a", "code": "600519", "title": "茅台帖子", "summary": "茅台帖子", "body": "茅台帖子",
                        "author": "用户", "date": "2026-12-04 10:00", "topic": "贵州茅台吧", "views": 10,
                        "comments": 1, "url": "https://example.com/a", "source": "eastmoney_guba"}],
            "300750": [{"id": "b", "code": "300750", "title": "宁德帖子", "summary": "宁德帖子", "body": "宁德帖子",
                        "author": "用户", "date": "2026-12-03 10:00", "topic": "宁德时代吧", "views": 500,
                        "comments": 10, "url": "https://example.com/b", "source": "eastmoney_guba"}],
        }
        with patch.object(intel, "_guba_posts", side_effect=lambda code, _limit: posts[code]):
            result = intel.community(["600519", "300750"])
        self.assertEqual(result["ideas"][0]["code"], "300750")
        self.assertEqual(result["community"][0]["code"], "300750")


if __name__ == "__main__":
    unittest.main()
