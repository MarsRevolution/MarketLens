"""Real A-share news and disclosure collection with local idempotent storage."""
from __future__ import annotations

import hashlib
import html
import json
import math
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.providers import web_search
from app.providers.article_text import article_body

DB_PATH = Path(os.getenv("INTEL_DB_PATH", Path(__file__).resolve().parents[3] / "stock_intel.db"))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36", "Referer": "https://www.eastmoney.com/"}
GUBA_URL = "https://guba.eastmoney.com/interface/GetData.aspx"
CHINA_TIME = timezone(timedelta(hours=8))
STOCK_CODE = re.compile(r"(?:SH|SZ|BJ)?([0-9]{6})(?:\.(?:SH|SZ|BJ))?", re.IGNORECASE)
NON_ARTICLE_URLS = ("", "https://www.cninfo.com.cn/", "https://data.eastmoney.com/notices/")
STOCK_NAMES = {"600519": "贵州茅台", "300750": "宁德时代", "000001": "平安银行"}
SOURCE_GROUPS = {
    "news": ("eastmoney_news",),
    "announcement": ("eastmoney_announcement", "cninfo_announcement"),
    "discussion": ("eastmoney_guba", "xueqiu_discussion", "taoguba_discussion"),
    "hotspot": ("tavily_news",),
}
SOURCES = {"all", *SOURCE_GROUPS, *(source for group in SOURCE_GROUPS.values() for source in group)}
_feed_cache: tuple[float, list[dict]] = (0, [])
_hotspot_cache: tuple[float, dict] = (0, {})
_community_cache: dict = {"ideas": [], "community": [], "errors": [], "updated_at": ""}


def _db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS stock_intel (
        id INTEGER PRIMARY KEY AUTOINCREMENT, stock_code TEXT NOT NULL, query TEXT NOT NULL,
        source TEXT NOT NULL, title TEXT NOT NULL, raw_content TEXT NOT NULL,
        clean_content TEXT NOT NULL, url TEXT NOT NULL, content_hash TEXT NOT NULL UNIQUE,
        published_at TEXT NOT NULL, fetched_at TEXT NOT NULL, body_kind TEXT NOT NULL DEFAULT 'unknown',
        views INTEGER, comments INTEGER)""")
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS intel_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            intel_id INTEGER NOT NULL REFERENCES stock_intel(id),
            revision INTEGER NOT NULL,
            seen_at TEXT NOT NULL,
            published_at TEXT NOT NULL,
            time_precision TEXT NOT NULL,
            title TEXT NOT NULL,
            body_kind TEXT NOT NULL,
            body_hash TEXT NOT NULL,
            raw_content TEXT NOT NULL,
            clean_content TEXT NOT NULL,
            source TEXT NOT NULL,
            url TEXT NOT NULL,
            UNIQUE (intel_id, revision)
        );
        CREATE INDEX IF NOT EXISTS intel_versions_seen
            ON intel_versions (intel_id, seen_at);
    """)
    migrations = {"body_kind": "TEXT NOT NULL DEFAULT 'unknown'", "views": "INTEGER", "comments": "INTEGER"}
    if migrations.keys() - {column["name"] for column in conn.execute("PRAGMA table_info(stock_intel)")}:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            missing = migrations.keys() - {column["name"] for column in conn.execute("PRAGMA table_info(stock_intel)")}
            for column in missing:
                conn.execute(f"ALTER TABLE stock_intel ADD COLUMN {column} {migrations[column]}")
            if "body_kind" in missing:
                legacy_rows = conn.execute("SELECT id, published_at FROM stock_intel").fetchall()
                conn.executemany("UPDATE stock_intel SET published_at = ? WHERE id = ?", [
                    (normalized, row["id"]) for row in legacy_rows
                    if (normalized := published_time(row["published_at"])) != row["published_at"]
                ])
    return conn


