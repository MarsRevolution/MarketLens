"""Free historical sources. Never replace good archive data with an empty response."""
from collections import Counter
from contextlib import closing
from datetime import timedelta
from functools import lru_cache
import re
import socket
from urllib.parse import urlsplit

from app.providers import intel, market_bars, bar_sources, live
from . import history_import as provider, history_store as hs, history_news, history_backfill
from .align import timestamp

ARCHIVE = "b9ff75002542be27e8b605f799f02a44"
BASE = "9ba46d4828cee3a9a036b86335c40423"
EXTRA = "300308"
ACTION_URL = "https://www.lixinger.com/equity/company/detail/sz/300308/300308/dividend-financing/dividend"
# Dated CNInfo notices: record day, ex/payment day, gross cash, reference adjustment.
NOTICES = [
    ("300308","2026-04-29","2026-04-30",1.,1.,"2026-04-22/1225145429"),
    ("300308","2026-10-09","2026-10-12",1.2,1.1939172,"2026-09-28/1225584867"),
    ("600519","2026-12-17","2026-12-18",25.6,25.6,"2026-12-12/1225720858"),
]


def previous_actions():
    # Gross per share. Dates and distributions checked against each stock's dividend table.
    entries={
        "000001":[("06-11","06-12",.362),("10-14","10-15",.236)],
        "300750":[("01-23","01-24",1.23),("04-21","04-22",4.553),("08-19","08-20",1.007)],
        "300308":[("06-18","06-19",.5),("10-10","10-13",.4)],
        "600036":[("07-10","07-11",2.)],
        "601318":[("06-27","06-30",1.62),("10-23","10-24",.95)],
        "600519":[("06-25","06-26",27.673),("12-18","12-19",23.957)],
    }
    # The reference price can use a different denominator from the cash payment.
    adjustments={
        ("300750","01-24"):(1.2255331,"https://disc.static.szse.cn/disc/disk03/finalpage/2025-01-17/9d039b93-fbaf-4777-b017-05a28821c285.PDF"),
        ("300750","04-22"):(4.5364651,"https://disc.static.szse.cn/disc/disk03/finalpage/2025-04-15/0ebbdb32-2ca1-4b6a-9f12-f66e6aebc873.PDF"),
        ("300750","08-20"):(1.0018242,"https://www1.hkexnews.hk/listedco/listconews/sehk/2025/0813/2025081301197_c.pdf"),
        ("600519","06-26"):(27.600,"https://www.moutaichina.com/mtgf/attachDir/2025/06/2025062718293551833.pdf"),
    }
    for code,items in entries.items():
        url=f"https://vip.stock.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus/stockid/{code}.phtml"
        for record,ex,cash in items:
            day="2025-"+ex
            reference,source=adjustments.get((code,ex),(cash,url))
            yield (code,day),dict(record="2025-"+record,ex=day,pay=day,listing=day,cash=cash,
                                  bonus=0,transfer=0,reference=reference,source=source)


def announcements():
    for code,record,day,cash,ref,path in NOTICES:
        url="https://static.cninfo.com.cn/finalpage/"+path+".PDF"
        yield code,dict(record=record,ex=day,pay=day,cash=cash,reference=ref,bonus=0,transfer=0,listing=day,source=url)


def official_facts():
    # Archived disclosure summaries. Use actual publication dates, never the press coverage dates.
    stamp=timestamp("2026-12-12").isoformat()
    title="海康威视终止分拆所属子公司杭州海康机器人股份有限公司至深圳证券交易所创业板上市"
    yield dict(code="002415",title=title,clean_content=title,source="cninfo_announcement",
               url="https://static.cninfo.com.cn/finalpage/2026-12-12/1225722929.PDF",
               time_precision="date",published_at=stamp,version_effective_at=stamp,
               seen_at=market_bars.clock().isoformat(),verified_original=True,body_kind="summary",
               verification="Dated CNInfo disclosure 2026-036, retrospective factual summary")

    # Numeric facts transcribed from the issuer tables, not original prose.
    entries = [
        (EXTRA,"2026-02-28/1224989057","2025年度业绩快报","归母净利润同比增长108.81%"),
        (EXTRA,"2026-04-17/1225111941","2026年第一季度报告","归母净利润同比增长262.28%"),
        (EXTRA,"2026-08-22/1225491753","2026年半年度报告","归母净利润同比增长241.70%"),
        (EXTRA,"2026-10-30/1225643953","2026年第三季度报告","前三季度归母净利润同比增长211.81%"),
    ]
    for code,_,_,cash,_,path in NOTICES:
        entries.append((code,path,"权益分派实施公告",f"每10股派发现金红利{cash*10:g}元"))
    for code,path,title,fact in entries:
        when=timestamp(path[:10]).isoformat()
        yield dict(code=code,source="cninfo_announcement",title=title,clean_content=fact,
                   url="https://static.cninfo.com.cn/finalpage/"+path+".PDF",body_kind="summary",
                   published_at=when,time_precision="date",seen_at=market_bars.clock().isoformat(),
                   version_effective_at=when,verified_original=True,
                   verification="Dated issuer PDF numeric summary; retrospective transcription, not verbatim")


