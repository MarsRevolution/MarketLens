"""Retrieve dated publisher articles for a separately labelled reconstruction study.

Today's page is not proof of the original historical version. Keep actual retrieval
time and exclude from strict point-in-time replay; opt in explicitly for sensitivity.
"""
from difflib import SequenceMatcher
import re
import time
from datetime import timedelta
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.providers import intel, market_bars
from . import history_store
from .align import timestamp


def article_url(url):
    u = urlsplit(url)
    if u.scheme not in ("http","https") or u.hostname not in (
        "finance.eastmoney.com", "bank.eastmoney.com", "insurance.eastmoney.com", "stock.eastmoney.com"):
        raise ValueError("Unsupported publisher URL")
    match = re.fullmatch(r"/a/(\d{8})\d+\.html", u.path)
    if not match:
        raise ValueError("Not a dated article URL")
    return match.group(1)


def parse_article(html, candidate, seen_at):
    from bs4 import BeautifulSoup
    page = BeautifulSoup(html, "html.parser")
    date_code = article_url(candidate["url"])
    def meta(*keys):
        for key in keys:
            tag = page.find("meta", attrs={"name":key}) or page.find("meta", attrs={"property":key})
            if tag and tag.get("content"):
                return tag["content"]
        return ""
    compact = lambda s: re.sub(r"\W", "", s).casefold()
    headings = [tag.get_text(" ", strip=True) for tag in page.select("h1, .newsTitle, .news-title, .article-title, #newsTitle, title")]
    headings.extend([meta("og:title"), meta("twitter:title"), meta("title")])
    headings = [re.sub(r"\s*[_|\-—]\s*东方财富网.*$", "", intel.clean_text(t)) for t in headings if t]
    score = lambda t: SequenceMatcher(None,compact(t),compact(candidate["title"])).ratio()
    title = max(headings, key=score, default="")
    if not title or score(title) < .72:
        raise ValueError(f"Publisher title mismatch; expected={candidate['title'][:55]!r}; page={headings[:3]!r}")
    raw_time = meta("article:published_time","pubdate","publishdate","publish_time","og:published_time")
    if not raw_time:
        nodes=page.select(".time, .time-source .time, .news-time, .pubtime, .time-source, .infos, .newsInfo, time")
        raw_time=next((n.get("datetime", "") or n.get_text(" ",strip=True) for n in nodes
                       if re.search(r"\d{4}[-年/]\d{1,2}[-月/]\d{1,2}",n.get("datetime", "") or n.get_text(" ",strip=True))),"")
    m=re.search(r"(\d{4})[-年/](\d{1,2})[-月/](\d{1,2})(?:日)?(?:[ T]+(\d{1,2}):(\d{2})(?::(\d{2}))?)?",raw_time)
    if not m:
        raise ValueError("No explicit publisher publication date")
    day=f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}"
    if day.replace("-","") != date_code:
        raise ValueError("Publication date does not match article URL")
    published=timestamp(day)
    candidates=timestamp(candidate["published_at"])
    if abs((published.date()-candidates.date()).days) > 1:
        raise ValueError("Search date and publisher date differ by more than one day")
    updated=meta("article:modified_time","og:updated_time","last-modified","lastModified")
    if updated:
        try:
            if timestamp(updated).date() > published.date():
                raise ValueError("Publisher explicitly marks later revision")
        except ValueError as exc:
            raise ValueError("Later or unparseable publisher revision") from exc
    content=page.select_one("#ContentBody, #artibody, #newsContent, .newsContent, .article-body, .article-content")
    if not content:
        raise ValueError("Publisher article body missing")
    for extra in content.select("script, style, iframe, .advert, .advertisement, .related, .recommend"):
        extra.decompose()
    paragraphs=[intel.clean_text(p.get_text(" ",strip=True)) for p in content.select("p")]
    body="\n".join(p for p in paragraphs if p)
    if len(body)<80:
        raise ValueError("Publisher body too short")
    seen=timestamp(seen_at)
    # Conservative next calendar day for both publisher and search date. Do not
    # imply the retrieved page is exactly the version available at that time.
    inferred=max(published,candidates.replace(hour=0,minute=0,second=0,microsecond=0))+timedelta(days=1)
    if inferred>seen:
        raise ValueError("Article availability is after retrieval")
    return {**candidate,"title":title,"clean_content":body,"body_kind":"body",
            "published_at":published.isoformat(),"time_precision":"date","seen_at":seen.isoformat(),
            "version_effective_at":seen.isoformat(),"verified_original":False,
            "reconstructed_available_at":inferred.isoformat(),
            "verification":"Publisher HTML body, article URL date and page publication date agree; historical revision not certified"}


def fetch(candidate):
    article_url(candidate["url"])
    url=candidate["url"].replace("http://","https://",1)
    headers={**intel.HEADERS,"Accept":"text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
             "Accept-Language":"zh-CN,zh;q=0.9","Accept-Encoding":"identity"}
    with urlopen(Request(url,headers=headers),timeout=15) as response:
        if article_url(response.geturl()) != article_url(url):
            raise ValueError("Redirect to different publication date")
        raw=response.read(4_000_000)
        charset=response.headers.get_content_charset()
    # Let the HTML parser inspect the original bytes/meta charset first; also
    # support sites with inaccurate HTTP charset labels.
    seen=market_bars.clock().isoformat()
    errors=[]
    for encoding in (None,charset,"utf-8","gb18030"):
        if encoding in [item[0] for item in errors]:
            continue
        try:
            return parse_article(raw if encoding is None else raw.decode(encoding,errors="strict"),candidate,seen)
        except (UnicodeError,ValueError,LookupError) as exc:
            errors.append((encoding,str(exc)))
    raise ValueError(f"Article parsing failed ({len(raw)} bytes); " + " | ".join(f"{enc}: {err}" for enc,err in errors)[:600])


def enrich(dataset_id, limit=None):
    data=history_store.read(dataset_id)
    if data is None:
        raise ValueError("Dataset not found")
    completed={(t["code"],t["url"]) for t in data["texts"] if t.get("reconstructed_available_at")}
    candidates=[t for t in data["texts"] if t["source"]=="eastmoney_news" and t["body_kind"]=="summary" and (t["code"],t["url"]) not in completed]
    if limit is not None:
        candidates=candidates[:limit]
    good=0
    last_saved_good=0
    for i,candidate in enumerate(candidates,1):
        try:
            data["texts"].append(fetch(candidate)); good+=1
        except Exception as exc:
            data["collection_errors"].append({"code":candidate["code"],"source":"news_body","url":candidate["url"],"error":str(exc)[:600]})
            if i<=5:
                print(f"{i}: {candidate['url']}: {exc}",flush=True)
        if i==5 and good==0:
            print("No successful articles in first five; stopping to diagnose rather than retrying all URLs.",flush=True)
            break
        if i%20==0 or i==len(candidates):
            if good>last_saved_good:
                result=history_store.save(data)
                last_saved_good=good
                print(f"{i}/{len(candidates)}; {good} publisher bodies; checkpoint {result['id']}",flush=True)
            else:
                print(f"{i}/{len(candidates)}; {good} publisher bodies",flush=True)
        time.sleep(.2)
    return history_store.save(data)
