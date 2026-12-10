"""Eastmoney-backed live A-share quotes and K-lines."""
from __future__ import annotations

import json
import math
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.providers import intel

BASE = "https://push2.eastmoney.com/api/qt"
HISTORY = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131 Safari/537.36", "Referer": "https://quote.eastmoney.com/"}
SINA_MARKET = "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/Market_Center."
SINA_HEADERS = {**HEADERS, "Referer": "https://finance.sina.com.cn/"}
TENCENT_KLINE = "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/fqkline/get"
_cache: dict[str, tuple[float, object]] = {}
_overview_cache: dict[str, tuple[float, dict]] = {}
_index_cache: dict[int, tuple[float, list[dict]]] = {}
_index_refreshing: set[int] = set()
_index_lock = threading.Lock()
_quotes_refreshing = False
_quotes_lock = threading.Lock()
_market_snapshot: dict = {"rows": [], "expected": None, "complete": False}
_market_refresh_after = 0.0
_market_refreshing = False
UT = "fa5fd1943c7b386f172d6893dbfba10b"


def _json(url: str, params: dict) -> dict:
    request = Request(url + "?" + urlencode(params), headers=HEADERS)
    with urlopen(request, timeout=6) as response:
        return json.loads(response.read().decode("utf-8"))


def _cached(key: str, ttl: int, make):
    now = time.time()
    if key in _cache and _cache[key][0] > now:
        return _cache[key][1]
    value = make()
    _cache[key] = (now + ttl, value)
    return value


def _exchange(code: str) -> str:
    if code.startswith(("920", "4", "8")):
        return "BJ"
    if code.startswith(("600", "601", "603", "605", "688", "689")):
        return "SH"
    if code.startswith(("000", "001", "002", "003", "30")):
        return "SZ"
    return ""


def _sina_market_page(page: int, sort: str = "symbol") -> list[dict]:
    params = {"page": page, "num": 100, "sort": sort, "asc": int(sort == "symbol"), "node": "hs_a"}
    request = Request(SINA_MARKET + "getHQNodeData?" + urlencode(params), headers=SINA_HEADERS)
    with urlopen(request, timeout=15) as response:
        rows = json.load(response)
    if not isinstance(rows, list):
        raise ValueError("Unexpected Sina market list")
    results = []
    as_of = datetime.now().astimezone().isoformat()
    for row in rows:
        code = row["code"]
        exchange = _exchange(code).lower()
        if not exchange or row.get("symbol") != exchange + code:
            continue
        numeric = {field: float(row.get(field) or 0) for field in (
            "trade", "changepercent", "pricechange", "volume", "amount", "high", "low",
            "settlement", "turnoverratio", "per", "open", "mktcap", "nmc",
        )}
        previous, high, low = (numeric[field] for field in ("settlement", "high", "low"))
        results.append({
            "f12": code, "f14": row["name"], "f2": numeric["trade"] or None,
            "f3": numeric["changepercent"], "f4": numeric["pricechange"],
            "f5": numeric["volume"] / 100, "f6": numeric["amount"],
            "f7": (high - low) / previous * 100 if previous else None,
            "f8": numeric["turnoverratio"], "f9": numeric["per"],
            "f17": numeric["open"], "f15": high, "f16": low, "f18": previous,
            "f20": numeric["mktcap"] * 10000, "f21": numeric["nmc"] * 10000,
            "_source": "sina", "_as_of": as_of,
        })
    return results


def _refresh_market_snapshot() -> None:
    global _market_snapshot, _market_refresh_after, _market_refreshing
    try:
        expected = None
        try:
            request = Request(SINA_MARKET + "getHQNodeStockCount?node=hs_a", headers=SINA_HEADERS)
            with urlopen(request, timeout=15) as response:
                count = int(json.load(response))
            if 0 < count <= 12000:
                expected = count
        except (OSError, ValueError, TypeError):
            pass
        rows: dict[str, dict] = {}
        def fetch_page(page: int) -> list[dict]:
            try:
                return _sina_market_page(page)
            except (OSError, ValueError, TypeError, KeyError):
                return []

        with ThreadPoolExecutor(max_workers=4) as pool:
            page_count = math.ceil(expected / 100) if expected else 4
            for index, page in enumerate(pool.map(fetch_page, range(1, page_count + 1)), start=1):
                rows.update((row["f12"], row) for row in page)
                if (index == 1 or index % 10 == 0) and len(rows) > len(_market_snapshot["rows"]):
                    _market_snapshot = {"rows": list(rows.values()), "expected": expected, "complete": False}
                    _overview_cache.clear()
        complete = len(rows) == expected
        if rows and (complete or len(rows) >= len(_market_snapshot["rows"])):
            _market_snapshot = {"rows": list(rows.values()), "expected": expected, "complete": complete}
            _overview_cache.clear()
    except (OSError, ValueError, TypeError, KeyError):
        pass
    finally:
        with _quotes_lock:
            _market_refresh_after = time.monotonic() + 300
            _market_refreshing = False