def fetch_chain(log, key, sources, accept=lambda rows: bool(rows)):
    for name,fetch in sources:
        print(f"[{key}] {name} ...",flush=True)
        try:
            rows=list(fetch())
            if not accept(rows):
                raise ValueError("empty or incomplete")
        except Exception as exc:
            print(f"[{key}] {name} skipped ({type(exc).__name__})",flush=True)
            log.append(dict(task=key,source=name,status="failed",error=type(exc).__name__))
            continue
        log.append(dict(task=key,source=name,status="ok",rows=len(rows)))
        print(f"[{key}] {name} OK ({len(rows)})",flush=True)
        return rows
    return []


def canonical(url):
    u=urlsplit(url)
    return (u.hostname or "").lower().removeprefix("www.")+u.path.rstrip("/")+(("?"+u.query) if not u.path.strip("/") or u.path=="/7x24/" else "")


def unique_texts(texts):
    # Preserve distinct versions, collapse replicated announcements across portals.
    kept, notices = {},set()
    for x in sorted(texts,key=lambda x:(x["source"]!="cninfo_announcement",x["seen_at"])):
        if not x["url"].startswith(("http://","https://")) or not x["title"].strip():
            continue
        if x["source"].endswith("announcement"):
            title=re.sub(r"^.{2,12}[:：]","",x["title"])
            tag=(x["code"],x["published_at"][:10],re.sub(r"\s+","",title))
            if tag in notices and x["source"]!="cninfo_announcement":
                continue
            notices.add(tag)
        key=(x["code"],canonical(x["url"]),x["body_kind"],x["clean_content"])
        kept.setdefault(key,x)
    return list(kept.values())


def summary(text, code, seen):
    source=text["source"]
    pub,precision=intel._publication(text.get("publication_raw") or text.get("published_at"),source)
    if not pub or precision not in ("date","second","minute"):
        return None
    published=timestamp(pub)
    if published>timestamp(seen):
        return None
    title=intel.clean_text(text["title"])
    body=intel.clean_text(text.get("clean_content") or text.get("raw_content") or title)
    # Search snippets never masquerade as a frozen original or an article body.
    return dict(code=code,title=title,clean_content=body,body_kind="title" if body==title else "summary",
                source=source,url=text["url"],published_at=published.isoformat(),time_precision=precision,
                version_effective_at=timestamp(seen).isoformat(),seen_at=timestamp(seen).isoformat(),
                verified_original=False,verification="Archived search result; first observation only")


def local_texts(codes):
    with closing(intel._db()) as db:
        for row in db.execute("""SELECT * FROM stock_intel WHERE source IN
                   ('eastmoney_news','eastmoney_announcement','sina_news') ORDER BY id"""):
            if row["stock_code"] in codes:
                item=summary(dict(row),row["stock_code"],row["fetched_at"])
                if item:
                    yield item


@lru_cache(1)
def sina_feed():
    page=intel._get("https://zhibo.sina.com.cn/api/zhibo/feed",
                    dict(page=1,page_size=100,zhibo_id=152,tag_id=0,dire="f",dpc=1,pagesize=100,type=1))
    return page["result"]["data"]["feed"]["list"]


def sina_news(name):
    for article in sina_feed():
        body=intel.clean_text(article["rich_text"])
        if name in body and article.get("id"):
            yield dict(source="sina_news",title=body[:90],raw_content=body,
                       publication_raw=article["create_time"],
                       url="https://finance.sina.com.cn/7x24/?id="+str(article["id"]))


def cached(code, sessions):
    data=market_bars.read_cache(code+"-1d")
    if not data or data["code"]!=code or data["source"]!="sina":
        return []
    dates={a["ex"] for c,a in announcements() if c==code}
    out=[]
    for r in data["rows"]:
        day=r["trade_date"]
        if not r["is_closed"] or day not in sessions:
            continue
        b=dict(r,source=data["source"],adjustment="none",seen_at=r.get("observed_at") or data["fetched_at"])
        if code==EXTRA and "2026-01-05"<=day<="2026-12-18":
            b.update(corporate_action="yes" if day in dates else "no",corporate_action_source=ACTION_URL)
        out.append(b)
    return out