def _publication(value, source: str) -> tuple[str, str]:
    normalized = published_time(value)
    if not normalized:
        return "", "unknown"
    if source in {"tavily_news", "xueqiu_discussion", "taoguba_discussion"}:
        return normalized, "estimated"
    raw = str(value).strip()
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日?", raw):
        return normalized[:10], "date"
    if re.fullmatch(r"[0-9]{10}|[0-9]{13}", raw):
        stamp = raw
        return datetime.fromtimestamp(int(stamp) / (1000 if len(stamp) == 13 else 1), CHINA_TIME).isoformat(), "second"
    if re.search(r"\d{1,2}:\d{2}:\d{2}", raw):
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            return (parsed if parsed.tzinfo else parsed.replace(tzinfo=CHINA_TIME)).isoformat(), "second"
        except ValueError:
            pass
    return normalized, "minute"


def _save_version(conn: sqlite3.Connection, intel_id: int, seen_at: str,
                  item: dict, title: str, clean: str, kind: str) -> None:
    source, url = item["source"], item.get("url", "")
    published, precision = _publication(item.get("publication_raw", item.get("published_at")), source)
    body_hash = hashlib.sha256(clean.encode("utf-8")).hexdigest()
    fields = (published, precision, title, kind, body_hash, source, url)
    previous = conn.execute("""
        SELECT 1 FROM intel_versions WHERE intel_id = ?
        AND (published_at, time_precision, title, body_kind, body_hash, source, url) = (?, ?, ?, ?, ?, ?, ?)
    """, (intel_id, *fields)).fetchone()
    if previous:
        return
    revision = conn.execute("SELECT COALESCE(MAX(revision), 0) + 1 FROM intel_versions WHERE intel_id = ?",
                            (intel_id,)).fetchone()[0]
    conn.execute("""
        INSERT INTO intel_versions
            (intel_id, revision, seen_at, published_at, time_precision, title,
             body_kind, body_hash, raw_content, clean_content, source, url)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (intel_id, revision, seen_at, published, precision, title, kind, body_hash,
          item.get("raw_content", ""), clean, source, url))


def stock_code(value: str) -> str:
    match = STOCK_CODE.fullmatch(value.strip())
    return match[1] if match else ""


def published_time(value: str) -> str:
    stamp = str(value or "").strip().replace("/", "-").replace("年", "-").replace("月", "-").replace("日", " ")
    try:
        if re.fullmatch(r"[0-9]{10}|[0-9]{13}", stamp):
            parsed = datetime.fromtimestamp(int(stamp) / (1000 if len(stamp) == 13 else 1), CHINA_TIME)
        else:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if parsed.tzinfo is not None:
            parsed = parsed.astimezone(CHINA_TIME)
        return parsed.strftime("%Y-%m-%d %H:%M")
    except (ValueError, OverflowError, OSError):
        return ""


def clean_text(raw: str) -> str:
    value = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw or "", flags=re.I | re.S)
    value = re.sub(r"</(?:p|div|li|h[1-6])\s*>|<br\b[^>]*>", "\n", value, flags=re.I)
    value = re.sub(r"<[^>]+>", " ", value)
    value = html.unescape(value).replace("\xa0", " ")
    value = re.sub(r"[（(]文章来源[:：][^）)\n]+[）)]", "", value)
    value = re.sub(r"(?m)^[ \t]*(?:文章来源|责任编辑|原标题)[:：][^\n]*$", "", value)
    value = re.sub(r"免责声明[:：]?.*$|郑重声明[:：]?.*$|点击查看原文.*$", "", value, flags=re.S)
    return "\n".join(line for part in value.splitlines() if (line := re.sub(r"\s+", " ", part).strip()))


def _get(url: str, params: dict[str, Any]) -> dict:
    return _request(url + "?" + urlencode(params), HEADERS)


def _request(url: str, headers: dict[str, str], data: bytes | None = None) -> dict:
    request = Request(url, data=data, headers=headers)
    with urlopen(request, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def _guba_posts(code: str, limit: int = 15) -> list[dict]:
    params = {"code": code, "ps": limit, "p": 1, "sorttype": 2,
        "plat": "Web", "version": 300, "product": "Guba"}
    url = GUBA_URL + "?" + urlencode({"path": "webarticlelist/api/Article/Articlelist",
        "param": json.dumps(params, separators=(",", ":"))})
    request = Request(url, headers={**HEADERS, "Referer": f"https://guba.eastmoney.com/list,{code}.html"})
    try:
        with urlopen(request, timeout=12) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError):
        data = {}
    rows = data.get("re", [])
    if not rows:
        request = Request(f"https://guba.eastmoney.com/list,{code}.html", headers=HEADERS)
        with urlopen(request, timeout=8) as response:
            page = response.read().decode("utf-8", "replace")
        marker = re.search(r"article_list\s*=\s*", page)
        if marker:
            try: rows = json.JSONDecoder().raw_decode(page[marker.end():])[0].get("re", [])
            except (ValueError, AttributeError): rows = []
        if not rows and "00009" in str(data.get("me", "")):
            raise ValueError("股吧接口繁忙（00009）")
        if not rows and not marker:
            raise ValueError("股吧未返回可读取的帖子列表")
    posts = []
    for post in rows[:limit]:
        post_id = str(post.get("post_id", ""))
        title = clean_text(post.get("post_title", ""))
        if not title or not post_id:
            continue
        published = post.get("post_publish_time", "")
        posts.append({"id": post_id, "code": code, "title": title,
            "summary": title, "body": title, "author": clean_text(post.get("user_nickname", "股吧用户")),
            "date": published, "topic": post.get("stockbar_name", f"{code} 股吧"),
            "views": int(post.get("post_click_count", 0) or 0),
            "comments": int(post.get("post_comment_count", 0) or 0),
            "url": f"https://guba.eastmoney.com/news,{code},{post_id}.html",
            "source": "eastmoney_guba"})
    return posts


def community(codes: list[str]) -> dict:
    """Fetch real stock-bar posts and rank using disclosed view/comment counts."""
    unique_codes = list(dict.fromkeys(code for code in codes if re.fullmatch(r"\d{6}", code)))[:6]
    errors = []
    def load(code: str) -> list[dict]:
        try:
            return _guba_posts(code, 15)
        except ValueError as exc:
            errors.append(f"{code}: {exc}")
            return []
        except Exception as exc:
            errors.append(f"{code}: {type(exc).__name__}")
            return []
    with ThreadPoolExecutor(max_workers=6) as pool:
        batches = list(pool.map(load, unique_codes))
    posts = [post for batch in batches for post in batch]
    posts.sort(key=lambda post: (post["views"] + post["comments"] * 5, post["date"]), reverse=True)
    ideas = posts[:24]
    trends = []
    for code in unique_codes:
        rows = [post for post in posts if post["code"] == code]
        if rows:
            trends.append({"code": code, "posts": len(rows),
                "views": sum(post["views"] for post in rows),
                "comments": sum(post["comments"] for post in rows),
                "url": f"https://guba.eastmoney.com/list,{code}.html"})
    trends.sort(key=lambda item: (item["views"] + item["comments"] * 5), reverse=True)
    return {"ideas": ideas, "community": trends, "errors": errors}


def _eastmoney_news(query: str, limit: int, sort: str = "时间") -> list[dict]:
    """Eastmoney public search endpoint, with title/body snippets and direct URLs."""
    page_size = min(limit, 20)
    params = {"uid": "", "keyword": query, "type": ["cmsArticleWebOld"], "client": "web",
        "clientType": "web", "clientVersion": "curr", "param": {"cmsArticleWebOld": {
            "searchScope": "全站", "sort": sort, "pageIndex": 1, "pageSize": page_size,
            "preTag": "<em>", "postTag": "</em>"}}}
    rows = []
    seen = set()
    for page in range(1, 1 + (limit + page_size - 1) // page_size):
        params["param"]["cmsArticleWebOld"]["pageIndex"] = page
        url = "https://search-api-web.eastmoney.com/search/jsonp?" + urlencode({"cb": "jQuery", "param": json.dumps(params, ensure_ascii=False)})
        try:
            request = Request(url, headers=HEADERS)
            with urlopen(request, timeout=15) as response:
                payload = response.read().decode("utf-8")
            match = re.search(r"\((\{.*\})\)\s*;?\s*$", payload, re.S)
            data = json.loads(match.group(1) if match else payload)
        except (ValueError, OSError):
            if not rows:
                raise
            break
        batch = data.get("result", {}).get("cmsArticleWebOld") or []
        for item in batch:
            key = item.get("url") or item.get("art_url") or item.get("title")
            if key not in seen:
                rows.append(item)
                seen.add(key)
        if not batch or len(rows) >= limit:
            break
    result = []
    for item in rows[:limit]:
        title = item.get("title", "")
        result.append({"source": "eastmoney_news", "title": title,
            "raw_content": item.get("content") or item.get("summary") or title,
            "body_kind": "summary" if item.get("content") or item.get("summary") else "title",
            "url": item.get("url") or item.get("art_url") or "",
            "publication_raw": item.get("date") or item.get("showTime"),
            "published_at": published_time(item.get("date") or item.get("showTime"))})
    return result


def _cninfo_announcements(query: str, code: str, limit: int) -> list[dict]:
    names = {"600519": "贵州茅台", "300750": "宁德时代", "000001": "平安银行"}
    stock = f"{code},{names[code]}" if code in names else code or ""
    if not stock and re.fullmatch(r"\d{6}", query):
        stock = query
    payload = {"pageNum": 1, "pageSize": limit, "column": "sse" if stock.startswith("6") else "szse",
        "tabName": "fulltext", "plate": "", "stock": stock, "searchkey": "" if stock else query,
        "secid": "", "category": "", "trade": "", "seDate": f"{datetime.now().year - 1}-01-01~{datetime.now().year}-12-31"}
    data = _request("https://www.cninfo.com.cn/new/hisAnnouncement/query",
        {**HEADERS, "Referer": "https://www.cninfo.com.cn/", "Content-Type": "application/x-www-form-urlencoded"},
        urlencode(payload).encode("utf-8"))
    result = []
    for item in data.get("announcements", []) or []:
        if code and item.get("secCode") and item["secCode"] != code:
            continue
        title = re.sub(r"<[^>]+>", "", item.get("announcementTitle", ""))
        path = item.get("adjunctUrl", "")
        result.append({"source": "cninfo_announcement", "title": title,
            "raw_content": item.get("announcementTitle", title), "body_kind": "title",
            "url": f"https://static.cninfo.com.cn/{path}" if path else "https://www.cninfo.com.cn/",
            "publication_raw": item.get("announcementTime"),
            "published_at": published_time(item.get("announcementTime"))})
    return result


def _eastmoney_announcements(query: str, code: str, limit: int) -> list[dict]:
    params = {"sr": -1, "page_size": limit, "page_index": 1, "ann_type": "A",
        "client_source": "web", "stock_list": code}
    data = _get("https://np-anotice-stock.eastmoney.com/api/security/ann", params)
    rows = data.get("data", {}).get("list", [])
    result = []
    for item in rows:
        if code and item.get("codes") and not any(entry.get("stock_code") == code for entry in item["codes"]):
            continue
        title = item.get("title", "")
        article = item.get("art_code", "")
        result.append({"source": "eastmoney_announcement", "title": title,
            "raw_content": item.get("content") or title, "body_kind": "summary" if item.get("content") else "title",
            "url": f"https://data.eastmoney.com/notices/detail/{code}/{article}.html" if article else "https://data.eastmoney.com/notices/",
            "publication_raw": item.get("notice_date"),
            "published_at": published_time(item.get("notice_date"))})
    return result


def _store_items(query: str, code: str, items: list[dict]) -> tuple[int, int, int]:
    body_quality = {"unknown": 0, "title": 1, "summary": 2, "body": 3, "full": 3}
    inserted = 0
    discarded = 0
    with closing(_db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        observed = datetime.now(timezone.utc)
        now = observed.astimezone(CHINA_TIME).strftime("%Y-%m-%d %H:%M:%S")
        for item in items:
            title = clean_text(item.get("title", ""))
            raw = item.get("raw_content", "")
            clean = clean_text(raw)
            if not title or not clean:
                discarded += 1
                continue
            published = published_time(item.get("published_at"))
            day = published[:10]
            key = "|".join((code, title, day, "" if day else item.get("url", "")))
            digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
            kind = item.get("body_kind", "unknown")
            if kind not in body_quality:
                kind = "unknown"
            url = item.get("url", "")
            # Older rows include the source in their hash. Match by their original fields too.
            previous = conn.execute(
                """SELECT id, source, body_kind, clean_content, published_at, fetched_at FROM stock_intel
                WHERE stock_code = ? AND (
                    (title = ? AND substr(published_at, 1, 10) = ? AND (? != '' OR url = ?))
                    OR (? AND url = ?)
                )
                ORDER BY CASE body_kind WHEN 'body' THEN 3 WHEN 'summary' THEN 2 WHEN 'title' THEN 1 ELSE 0 END DESC, id
                LIMIT 1""",
                (code, title, day, day, url, url not in NON_ARTICLE_URLS, url),
            ).fetchone()
            views, comments = item.get("views"), item.get("comments")
            if previous:
                _save_version(conn, previous["id"], observed.isoformat(), item, title, clean, kind)
                better_body = body_quality[kind] > body_quality.get(previous["body_kind"], 0)
                if views is not None or comments is not None:
                    conn.execute("UPDATE stock_intel SET views = COALESCE(?, views), comments = COALESCE(?, comments) WHERE id = ?",
                                 (views, comments, previous["id"]))
                if item["source"] == "tavily_news" and previous["source"] != "tavily_news":
                    continue
                preferred_source = previous["source"] == "tavily_news" and item["source"] != "tavily_news"
                if preferred_source or (better_body and (kind == "body" or len(clean) >= len(previous["clean_content"]))):
                    if not published or (published.endswith(" 00:00") and previous["published_at"]):
                        published = previous["published_at"]
                    conn.execute("""UPDATE stock_intel SET source = ?, raw_content = ?, clean_content = ?,
                                    url = ?, published_at = ?, body_kind = ?, fetched_at = ? WHERE id = ?""",
                                 (item["source"], raw, clean, url, published, kind, now, previous["id"]))
                continue
            cur = conn.execute("""INSERT OR IGNORE INTO stock_intel
                (stock_code,query,source,title,raw_content,clean_content,url,content_hash,published_at,fetched_at,body_kind,views,comments)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (code, query, item["source"], title, raw, clean, url, digest, published, now, kind, views, comments))
            inserted += cur.rowcount
            if cur.rowcount:
                _save_version(conn, cur.lastrowid, observed.isoformat(), item, title, clean, kind)
    return inserted, len(items) - inserted - discarded, discarded


