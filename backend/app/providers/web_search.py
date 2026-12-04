"""Collect publicly indexed finance stories and community posts via Tavily."""
import json
import re
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen


DISCUSSION_DOMAINS = ("xueqiu.com", "tgb.cn", "taoguba.com.cn")


def _source_url(value: str, discussion: bool) -> tuple[str, str]:
    try:
        url = urlsplit(value.strip())
        host = url.hostname or ""
        if url.scheme not in ("https", "http") or not host or url.username or url.password:
            return "", ""
    except ValueError:
        return "", ""
    domain = host.removeprefix("www.")
    if domain == "xueqiu.com" and re.fullmatch(r"/\d+/\d+(?:/\d+)?/?", url.path):
        source = "xueqiu_discussion"
    elif domain in ("tgb.cn", "taoguba.com.cn") and re.fullmatch(r"/(?:a/[A-Za-z0-9]+|Article/\d+(?:/\d+)?)/?", url.path):
        source = "taoguba_discussion"
    elif discussion or any(domain == d or domain.endswith("." + d) for d in DISCUSSION_DOMAINS):
        return "", ""
    else:
        return "tavily_news", urlunsplit(url._replace(fragment=""))
    return source, urlunsplit(("https", "www.xueqiu.com" if source == "xueqiu_discussion" else domain, url.path.rstrip("/"), "", ""))


def search(api_key: str, stock: str, *, discussion: bool = False) -> list[dict]:
    payload = {
        "query": f"{stock} 投资者讨论" if discussion else f"{stock} 最新研报 催化",
        "topic": "general" if discussion else "news",
        "time_range": "month" if discussion else "week",
        "search_depth": "basic",
        "max_results": 8,
        "include_published_date": True,
        "filter_by_published_date": not discussion,
    }
    payload["include_domains" if discussion else "exclude_domains"] = list(DISCUSSION_DOMAINS)
    request = Request("https://api.tavily.com/search", data=json.dumps(payload).encode("utf-8"),
                      headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"})
    with urlopen(request, timeout=12) as response:
        results = json.load(response)["results"]
    items = []
    for result in results:
        source, url = _source_url(result.get("url") or "", discussion)
        title = (result.get("title") or "").strip()
        snippet = (result.get("content") or "").strip()
        if source and title and snippet:
            published = result.get("published_date") or ""
            if published:
                try:
                    published = parsedate_to_datetime(published).isoformat()
                except ValueError:
                    pass
            items.append({"source": source, "url": url, "title": title, "raw_content": snippet,
                          "published_at": published, "body_kind": "summary"})
    return items