def _ensure_market_snapshot() -> None:
    global _market_refreshing
    with _quotes_lock:
        if not _market_refreshing and time.monotonic() >= _market_refresh_after:
            _market_refreshing = True
            threading.Thread(target=_refresh_market_snapshot, name="market-universe-refresh", daemon=True).start()


def _all_quotes() -> list[dict]:
    def load():
        params = {"pn": 1, "pz": 100, "po": 1, "np": 1,
            "fltt": 2, "invt": 2, "fid": "f6", "fs": "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048",
            "fields": "f2,f3,f4,f5,f6,f7,f8,f9,f10,f12,f14,f15,f16,f17,f18,f20,f21,f23,f24,f25,f100"}
        try:
            data = _json(f"{BASE}/clist/get", params).get("data", {})
            return data.get("diff", []) or []
        except (OSError, ValueError, TypeError, AttributeError):
            return _sina_market_page(1, sort="amount")
    return _cached("quotes", 20, load)


def _number(row: dict, field: str, default=None):
    value = row.get(field)
    return default if value is None or value == "-" else value


def _row(row: dict) -> dict:
    code = str(row.get("f12", ""))
    exchange = _exchange(code)
    price = _number(row, "f2", 0) or 0
    change = _number(row, "f3", 0) or 0
    volume = (_number(row, "f5", 0) or 0) * 100
    amount = _number(row, "f6", 0) or 0
    industry = row.get("f100") or "其他"
    return {"code": code, "name": row.get("f14", code), "exchange": exchange, "industry": industry,
        "price": price, "change_percent": change, "change": _number(row, "f4", 0) or 0,
        "volume": volume, "estimated_turnover": amount, "amplitude_percent": _number(row, "f7"),
        "relative_volume": _number(row, "f10"), "pe_ttm": _number(row, "f9"),
        "market_cap": _number(row, "f20"), "float_market_cap": _number(row, "f21"),
        "open": _number(row, "f17"), "high": _number(row, "f15"), "low": _number(row, "f16"),
        "previous_close": _number(row, "f18"), "currency": "CNY", "source": row.get("_source", "eastmoney"),
        "is_mock": False, "as_of": row.get("_as_of") or datetime.now().astimezone().isoformat()}


def _find(code: str) -> dict | None:
    exchange = _exchange(code)
    if not exchange:
        return None
    found = next((row for row in _cache.get("quotes", (0, []))[1] if row.get("f12") == code), None)
    if found: return found
    catalog_row = next((row for row in _market_snapshot["rows"] if row["f12"] == code), None)
    symbol = exchange.lower() + code
    try:
        request = Request("https://hq.sinajs.cn/list=" + symbol, headers=SINA_HEADERS)
        with urlopen(request, timeout=8) as response:
            raw = response.read().decode("gb18030", "replace")
    except OSError:
        raw = ""
    values = raw.partition('="')[2].partition('"')[0].split(",")
    if len(values) < 32 or not values[3] or float(values[3]) <= 0:
        if exchange == "BJ":
            try:
                result = _json(TENCENT_KLINE, {"param": f"{symbol},day,,,1,"})
                ticks = result["data"][symbol]["qt"][symbol]
                price, previous, open_, high, low = (float(ticks[i]) for i in (3, 4, 5, 33, 34))
                return {"f12": code, "f14": ticks[1], "f2": price, "f3": float(ticks[32]),
                        "f4": price - previous, "f5": float(ticks[6]), "f6": float(ticks[37]) * 10000,
                        "f7": (high - low) / previous * 100 if previous else None,
                        "f17": open_, "f15": high, "f16": low, "f18": previous, "_source": "tencent"}
            except (OSError, ValueError, KeyError, IndexError, TypeError):
                pass
        if catalog_row is None:
            fields = {"f43": "f2", "f44": "f15", "f45": "f16", "f46": "f17",
                      "f47": "f5", "f48": "f6", "f57": "f12", "f58": "f14",
                      "f60": "f18", "f116": "f20", "f117": "f21", "f169": "f4", "f170": "f3"}
            market = 1 if exchange == "SH" else 0
            try:
                result = _json(f"{BASE}/stock/get", {
                    "secid": f"{market}.{code}", "fltt": 2, "fields": ",".join(fields),
                }).get("data")
                if result and result.get("f57") == code:
                    return {field: result.get(source) for source, field in fields.items()}
            except (OSError, ValueError, TypeError):
                pass
        return catalog_row
    price, prev = float(values[3]), float(values[2])
    return {"f12": code, "f14": values[0], "f2": price, "f3": (price / prev - 1) * 100 if prev else 0,
        "f4": price - prev, "f5": float(values[8]) / 100, "f6": float(values[9]), "f7": (float(values[4])-float(values[5]))/prev*100 if prev else 0,
        "f17": float(values[1]), "f15": float(values[4]), "f16": float(values[5]), "f18": prev,
        "_source": "sina", "f100": "A股", "f20": None, "f9": None, "f10": None}