def _rank(item: dict, query: str = "") -> float:
    text = f"{item.get('title', '')} {item.get('clean_content', item.get('raw_content', ''))}"
    score = sum(5 for word in ("涨停", "热点", "公告", "业绩", "监管", "政策", "回购", "增持", "减持") if word in text)
    terms = [term for term in re.findall(r"[\w\u4e00-\u9fff]+", query) if len(term) > 1]
    score += sum(8 for term in terms if term in text)
    stamp = item.get("published_at", "")
    try:
        published = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if published.tzinfo is None:
            published = published.replace(tzinfo=CHINA_TIME)
        age_hours = max(0, (datetime.now(CHINA_TIME) - published).total_seconds() / 3600)
        score += max(0, 24 - age_hours) / 4
    except (ValueError, TypeError):
        pass
    return score


def collect_items(query: str, limit: int = 20, *, only=None) -> tuple[list[dict], list[str]]:
    code = stock_code(query)
    search_query = STOCK_NAMES.get(code, code or query.strip())
    loaders = [("东方财富新闻", lambda: _eastmoney_news(search_query, limit))]
    if code:
        loaders.extend([
            ("东方财富公告", lambda: _eastmoney_announcements(code, code, limit)),
            ("巨潮资讯公告", lambda: _cninfo_announcements(code, code, limit)),
        ])
    if only:
        loaders = [(s,f) for s,f in loaders if s in only]
    items, errors = [], []
    with ThreadPoolExecutor(max_workers=len(loaders)) as pool:
        pending = [(source, pool.submit(load)) for source, load in loaders]
        for source, request in pending:
            try:
                items.extend(request.result())
            except Exception as exc:
                errors.append(f"{source}: {type(exc).__name__}")

    news = [item for item in items if item["source"] == "eastmoney_news" and item.get("body_kind") in {"summary", "title"} and item.get("url")]
    if news:
        links = list(dict.fromkeys(item["url"] for item in news))
        placeholders = ",".join("?" for _ in links)
        with closing(_db()) as conn:
            bodies = dict(conn.execute(
                f"SELECT url, raw_content FROM stock_intel WHERE body_kind = 'body' AND url IN ({placeholders})", links,
            ))

        def load_body(url: str) -> str:
            try:
                return article_body(url, HEADERS)
            except (ValueError, OSError):
                return ""

        missing_links = [url for url in links if url not in bodies]
        if missing_links:
            with ThreadPoolExecutor(max_workers=8) as pool:
                bodies.update(zip(missing_links, pool.map(load_body, missing_links)))
        for item in news:
            raw = bodies.get(item["url"], "")
            if clean_text(raw):
                item.update(raw_content=raw, body_kind="body")
        missing = sum(item["body_kind"] != "body" for item in news)
        if missing:
            errors.append(f"{missing} 条东方财富新闻未取得正文，保留可用摘要")
    return items, errors


