"""Collect genuine unadjusted bars and original announcement metadata. No synthetic fill."""
import time
from datetime import timedelta
from contextlib import closing
import json
from functools import lru_cache
from . import store
from app.providers import live
from urllib.parse import urlencode

from app.providers import intel, market_bars, bar_sources
from . import history_store
from .market import security_name
from .align import timestamp


def retry(fn):
    for attempt in range(3):
        try:
            return fn()
        except (OSError, ValueError, TypeError, KeyError):
            if attempt == 2:
                raise
            time.sleep(1 + attempt)


@lru_cache(maxsize=1)
def cninfo_stock_ids():
    data = retry(lambda: intel._request("https://www.cninfo.com.cn/new/data/szse_stock.json", intel.HEADERS))
    return {str(row["code"]): str(row["orgId"]) for row in data["stockList"] if row.get("orgId")}


def announcements(code, start, end):
    # CNInfo historical query supports explicit date range and page number.
    stock = f"{code},{cninfo_stock_ids()[code]}"
    found = 0
    for page in range(1, 101):
        params = {"pageNum": page, "pageSize": 30, "column": "szse",
                  "tabName": "fulltext", "plate": "", "stock": stock, "searchkey": "",
                  "secid": "", "category": "", "trade": "", "seDate": start + "~" + end,
                  "sortName": "", "sortType": "", "isHLtitle": "true"}
        data = retry(lambda: intel._request("https://www.cninfo.com.cn/new/hisAnnouncement/query",
                     {**intel.HEADERS, "Referer": "https://www.cninfo.com.cn/",
                      "Content-Type": "application/x-www-form-urlencoded"}, urlencode(params).encode()))
        rows = data.get("announcements") or []
        for item in rows:
            if str(item.get("secCode")) != code or not item.get("adjunctUrl") or not item.get("announcementTime"):
                continue
            published, precision = intel._publication(item["announcementTime"], "cninfo_announcement")
            if precision == "second" and timestamp(published).time().isoformat() == "00:00:00":
                precision = "date"
            title = intel.clean_text(item.get("announcementTitle", ""))
            if not title or not start <= published[:10] <= end:
                continue
            found += 1
            # The date-stamped PDF link and original exchange announcement title are
            # evidence of the published metadata, not proof of today's PDF body.
            yield {"code": code, "title": title, "clean_content": title, "body_kind": "title",
                   "source": "cninfo_announcement", "url": "https://static.cninfo.com.cn/" + item["adjunctUrl"],
                   "published_at": published, "version_effective_at": published, "seen_at": market_bars.clock().isoformat(),
                   "time_precision": precision, "verified_original": precision not in ("unknown", "legacy", "estimated"),
                   "verification": "CNInfo original announcement metadata; title only"}
        if not rows or not data.get("hasMore", len(rows) == 30):
            if found == 0:
                raise ValueError("CNInfo returned no matching dated announcements")
            return
    raise ValueError("CNInfo page limit reached; coverage incomplete")


def enrich_announcements(dataset_id):
    """Supplement the immutable dataset without fetching the bars again."""
    data = history_store.read(dataset_id)
    if data is None:
        raise ValueError("Dataset not found")
    data["collection_errors"] = [e for e in data["collection_errors"] if e.get("source") != "cninfo"]
    start = (timestamp(data["start"]).date() - timedelta(days=14)).isoformat()
    for code in data["codes"]:
        try:
            rows = list(announcements(code, start, data["end"]))
            data["texts"].extend(rows)
            print(f"{code}: {len(rows)} CNInfo announcements", flush=True)
        except Exception as exc:
            data["collection_errors"].append({"code":code, "source":"cninfo", "error":str(exc)[:200]})
            print(f"{code}: CNInfo error: {exc}", flush=True)
    return history_store.save(data)


def corporate_actions(code, cash_actions=None):
    """Read both dividend and rights-issue ex-date tables; fail closed on schema errors."""
    import pandas as pd
    from io import StringIO
    from urllib.request import Request, urlopen
    url = f"https://vip.stock.finance.sina.com.cn/corp/go.php/vISSUE_ShareBonus/stockid/{code}.phtml"
    with urlopen(Request(url, headers=intel.HEADERS), timeout=15) as response:
        tables = pd.read_html(StringIO(response.read().decode("gb18030", errors="replace")))
    dates = set()
    for index, label in ((12, "除权除息日"), (13, "除权日")):
        table = tables[index]
        if "暂时没有数据" in str(table.iloc[0,0]):
            continue
        column = next((c for c in table.columns if label in (c if isinstance(c,tuple) else (c,))), None)
        if column is None:
            raise ValueError("Unrecognized action calendar")
        if index==12 and cash_actions is not None:
            extract_cash_actions(table,column,url,code,cash_actions)
        for value in pd.to_datetime(table[column], errors="coerce").dropna():
            dates.add(value.date().isoformat())
    return dates, url


def extract_cash_actions(table, column, url, code, result):
    # Only pure cash distributions. Unknown issue/listing terms must stop replay.
    import math
    def find(label):
        return next((c for c in table.columns if label in str(c)),None)
    cols=[find(s) for s in ("股权登记日","送股","转增","派息","进度")]
    if None in cols:
        return
    for _,row in table.iterrows():
        try:
            record,bonus,transfer,cash,status=[row[k] for k in cols]
            day=str(row[column])[:10]
            record=str(record)[:10]
            amount=float(cash)/10
            if (str(status).strip()!="实施" or float(bonus) or float(transfer)
                    or not math.isfinite(amount) or amount<=0 or timestamp(record)>=timestamp(day)):
                continue
            result[code,day]=dict(record=record,ex=day,pay=day,cash=amount,bonus=0,
                                  transfer=0,listing=day,source=url,estimated_payment=True)
        except (ValueError,TypeError,OverflowError):
            continue