def search(query: str, limit: int) -> list[dict]:
    needle = query.strip().casefold()
    qualified = re.fullmatch(r"(?:(sh|sz|bj)(\d{6})|(\d{6})\.(sh|sz|bj))", needle)
    if qualified:
        prefix, prefixed_code, suffixed_code, suffix = qualified.groups()
        needle = prefixed_code or suffixed_code
        if _exchange(needle).lower() != (prefix or suffix):
            return []
    if re.fullmatch(r"\d{6}", needle) and not _exchange(needle):
        return []
    _ensure_market_snapshot()
    catalog = _market_snapshot["rows"]
    active = _cache.get("quotes", (0, []))[1]
    rows = [row for row in {row["f12"]: row for row in [*catalog, *active]}.values()
            if needle in row["f12"] or needle in str(row.get("f14", "")).casefold()]
    if re.fullmatch(r"\d{6}", needle) and not rows:
        found = _find(needle)
        if found:
            rows = [found]
    if not rows:
        try:
            url = "https://suggest3.sinajs.cn/suggest/?" + urlencode({"type": "11", "key": needle})
            request = Request(url, headers=SINA_HEADERS)
            with urlopen(request, timeout=12) as response: payload = response.read().decode("gb18030", "replace")
            value = payload.partition('="')[2].partition('"')[0]
            for suggestion in value.split(";"):
                cells = suggestion.split(",")
                if len(cells) < 5 or cells[1] != "11" or not re.fullmatch(r"\d{6}", cells[2]):
                    continue
                code = cells[2]
                if _exchange(code) and cells[3].casefold() == _exchange(code).lower() + code:
                    rows.append({"f12": code, "f14": cells[4]})
        except (OSError, ValueError):
            pass
    rows = list({row["f12"]: row for row in rows if _exchange(row["f12"])}.values())
    if re.fullmatch(r"\d{6}", needle):
        rows = [row for row in rows if row["f12"] == needle]
    rows.sort(key=lambda row: row["f12"])
    return [{"code": row["f12"], "name": row.get("f14", row["f12"]),
        "exchange": _exchange(row["f12"]),
        "industry": row.get("f100") or "A股"} for row in rows[:limit]]


def _bars(code: str, period: str = "1d", count: int = 260) -> list[dict]:
    symbol = _exchange(code).lower() + code
    scale = 240 if period == "1d" else 5
    params = urlencode({"symbol": symbol, "scale": scale, "ma": "no", "datalen": count})
    method = "CN_MarketData.getKLineData?"
    providers = ["https://quotes.sina.cn/cn/api/json_v2.php/", "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/"]
    if symbol.startswith("bj"):
        providers.reverse()
    records = []
    for base in providers:
        try:
            request = Request(base + method + params, headers=SINA_HEADERS)
            with urlopen(request, timeout=8) as response:
                records = json.load(response)
            if isinstance(records, list) and records:
                break
        except (OSError, ValueError):
            records = []
    bars = []
    for record in records if isinstance(records, list) else []:
        if period == "1d":
            bars.append({"date": record["day"], "open": float(record["open"]), "close": float(record["close"]), "high": float(record["high"]), "low": float(record["low"]), "volume": float(record["volume"])})
        else:
            bars.append({"timestamp": record["day"].replace(" ", "T") + "+08:00", "open": float(record["open"]), "close": float(record["close"]), "high": float(record["high"]), "low": float(record["low"]), "volume": float(record["volume"])})
    return bars