def extend_prices(d, end, log):
    now=market_bars.clock()
    def series(code, old, required):
        symbol="sh000300" if code=="benchmark" else live._exchange(code).lower()+code
        def parse(fn,source):
            rows,_=bar_sources.normalize(fn(),"1d",now)
            return [dict(r,source=source,adjustment="none",seen_at=now.isoformat())
                    for r in rows if r["is_closed"] and r["trade_date"]<=end]
        prior={r["trade_date"]:r for r in old}
        def valid(rows):
            new={r["trade_date"]:r for r in rows}
            if not new or max(new)<=max(prior,default="") or not required.issubset(new.keys()|prior.keys()):
                return False
            overlap=sorted(prior.keys() & new.keys())[-5:]
            if code=="benchmark" and not set(t for t in d["sessions"] if d["start"]<=t<=max(new)).issubset(prior.keys()|new.keys()):
                return False
            return (not prior or bool(overlap)) and all(
                abs(prior[t]["close"]-new[t]["close"])<.005 for t in overlap)
        sources=[("sina",lambda:parse(lambda:bar_sources.sina(symbol,"1d"),"sina")),
                 ("tencent",lambda:parse(lambda:bar_sources.tencent_daily(symbol,d["start"],end),"tencent"))]
        if code!="benchmark":
            sources.append(("eastmoney",lambda:parse(lambda:bar_sources.eastmoney(code,"1d"),"eastmoney")))
        if code=="benchmark":
            # A lagging index would otherwise truncate all symbols, even if the
            # second provider already has today's close. Keep the best valid tail.
            rows=[]
            for candidate in sources:
                attempt=fetch_chain(log,"quotes/"+code,[candidate],valid)
                if attempt and (not rows or attempt[-1]["trade_date"]>rows[-1]["trade_date"]):
                    rows=attempt
                if rows and rows[-1]["trade_date"]==end:
                    break
        else:
            rows=fetch_chain(log,"quotes/"+code,sources,valid)
        if not rows:
            log.append(dict(task="quotes/"+code,source="archive",status="retained",rows=len(old)))
        fresh=[r for r in rows if r["trade_date"] not in prior and r["trade_date"]>=d["start"]]
        merged=sorted(old+fresh,key=lambda r:r["trade_date"])
        unknown=[r for r in merged if r["trade_date"]>=d["start"] and r.get("corporate_action","unknown")=="unknown"]
        if code!="benchmark" and unknown:
            action=fetch_chain(log,"actions/"+code,[("sina",lambda:[provider.corporate_actions(code)])])
            if action:
                days,url=action[0]
                for r in unknown:
                    r.update(corporate_action="yes" if r["trade_date"] in days else "no",corporate_action_source=url)
        return merged
    bars=d["bars"]
    bars["benchmark"]=series("benchmark",bars["benchmark"],set())
    sessions={r["trade_date"] for r in bars["benchmark"]}
    d["sessions"]=sorted(set(d["sessions"])|sessions)
    for code in d["codes"]:
        bars[code]=[x for x in series(code,bars[code],{t for t in sessions if d["start"]<=t<=end})
                    if x["trade_date"] in d["sessions"]]


def body_queue(items,failed,limit):
    # Newest first within each priority. Repeated failures cannot starve older originals.
    unique={canonical(x["url"]):x for x in items}
    ordered=sorted(unique.values(),key=lambda x:x["published_at"],reverse=True)
    ordered.sort(key=lambda x:failed.get((x["code"],canonical(x["url"])),0))
    return ordered[:limit]


def extend_texts(d,end,log,limit=6,failed=None):
    sina_feed.cache_clear()
    now=market_bars.clock().isoformat()
    for code in d["codes"]:
        name=d["names"][code]
        def convert(items):
            for x in items:
                item=summary(x,code,now)
                if item and d["start"]<=item["published_at"][:10]<=end:
                    yield item
        # A manually transcribed fact must never skip earlier pages of original metadata.
        metadata=[x["published_at"][:10] for x in d["texts"] if x["code"]==code
                  and x["source"]=="cninfo_announcement" and x["body_kind"]=="title"]
        since=max(metadata,default=d["start"])
        existing={canonical(x["url"]) for x in d["texts"] if x["code"]==code}
        def updates(rows):
            return any(canonical(x["url"]) not in existing and x["title"].strip() for x in rows)

        d["texts"]+=fetch_chain(log,"notices/"+code,[
            ("cninfo",lambda:provider.announcements(code,since,end)),
            ("eastmoney",lambda:convert(intel._eastmoney_announcements(name,code,100))),
            ("cninfo_recent",lambda:convert(x for x in intel._cninfo_announcements(name,code,30)
                 if x.get("url","").startswith("https://static.cninfo.com.cn/finalpage/")))],updates)
        d["texts"]+=fetch_chain(log,"news/"+code,[
            ("eastmoney",lambda:convert(intel._eastmoney_news(name,100))),
            ("sina",lambda:convert(sina_news(name)))],updates)
        done={canonical(x["url"]) for x in d["texts"] if x["code"]==code and x.get("reconstructed_available_at")}
        for source,fn in (("cninfo_announcement",lambda x:history_backfill.announcement_body(x,name)),
                          ("eastmoney_news",history_news.fetch)):
            pending=[x for x in d["texts"] if x["source"]==source and x["code"]==code and canonical(x["url"]) not in done]
            queue=body_queue(pending,failed or {},limit)
            for n,item in enumerate(queue,1):
                print(f"[body/{code}] {source} {n}/{len(queue)} {item['published_at'][:10]}",flush=True)
                try:
                    d["texts"].append(fn(item))
                    log.append(dict(task="body/"+code,source=source,status="ok",rows=1))
                except Exception as exc:
                    reason=str(exc).split(";")[0][:120] if isinstance(exc,ValueError) else type(exc).__name__
                    print(f"[body/{code}] skipped: {reason}",flush=True)
                    log.append(dict(task="body/"+code,source=source,status="failed",error=type(exc).__name__,
                                    article=canonical(item["url"]),reason=reason))
                    if isinstance(exc,OSError):
                        break