def save_items(query: str, items: list[dict], errors: list[str]) -> dict:
    code = stock_code(query)
    query = code or query.strip()
    inserted, skipped, discarded = _store_items(query, code, items)
    return {"query": query, "stock_code": code, "fetched": len(items),
            "inserted": inserted, "skipped": skipped, "discarded": discarded, "errors": errors}


def fetch(query: str, limit: int = 20, *, only=None) -> dict:
    items, errors = collect_items(query, limit, only=only) if only else collect_items(query, limit)
    result = save_items(query, items, errors)
    if only:
        keys = {"东方财富新闻":"eastmoney_news","东方财富公告":"eastmoney_announcement","巨潮资讯公告":"cninfo_announcement"}
        result["counts"] = {s:sum(i["source"]==keys[s] for i in items) for s in only}
    return result


def fetch_with_search(query: str, limit: int = 20) -> dict:
    api_key = os.getenv("TAVILY_API_KEY", "").strip()
    if not api_key:
        return {**fetch(query, limit), "web_search": "disabled"}

    def search_stock() -> str:
        code = stock_code(query)
        if not code:
            return query.strip()
        if code in STOCK_NAMES:
            return f"{STOCK_NAMES[code]} {code}"
        from app.providers import live
        stocks = live.search(code, 1)
        return f"{stocks[0]['name']} {code}" if stocks and stocks[0]["code"] == code else code

    with ThreadPoolExecutor(max_workers=3) as pool:
        base = pool.submit(collect_items, query, limit)
        stock = search_stock()
        requests = {
            "热点搜索": pool.submit(web_search.search, api_key, stock),
            "讨论搜索": pool.submit(web_search.search, api_key, stock, discussion=True),
        }
        collected, problems = base.result()
        items, errors = list(collected), list(problems)
        failures = 0
        for label, request in requests.items():
            try:
                items.extend(request.result())
            except (OSError, ValueError, KeyError, TypeError) as exc:
                errors.append(f"{label}暂不可用（{type(exc).__name__}）")
                failures += 1
    status = ("ok", "partial", "unavailable")[failures]
    return {**save_items(query, items, errors), "web_search": status}