def collect(codes, start, end):
    # Bounded history plus enough sessions before/after the anchor dates.
    warm_start = (timestamp(start).date() - timedelta(days=550)).isoformat()
    warm_end = min(market_bars.clock().date(), timestamp(end).date() + timedelta(days=45)).isoformat()
    now = market_bars.clock()
    sessions = market_bars.trading_dates()
    calendar_source = "observed Shanghai index sessions"
    if not sessions or sessions[0] > warm_start or sessions[-1] < start:
        try:
            rows, _ = bar_sources.normalize(bar_sources.tencent_daily("sh000001", warm_start, warm_end), "1d", now)
            sessions = sorted(set(sessions) | {r["trade_date"] for r in rows if r["is_closed"]})
            calendar_source += "; Tencent unadjusted index observations"
        except (OSError, ValueError, KeyError, TypeError):
            pass
    if not sessions:
        with closing(store.db()) as conn:
            snapshots = [json.loads(r[0]) for r in conn.execute("SELECT payload FROM market_snapshots")]
        sessions = sorted({d for snapshot in snapshots for d in snapshot.get("sessions",[])})
        calendar_source = "archived observed Shanghai index sessions; not live refreshed"
    if not sessions:
        raise ValueError("Trading calendar unavailable (Sina/Tencent/archived snapshot); import verified sessions")
    data = {"codes": codes, "start": start, "end": end, "sessions": sessions,
            "calendar_source": calendar_source, "bars": {}, "texts": [],
            "names": {}, "collection_errors": []}
    for code in codes:
        try:
            data["names"][code] = security_name(code) or code
            value, stale = retry(lambda: market_bars.load(code, "1d"))
            first = min((r["trade_date"] for r in value["rows"]),default="9999")
            last = max((r["trade_date"] for r in value["rows"]),default="")
            if stale or first > warm_start or last < end:
                try:
                    symbol = live._exchange(code).lower()+code
                    rows,_ = bar_sources.normalize(bar_sources.tencent_daily(symbol,warm_start,warm_end),"1d",now)
                    if not rows:
                        raise ValueError("Empty Tencent source")
                    value={"source":"tencent","rows":rows,"fetched_at":market_bars.clock().isoformat()}
                except (OSError,ValueError,KeyError,TypeError):
                    data["collection_errors"].append({"code":code,"source":"bars","error":"live history incomplete; archived rows retained","fetched_at":value["fetched_at"]})
            data["bars"][code] = [{**r, "source": value["source"], "adjustment": "none",
                                    "seen_at": r.get("observed_at", value["fetched_at"])}
                                   for r in value["rows"] if r["is_closed"]]
        except Exception as exc:
            try:
                rows, _ = bar_sources.normalize(bar_sources.tencent_daily(live._exchange(code).lower()+code,warm_start,warm_end),"1d",now)
                data["bars"][code]=[{**r,"source":"tencent","adjustment":"none","seen_at":market_bars.clock().isoformat()} for r in rows if r["is_closed"]]
            except Exception as fallback:
                data["collection_errors"].append({"code": code, "source": "bars", "error": str(exc)[:160], "fallback":str(fallback)[:160]})
        try:
            action_days, action_source = retry(lambda: corporate_actions(code))
            for row in data["bars"].get(code, []):
                row["corporate_action"] = "yes" if row["trade_date"] in action_days else "no"
                row["corporate_action_source"] = action_source
        except Exception as exc:
            data["collection_errors"].append({"code": code, "source": "corporate_actions", "error": type(exc).__name__})
        try:
            for row in announcements(code, (timestamp(start).date() - timedelta(days=14)).isoformat(), end):
                data["texts"].append(row)
        except Exception as exc:
            data["collection_errors"].append({"code": code, "source": "cninfo", "error": type(exc).__name__})
        try:
            for item in intel._eastmoney_news(data["names"].get(code, code), 100):
                published, precision = intel._publication(item.get("publication_raw"), "eastmoney_news")
                if start <= published[:10] <= end:
                    data["texts"].append({"code": code, "title": intel.clean_text(item["title"]),
                        "clean_content": intel.clean_text(item["raw_content"]), "body_kind": item["body_kind"],
                        "source": item["source"], "url": item["url"], "published_at": published,
                        "version_effective_at": now.isoformat(), "seen_at": now.isoformat(), "time_precision": precision,
                        "verified_original": False, "verification": "Search snippet; original version not verified"})
        except Exception as exc:
            data["collection_errors"].append({"code": code, "source": "eastmoney_news", "error": type(exc).__name__})
    try:
        rows, _ = bar_sources.normalize(retry(lambda: bar_sources.sina("sh000300", "1d")), "1d", now)
        data["bars"]["benchmark"] = [{**r, "source": "sina", "adjustment": "none", "seen_at": now.isoformat()}
                                     for r in rows if r["is_closed"]]
    except Exception as exc:
        data["collection_errors"].append({"source": "benchmark", "error": type(exc).__name__})
    # Keep only calendar sessions already observed. Missing source dates remain visible.
    for code, rows in data["bars"].items():
        outside = [r["trade_date"] for r in rows if r["trade_date"] not in sessions]
        if outside:
            data["collection_errors"].append({"code":code,"source":"calendar","error":"outside_calendar_coverage","dates":outside})
        data["bars"][code] = [r for r in rows if r["trade_date"] in sessions]
    return history_store.save(data)