def network_ready(log):
    online=True
    # Avoid repeating long connection timeouts across every ticker during outages.
    from urllib.request import getproxies
    proxy = getproxies().get("https")
    if proxy:
        address=urlsplit(proxy)
        try:
            with socket.create_connection((address.hostname,address.port or 80),timeout=2):
                pass
        except OSError:
            online=False
            log.extend([dict(task="proxy",source="https",status="failed",error="unreachable"),
                        dict(task="all",source="archive",status="retained")])
    else:
        for host in ("quotes.sina.cn","web.ifzq.gtimg.cn","push2his.eastmoney.com",
                     "search-api-web.eastmoney.com","www.cninfo.com.cn","zhibo.sina.com.cn","np-anotice-stock.eastmoney.com"):
            try:
                socket.getaddrinfo(host,443)
                break
            except socket.gaierror:
                log.append(dict(task="dns",source=host,status="failed",error="DNS"))
        else:
            online=False
            log.append(dict(task="all",source="archive",status="retained"))
    return online


def build(start_from=None,online=True,body_limit=6,failed=None):
    log=[]
    d=hs.read(start_from or ARCHIVE) or hs.read(ARCHIVE) or hs.read(BASE)
    if not d and online:
        from app.strategy.market_data import POOL
        # A fresh installation can acquire a seed without a private database.
        seed=provider.collect([*POOL,EXTRA],"2026-01-05","2026-01-05")
        d=hs.read(seed["id"])
        if not all(d["bars"].get(code) for code in [*d["codes"],"benchmark"]):
            raise ValueError("免费历史行情初始化不完整，保留原有批次")

    if not d:
        raise ValueError("V4 归档缺失，请先导入日线和交易日历")
    if EXTRA not in d["codes"]:
        rows=cached(EXTRA,set(d["sessions"]))
        if rows:
            d["bars"][EXTRA]=rows
            d["names"][EXTRA]="中际旭创"
            d["codes"].append(EXTRA)
    if EXTRA in d["codes"]:
        dates={day for (code,day),_ in previous_actions() if code==EXTRA}|{"2024-06-06","2023-06-06"}
        for b in d["bars"][EXTRA]:
            if "2023-01-01"<=b["trade_date"]<"2026-01-01":
                b.update(corporate_action="yes" if b["trade_date"] in dates else "no",
                         corporate_action_source=ACTION_URL)
    d["texts"].extend(t for t in official_facts() if t["code"] in d["codes"])
    d["texts"].extend(local_texts(d["codes"]))
    today=market_bars.clock().date().isoformat()
    online=online and network_ready(log)
    if online:
        extend_prices(d,today,log)
        extend_texts(d,today,log,body_limit,failed)
    d["texts"]=unique_texts(d["texts"])
    calendar=[x for x in d["sessions"] if d["start"]<=x<=today]
    common=set.intersection(*({r["trade_date"] for r in d["bars"][k]} for k in [*d["codes"],"benchmark"]))
    eligible=[]
    for day in calendar:
        if day not in common:
            break
        eligible.append(day)
    if not eligible or eligible[-1]<d["end"]:
        raise ValueError("新增股票历史不完整，保留上一版本")
    d["end"]=eligible[-1]
    key=hs.save(d)["id"]
    counts=Counter("公告" if x["source"].endswith("announcement") else "新闻" for x in
                   {(x["code"],canonical(x["url"])):x for x in d["texts"] if x["published_at"][:10]<=d["end"]}.values())
    return dict(dataset=key,codes=sorted(d["codes"]),start=d["start"],end=d["end"],days=len(eligible),
                documents=dict(counts),versions=len(d["texts"]),bodies=sum(x["body_kind"]=="body" for x in d["texts"]),
                sources=log,requested_end=today)