def history(code: str, range_: str) -> dict | None:
    if not _find(code): return None
    all_bars = _bars(code, count=260)
    count = {"1M": 22, "3M": 64, "1Y": 252}[range_]
    return {"code": code, "range": range_, "interval": "1d", "adjustment": "none", "data": all_bars[-count:],
        "source": "sina", "is_mock": False, "as_of": datetime.now().astimezone().isoformat()}


def chart_bars(code: str, interval: str, range_: str = "3M", trade_date: str | None = None) -> dict | None:
    from app.providers.market_bars import bars
    return bars(code, interval, range_, trade_date)


def quote(code: str) -> dict | None:
    raw = _find(code)
    if not raw: return None
    item = _row(raw)
    bars = _bars(code, count=260)
    closes = [bar["close"] for bar in bars]
    def ret(days): return round((closes[-1] / closes[-days-1] - 1) * 100, 2) if len(closes) > days else None
    item["return_20d"] = ret(20)
    item["performance"] = {str(days): ret(days) for days in (5, 20, 60, 120)}
    item["moving_averages"] = {str(days): round(sum(closes[-days:]) / days, 2) if len(closes) >= days else None for days in (20, 50, 200)}
    item["year_high"] = max((bar["high"] for bar in bars), default=item["high"])
    item["year_low"] = min((bar["low"] for bar in bars), default=item["low"])
    item["sparkline"] = [{"date": bar["date"], "close": bar["close"]} for bar in bars[-20:]]
    industry = raw.get("f100")
    peers = [candidate for candidate in _cache.get("quotes", (0, []))[1]
             if industry and industry != "A股" and candidate.get("f100") == industry and candidate.get("f12") != code]
    peers.sort(key=lambda candidate: _number(candidate, "f6", 0) or 0, reverse=True)
    item["peers"] = [{**_row(candidate), "return_20d": None} for candidate in peers[:6]]
    prior_volumes = [bar["volume"] for bar in bars[-21:-1]]
    if prior_volumes and item["volume"]:
        item["relative_volume"] = round(item["volume"] / (sum(prior_volumes) / len(prior_volumes)), 2)
    return item


def _index(code: str, name: str, secid: str, count: int) -> dict:
    symbol = ("sh" if code.endswith("SH") else "sz") + code[:6]
    def sina(scale, size):
        url = "https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketData.getKLineData?" + urlencode({"symbol": symbol, "scale": scale, "ma": "no", "datalen": size})
        request = Request(url, headers={**HEADERS, "Referer": "https://finance.sina.com.cn/"})
        with urlopen(request, timeout=6) as response: return json.loads(response.read().decode("utf-8"))
    daily = sina(240, count)
    trend = [{"date": item["day"], "close": float(item["close"])} for item in daily or []]
    intraday = [{"timestamp": item["day"].replace(" ", "T") + "+08:00", "close": float(item["close"])} for item in sina(5, 48) or []]
    last = trend[-1]["close"] if trend else None
    prev = trend[-2]["close"] if len(trend) > 1 else None
    change = last - prev if last is not None and prev is not None else None
    return {"id": code, "name": name, "price": last, "change": change,
        "change_percent": change / prev * 100 if change is not None and prev else None,
        "trend": trend, "intraday": intraday}


def _refresh_indices(count: int) -> None:
    try:
        specs = (("000001.SH", "上证指数", "1.000001"), ("399001.SZ", "深证成指", "0.399001"), ("399006.SZ", "创业板指", "0.399006"))
        def fetch(spec):
            try: return _index(*spec, count)
            except Exception:
                code, name, _ = spec
                return {"id": code, "name": name, "price": None, "change": None, "change_percent": None, "trend": [], "intraday": []}
        with ThreadPoolExecutor(max_workers=3) as pool:
            values = list(pool.map(fetch, specs))
        _index_cache[count] = (time.time() + 300, values)
    except Exception:
        pass
    finally:
        with _index_lock: _index_refreshing.discard(count)


def _refresh_quotes() -> None:
    global _quotes_refreshing
    try: _all_quotes()
    except Exception: pass
    finally:
        with _quotes_lock: _quotes_refreshing = False


