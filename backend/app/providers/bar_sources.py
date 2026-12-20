"""Unadjusted OHLCV adapters. Sina timestamps are period END times, volume is shares."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.providers import live

CST = timezone(timedelta(hours=8))


def sina(symbol: str, interval: str) -> list[dict]:
    params = urlencode({"symbol": symbol, "scale": 240 if interval == "1d" else 5,
                        "ma": "no", "datalen": 1023})
    request = Request("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketData.getKLineData?" + params,
                      headers=live.SINA_HEADERS)
    with urlopen(request, timeout=8) as response:
        rows = json.loads(response.read().decode("utf-8"))
    if not isinstance(rows, list):
        raise ValueError("新浪未返回行情列表")
    return [{"time": row.get("day"), **{key: row.get(key) for key in
             ("open", "high", "low", "close", "volume", "amount")}} for row in rows]


def eastmoney(code: str, interval: str) -> list[dict]:
    exchange = live._exchange(code)
    result = live._json(live.HISTORY, {
        "secid": f'{1 if exchange == "SH" else 0}.{code}', "klt": 101 if interval == "1d" else 5,
        "fqt": 0, "beg": "19900101", "end": "20500101", "lmt": 1023,
        "fields1": "f1,f2,f3,f4,f5,f6", "fields2": "f51,f52,f53,f54,f55,f56,f57",
    })
    data = result.get("data")
    if not isinstance(data, dict):
        raise ValueError("东方财富未返回行情数据")
    rows = []
    for value in data.get("klines") or []:
        cells = value.split(",")
        if len(cells) < 7:
            rows.append({"time": None})
            continue
        rows.append(dict(time=cells[0], open=cells[1], close=cells[2], high=cells[3], low=cells[4],
                         volume=float(cells[5]) * 100, amount=cells[6]))
    return rows


def normalize(rows: list[dict], interval: str, now: datetime) -> tuple[list[dict], int]:
    import math

    result = {}
    bad = 0
    for raw in rows:
        try:
            end = datetime.fromisoformat(raw["time"]).replace(tzinfo=CST)
            if interval == "1d":
                end = end.replace(hour=15, minute=0, second=0, microsecond=0)
            minute = end.hour * 60 + end.minute
            if end.weekday() > 4 or (interval == "5m" and
               (minute % 5 or not (575 <= minute <= 690 or 785 <= minute <= 900))):
                raise ValueError("非连续交易周期")
            prices = {key: float(raw[key]) for key in ("open", "high", "low", "close", "volume")}
            if not all(math.isfinite(value) for value in prices.values()):
                raise ValueError("非有限数")
            if prices["volume"] < 0 or prices["low"] <= 0 or not (
                prices["low"] <= min(prices["open"], prices["close"]) <=
                max(prices["open"], prices["close"]) <= prices["high"]
            ):
                raise ValueError("无效 OHLCV")
            amount = float(raw["amount"]) if raw.get("amount") is not None else None
            if amount is not None and (not math.isfinite(amount) or amount < 0):
                raise ValueError("无效成交额")
            day = end.date().isoformat()
            if day > now.date().isoformat():
                raise ValueError("未来日期")
            result[end.isoformat()] = {"trade_date": day, "date": day, "bar_end": end.isoformat(),
                                      "is_closed": end <= now, "amount": amount, **prices}
        except (ValueError, TypeError, KeyError, OverflowError):
            bad += 1
    return [result[key] for key in sorted(result)], bad

def tencent_daily(symbol: str, start: str, end: str) -> list[dict]:
    """Unadjusted Tencent daily history, paginated by year to avoid the 640-row cap."""
    from datetime import date
    start_date, end_date = date.fromisoformat(start), date.fromisoformat(end)
    if start_date > end_date:
        raise ValueError("Invalid date range")
    result = {}
    for year in range(start_date.year, end_date.year + 1):
        first = max(start_date, date(year, 1, 1))
        last = min(end_date, date(year, 12, 31))
        query = urlencode({"param": f"{symbol},day,{first},{last},640,"})
        request = Request("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?" + query,
                          headers={"User-Agent":"Mozilla/5.0","Referer":"https://gu.qq.com/"})
        with urlopen(request, timeout=10) as response:
            payload = json.loads(response.read().decode("utf-8"))
        node = (payload.get("data") or {}).get(symbol) or {}
        # Never accept qfqday/hfqday: future corporate actions contaminate replay.
        batch = node.get("day")
        if not isinstance(batch, list):
            raise ValueError("Tencent unadjusted history unavailable")
        multiplier = 1 if symbol.startswith(("sh688","sh689")) else 100
        for item in batch:
            if len(item) < 6 or not str(first) <= item[0] <= str(last):
                continue
            result[item[0]] = {"time":item[0],"open":item[1],"close":item[2],"high":item[3],"low":item[4],
                               "volume":float(item[5])*multiplier,"amount":None}
    if not result:
        raise ValueError("Empty Tencent daily data")
    return list(result.values())