def market_feed(limit: int = 24) -> list[dict]:
    """Fetch a fresh multi-source market news feed for the home page."""
    global _feed_cache
    if _feed_cache[0] > time.time():
        return _feed_cache[1][:limit]
    items, errors = [], []
    for loader in (lambda: _eastmoney_news("A股", limit),
                   lambda: _cninfo_announcements("A股", "", min(limit, 12))):
        try: items.extend(loader())
        except Exception as exc: errors.append(f"资讯来源: {type(exc).__name__}")
    _store_items("A股", "", items)
    unique = { (item["source"], item["url"] or item["title"]): item for item in items }
    ranked = sorted(unique.values(), key=lambda item: (_rank(item, "A股"), item.get("published_at", "")), reverse=True)
    result = []
    for index, item in enumerate(ranked[:limit]):
        stamp = item.get("published_at", "")
        date, _, clock = stamp.partition(" ")
        result.append({**item, "id": f"feed-{index}", "date": date, "time": clock,
            "topic": "上市公司公告" if "announcement" in item["source"] else "财经新闻",
            "summary": clean_text(item.get("raw_content", "")), "body": clean_text(item.get("raw_content", "")),
            "score": round(_rank(item, "A股"), 2)})
    _feed_cache = (time.time() + 300, result)
    return result