def overview(range_: str) -> dict:
    _ensure_market_snapshot()
    cached = _overview_cache.get(range_)
    if cached and cached[0] > time.time():
        return cached[1]
    count = {"1M": 22, "3M": 64, "1Y": 252}[range_]
    global _quotes_refreshing
    quote_entry = _cache.get("quotes")
    if not quote_entry or quote_entry[0] <= time.time():
        with _quotes_lock:
            if not _quotes_refreshing:
                _quotes_refreshing = True
                threading.Thread(target=_refresh_quotes, name="market-quotes-refresh", daemon=True).start()
    raw_quotes = quote_entry[1] if quote_entry else []
    items = [_row(raw) for raw in raw_quotes if raw.get("f2") not in (None, "-")]
    groups: dict[str, list[dict]] = {}
    for item in items: groups.setdefault(item["industry"], []).append(item)
    sectors = []
    for name, members in groups.items():
        if not name or len(members) < 2: continue
        shown = sorted(members, key=lambda stock: stock["estimated_turnover"], reverse=True)[:20]
        sectors.append({"id": name, "name": name, "change_percent": sum(s["change_percent"] for s in members) / len(members),
            "return_5d": None, "return_20d": None, "return_60d": None, "return_120d": None,
            "advance_ratio": sum(s["change_percent"] > 0 for s in members) / len(members) * 100,
            "estimated_turnover": sum(s["estimated_turnover"] for s in members),
            "leader": max(members, key=lambda s: s["change_percent"]), "stocks": shown, "total_stocks": len(members)})
    index_entry = _index_cache.get(count)
    if index_entry and index_entry[0] > time.time():
        indices = index_entry[1]
    else:
        with _index_lock:
            if count not in _index_refreshing:
                _index_refreshing.add(count)
                threading.Thread(target=_refresh_indices, args=(count,), name=f"market-index-{count}", daemon=True).start()
        indices = [{"id": code, "name": name, "price": None, "change": None, "change_percent": None, "trend": [], "intraday": []}
                   for code, name, _ in (("000001.SH", "上证指数", "1.000001"), ("399001.SZ", "深证成指", "0.399001"), ("399006.SZ", "创业板指", "0.399006"))]
    market = _market_snapshot
    market_rows = {row["f12"]: row for row in market["rows"]}
    market_rows.update((row["f12"], row) for row in raw_quotes if _exchange(row["f12"]))
    changes = [row["f3"] for row in market_rows.values()
               if row.get("f2") not in (None, "-", 0) and isinstance(row.get("f3"), (int, float))]
    advancing = sum(change > 0 for change in changes)
    unchanged = sum(change == 0 for change in changes)
    news = intel.cached_market_feed(18)
    community = intel.cached_community()
    last_trade_date = indices[0]["trend"][-1]["date"] if indices and indices[0]["trend"] else ""
    result = {"range": range_, "market_status": _market_status(last_trade_date), "indices": indices,
        "featured": [_row(row) for code in ("600519", "300750", "000001", "601318") for row in items if row["code"] == code],
        "breadth": {"advancing": advancing, "unchanged": unchanged,
                    "declining": len(changes)-advancing-unchanged, "total": len(changes),
                    "universe_total": market["expected"], "coverage": "complete" if market["complete"] else "partial"},
        "above_ma": {}, "new_extremes": None, "breadth_history": [], "sectors": sectors,
        "editorial": {**community, "community_errors": community.get("errors", []),
            "community_updated_at": community.get("updated_at", ""),
            "community_cached": community.get("cached", False), "news": news},
        "community_source": "eastmoney_guba",
        "source": "eastmoney+sina", "is_mock": False, "as_of": datetime.now().astimezone().isoformat()}
    if items and any(index["trend"] for index in indices):
        _overview_cache[range_] = (time.time() + 15, result)
    return result


def _market_status(last_trade_date: str = "") -> str:
    now = datetime.now().astimezone()
    if last_trade_date and last_trade_date != now.date().isoformat(): return "closed"
    if now.weekday() >= 5: return "closed"
    minute = now.hour * 60 + now.minute
    if minute < 9 * 60 + 30: return "pre_open"
    if 11 * 60 + 30 <= minute < 13 * 60: return "lunch_break"
    if 9 * 60 + 30 <= minute < 11 * 60 + 30 or 13 * 60 <= minute < 15 * 60: return "open"
    return "closed"