def cached_market_feed(limit: int = 24) -> list[dict]:
    return _feed_cache[1][:limit]


def cached_community() -> dict:
    return _community_cache


def restore_community_cache() -> None:
    try:
        with closing(sqlite3.connect(DB_PATH)) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS guba_snapshot (
                id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL)""")
            row = conn.execute("SELECT payload FROM guba_snapshot WHERE id = 1").fetchone()
        if row:
            snapshot = json.loads(row[0])
            if isinstance(snapshot, dict) and snapshot.get("ideas"):
                _community_cache.update(snapshot, cached=True)
    except (sqlite3.Error, ValueError):
        # An unavailable local cache must not prevent the API from starting.
        return


def refresh_community() -> dict:
    codes = ["600519", "300750", "000001", "601318", "002594", "600036"]
    result = community(codes)
    if result["ideas"]:
        snapshot = {**result, "updated_at": datetime.now(CHINA_TIME).isoformat()}
        _community_cache.update(snapshot, cached=False)
        try:
            for code in codes:
                posts = [{**post, "raw_content": post["title"], "body_kind": "title", "published_at": post["date"]}
                         for post in result["ideas"] if post.get("code") == code]
                if posts:
                    _store_items(code, code, posts)
            with closing(sqlite3.connect(DB_PATH)) as conn, conn:
                conn.execute("""CREATE TABLE IF NOT EXISTS guba_snapshot (
                    id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL)""")
                conn.execute("INSERT OR REPLACE INTO guba_snapshot (id, payload) VALUES (1, ?)",
                             (json.dumps(snapshot, ensure_ascii=False),))
        except sqlite3.Error:
            pass
    else:
        _community_cache["errors"] = result["errors"]
        if _community_cache["ideas"]:
            _community_cache["cached"] = True
    return _community_cache


def community_refresh_loop() -> None:
    interval = max(60, int(os.getenv("INTEL_COMMUNITY_REFRESH_SECONDS", "300")))
    while True:
        try: refresh_community()
        except Exception as exc:
            _community_cache["errors"] = [type(exc).__name__]
        time.sleep(interval)


def hotspots(limit: int = 12) -> dict:
    """Use the Eastmoney search API for current market hot topics and rank by freshness/relevance."""
    global _hotspot_cache
    if _hotspot_cache[0] > time.time():
        return {**_hotspot_cache[1], "items": _hotspot_cache[1]["items"][:limit],
                "total": min(_hotspot_cache[1]["total"], limit)}
    queries = ("A股 热点", "A股 涨停", "A股 盘面")
    items, errors = [], []
    for query in queries:
        try:
            found = _eastmoney_news(query, limit, "相关性")
            if not found:
                found = _eastmoney_news(query, limit, "时间")
            items.extend(found)
        except Exception as exc:
            try: items.extend(_eastmoney_news(query, limit, "时间"))
            except Exception as fallback_exc:
                errors.append(f"{query}: {type(fallback_exc).__name__}")
    unique = {(item["url"] or item["title"]): item for item in items}
    ranked = sorted(unique.values(), key=lambda item: (_rank(item, "A股 热点"), item.get("published_at", "")), reverse=True)
    inserted, _, _ = _store_items("A股 热点", "", ranked)
    result = {"items": [{**item, "score": round(_rank(item, "A股 热点"), 2)} for item in ranked[:30]],
              "total": min(len(ranked), 30), "inserted": inserted, "errors": errors,
              "as_of": datetime.now().astimezone().isoformat(), "source": "eastmoney_search_api"}
    _hotspot_cache = (time.time() + 120, result)
    return {**result, "items": result["items"][:limit], "total": min(result["total"], limit)}


_refresh_lock = threading.Lock()
_refresh_state = {"last_run": "", "next_run": "", "errors": []}


def scheduled_refresh() -> dict:
    """Refresh broad market news independently of the user watchlists."""
    if not _refresh_lock.acquire(blocking=False):
        return {**_refresh_state, "running": True}
    errors = []
    try:
        feed = market_feed(20)
        if not feed:
            errors.append("市场资讯源暂不可用")
        now = datetime.now().astimezone()
        _refresh_state.update(last_run=now.isoformat(),
            next_run=(now + timedelta(seconds=max(60, int(os.getenv("INTEL_REFRESH_SECONDS", "900"))))).isoformat(),
            errors=errors)
    finally:
        _refresh_lock.release()
    return {**_refresh_state, "running": False}


def refresh_loop() -> None:
    interval = max(60, int(os.getenv("INTEL_REFRESH_SECONDS", "900")))
    while True:
        try: scheduled_refresh()
        except Exception: pass
        time.sleep(interval)


def _intel_score(item: dict, query: str, now: datetime) -> float:
    terms = set(re.findall(r"[\w]+", query.casefold()))
    if query in STOCK_NAMES:
        terms.add(STOCK_NAMES[query])
    title = item["title"].casefold()
    score = 5 * sum(term in title for term in terms)
    if item["published_at"]:
        published = datetime.fromisoformat(item["published_at"]).replace(tzinfo=CHINA_TIME)
        if timedelta() <= now - published <= timedelta(hours=24):
            score += 3
    return score + math.log1p((item["views"] or 0) + 5 * (item["comments"] or 0))


def list_items(query: str, source: str = "all", sort: str = "time", limit: int = 100) -> dict:
    query = stock_code(query) or query.strip()
    pattern = f"%{query}%"
    clauses = "(stock_code LIKE ? OR query LIKE ? OR title LIKE ? OR clean_content LIKE ?)"
    args: list[Any] = [pattern] * 4
    if source != "all":
        sources = SOURCE_GROUPS.get(source, (source,))
        clauses += f" AND source IN ({','.join('?' for _ in sources)})"
        args.extend(sources)
    with closing(_db()) as conn:
        rows = conn.execute(f"""WITH titles AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY stock_code, title, substr(published_at, 1, 10), CASE WHEN published_at = '' THEN url END
                ORDER BY CASE body_kind WHEN 'body' THEN 3 WHEN 'summary' THEN 2 WHEN 'title' THEN 1 ELSE 0 END DESC, id
            ) AS title_rank FROM stock_intel WHERE {clauses}
        ), links AS (
            SELECT *, ROW_NUMBER() OVER (
                PARTITION BY CASE WHEN url NOT IN (?, ?, ?) THEN url END,
                             CASE WHEN url IN (?, ?, ?) THEN id END
                ORDER BY CASE body_kind WHEN 'body' THEN 3 WHEN 'summary' THEN 2 WHEN 'title' THEN 1 ELSE 0 END DESC,
                         published_at DESC, id DESC
            ) AS link_rank FROM titles WHERE title_rank = 1
        ) SELECT * FROM links WHERE link_rank = 1
            ORDER BY published_at DESC, fetched_at DESC, id DESC LIMIT ?""",
            (*args, *NON_ARTICLE_URLS, *NON_ARTICLE_URLS, -1 if sort == "hot" else limit)).fetchall()
    items = [{key: row[key] for key in row.keys() if key not in {"title_rank", "link_rank"}} for row in rows]
    for item in items:
        item["published_at"] = published_time(item["published_at"])
    if sort == "hot":
        now = datetime.now(CHINA_TIME)
        for item in items:
            item["score"] = _intel_score(item, query, now)
        items.sort(key=lambda item: item["score"], reverse=True)
        items = items[:limit]
    return {"total": len(items), "items": items}
