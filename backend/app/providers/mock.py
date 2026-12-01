from __future__ import annotations

import math
import random
from datetime import date, datetime, timedelta, timezone

from app.providers import editorial

TZ = timezone(timedelta(hours=8))
AS_OF = datetime(2025, 1, 10, 15, 0, tzinfo=TZ)
META = {"source": "mock", "is_mock": True, "as_of": AS_OF.isoformat()}

_ROWS = [
    ("600519", "贵州茅台", "SH", "白酒", 1528.6, 1.23, 1515, 1538.8, 1508.2, 3260000, 1_920_000_000_000, 24.86),
    ("300750", "宁德时代", "SZ", "电池", 245.8, -0.72, 248, 249.3, 244.1, 18100000, 1_080_000_000_000, 22.10),
    ("000001", "平安银行", "SZ", "银行", 11.64, 0.43, 11.58, 11.71, 11.56, 52300000, 225_900_000_000, 5.04),
    ("601318", "中国平安", "SH", "保险", 52.17, -0.29, 52.3, 52.6, 51.9, 30100000, 950_000_000_000, 8.42),
    ("002594", "比亚迪", "SZ", "汽车", 273.4, 1.08, 270.5, 275, 268.5, 14500000, 795_000_000_000, 21.30),
    ("000858", "五粮液", "SZ", "白酒", 135.62, 2.14, 133, 136.4, 132.8, 14800000, 526_400_000_000, 17.42),
    ("000568", "泸州老窖", "SZ", "白酒", 118.32, -0.36, 119.1, 120.2, 117.6, 9250000, 174_200_000_000, 13.81),
    ("300014", "亿纬锂能", "SZ", "电池", 43.81, -1.48, 44.2, 44.8, 43.5, 23500000, 89_600_000_000, 19.56),
    ("002074", "国轩高科", "SZ", "电池", 20.18, 0.65, 20.02, 20.37, 19.97, 17100000, 36_100_000_000, 36.42),
    ("600036", "招商银行", "SH", "银行", 39.36, 0.92, 39.01, 39.48, 38.96, 26700000, 992_700_000_000, 7.32),
    ("601398", "工商银行", "SH", "银行", 6.54, 0, 6.54, 6.57, 6.49, 128000000, 2_330_000_000_000, 6.29),
    ("601628", "中国人寿", "SH", "保险", 38.25, 1.54, 37.73, 38.6, 37.51, 14700000, 1_080_000_000_000, 10.28),
    ("601601", "中国太保", "SH", "保险", 31.52, -0.51, 31.8, 32.05, 31.32, 19500000, 303_200_000_000, 7.64),
    ("600104", "上汽集团", "SH", "汽车", 17.42, -2.08, 17.79, 17.85, 17.31, 46100000, 201_500_000_000, 14.12),
    ("000625", "长安汽车", "SZ", "汽车", 12.64, 0, 12.61, 12.72, 12.5, 64000000, 125_300_000_000, 16.52),
]
STOCKS = {}
for row in _ROWS:
    code, name, exchange, industry, price, pct, open_, high, low, volume, cap, pe = row
    previous = round(price / (1 + pct / 100), 4)
    STOCKS[code] = {
        "code": code, "name": name, "exchange": exchange, "industry": industry,
        "currency": "CNY", "price": price, "previous_close": previous,
        "change": round(price - previous, 4), "change_percent": pct,
        "open": open_, "high": high, "low": low, "volume": volume,
        "estimated_turnover": round(price * volume, 2),
        "market_cap": cap, "pe_ttm": pe,
    }

INDICES = [
    {"id": "000001.SH", "name": "上证指数", "price": 3168.52, "change": 20.17, "change_percent": 0.64},
    {"id": "399001.SZ", "name": "深证成指", "price": 9795.94, "change": -34.29, "change_percent": -0.35},
    {"id": "399006.SZ", "name": "创业板指", "price": 1975.30, "change": 17.78, "change_percent": 0.91},
]
SECTORS = {"baijiu": "白酒", "bank": "银行", "battery": "电池", "insurance": "保险", "auto": "汽车"}
_DEMO_CALENDAR = [
    ("2025-01-14", "600519", "业绩预告"),
    ("2025-01-16", "300750", "经营数据"),
    ("2025-01-20", "600036", "业绩快报"),
]


def search(q: str, limit: int) -> list[dict]:
    needle = q.strip().casefold()
    rows = list(STOCKS.values())
    rows.sort(key=lambda s: (0 if s["code"] == needle else 1, 0 if s["code"].startswith(needle) or s["name"].casefold().startswith(needle) else 1, s["code"]))
    return [instrument(s) for s in rows if needle in s["code"].casefold() or needle in s["name"].casefold()][:limit]


def instrument(stock: dict) -> dict:
    return {key: stock[key] for key in ("code", "name", "exchange", "industry")}


def quote(code: str) -> dict | None:
    stock = STOCKS.get(code)
    if stock is None:
        return None
    bars = _stock_bars(stock, 252)
    sparkline = [{"date": bar["date"], "close": bar["close"]} for bar in bars[-20:]]
    peers = [_comparison_row(peer, _stock_bars(peer, 252)) for peer in STOCKS.values()
             if peer["industry"] == stock["industry"] and peer["code"] != code]
    return {
        **stock, **_comparison_row(stock, bars), "sparkline": sparkline,
        **_trading_metrics(stock, bars),
        "year_high": max(bar["high"] for bar in bars), "year_low": min(bar["low"] for bar in bars),
        "performance": {str(period): _period_return(bars, period) for period in (5, 20, 60, 120)},
        "moving_averages": {str(period): round(_average_close(bars, period), 2) for period in (20, 50, 200)},
        "peers": peers, **META,
    }


def _comparison_row(stock: dict, bars: list[dict]) -> dict:
    return {
        **instrument(stock), "price": stock["price"], "market_cap": stock["market_cap"],
        "pe_ttm": stock["pe_ttm"], "return_20d": _period_return(bars, 20),
    }


def _period_return(bars: list[dict], period: int) -> float:
    return round((bars[-1]["close"] / bars[-period - 1]["close"] - 1) * 100, 2)


def _average_close(bars: list[dict], period: int) -> float:
    return sum(bar["close"] for bar in bars[-period:]) / period


def _trading_metrics(stock: dict, bars: list[dict]) -> dict:
    prior_volume = sum(bar["volume"] for bar in bars[-21:-1]) / 20
    return {
        "amplitude_percent": round((stock["high"] - stock["low"]) / stock["previous_close"] * 100, 2),
        "relative_volume": round(stock["volume"] / prior_volume, 2),
    }


def _session_dates(count: int) -> list[date]:
    day = AS_OF.date()
    dates = []
    while len(dates) < count:
        if day.weekday() < 5:
            dates.append(day)
        day -= timedelta(days=1)
    return list(reversed(dates))


def _stock_bars(stock: dict, count: int) -> list[dict]:
    rows = _session_dates(count)
    seed = int(stock["code"][-2:])
    drift = (seed % 7 - 3) * 0.0009
    volume_baseline = stock["volume"] * (0.45 + seed % 13 * 0.08)
    bars = []
    for i, day in enumerate(rows):
        sessions_ago = count - 1 - i
        wave = math.sin(i * 0.31 + seed) * 0.018 + math.sin(i * 0.087 + seed) * 0.032
        close = stock["previous_close"] * (1 - sessions_ago * drift + wave)
        if sessions_ago == 1:
            close = stock["previous_close"]
        open_ = close * (1 + math.sin(i * 1.9 + seed) * 0.006)
        high = max(open_, close) * 1.008
        low = min(open_, close) * 0.992
        volume = round(volume_baseline * (0.65 + abs(math.sin(i * 1.3 + seed)) * 0.7))
        bars.append({"date": day.isoformat(), "open": round(open_, 2), "high": round(high, 2), "low": round(low, 2), "close": round(close, 4 if sessions_ago == 1 else 2), "volume": volume})
    last = stock
    bars[-1].update({"open": last["open"], "high": last["high"], "low": last["low"], "close": last["price"], "volume": last["volume"]})
    return bars


def history(code: str, range_: str) -> dict | None:
    stock = STOCKS.get(code)
    if stock is None:
        return None
    count = {"1M": 22, "3M": 64, "1Y": 252}[range_]
    return {"code": code, "range": range_, "interval": "1d", "adjustment": "none", "data": _stock_bars(stock, 252)[-count:], **META}


def _index_trend(index: dict, count: int) -> list[dict]:
    result = []
    for i, day in enumerate(_session_dates(count)):
        progress = i / max(1, count - 1)
        wave = math.sin(i * 0.29 + len(index["id"])) * 0.009 + math.sin(i * 0.073) * 0.015
        result.append({"date": day.isoformat(), "close": round(index["price"] * (0.94 + progress * 0.06 + wave), 2)})
    result[-1]["close"] = index["price"]
    return result


def _index_intraday(index: dict) -> list[dict]:
    session_times = [
        AS_OF.replace(hour=hour, minute=minute) + timedelta(minutes=offset)
        for hour, minute in ((9, 30), (13, 0))
        for offset in range(0, 121, 2)
    ]
    rng = random.Random(index["id"])
    n = len(session_times)
    open_ = index["price"] - index["change"] * 0.7
    noise = 0.0
    result = []
    for i, timestamp in enumerate(session_times):
        progress = i / (n - 1)
        noise = 0.66 * noise + rng.uniform(-0.0017, 0.0017)
        wave = math.sin(progress * 17) * 0.0036 + math.sin(progress * 8) * 0.0024 + noise
        close = open_ + (index["price"] - open_) * progress + index["price"] * math.sin(math.pi * progress) * wave
        result.append({"timestamp": timestamp.isoformat(), "close": round(close, 2)})
    return result


def overview(range_: str) -> dict:
    count = {"1M": 22, "3M": 64, "1Y": 252}[range_]
    stocks = []
    above_ma = dict.fromkeys(("50", "200"), 0)
    new_extremes = {"high": 0, "low": 0}
    breadth_history = [{"date": day.isoformat(), "high": 0, "low": 0} for day in _session_dates(60)]
    for stock in STOCKS.values():
        bars = _stock_bars(stock, 252)
        stocks.append({
            **_comparison_row(stock, bars),
            **{key: stock[key] for key in ("change_percent", "estimated_turnover", "volume")},
            **_trading_metrics(stock, bars),
            "trend": [bar["close"] for bar in bars[-20:]],
            **{f"return_{period}d": _period_return(bars, period) for period in (5, 60, 120)},
        })
        for period in above_ma:
            above_ma[period] += stock["price"] > _average_close(bars, int(period))
        new_extremes["high"] += bars[-1]["high"] > max(bar["high"] for bar in bars[:-1])
        new_extremes["low"] += bars[-1]["low"] < min(bar["low"] for bar in bars[:-1])
        for i, snapshot in enumerate(breadth_history, len(bars) - len(breadth_history)):
            prior = bars[i - 20:i]
            snapshot["high"] += bars[i]["high"] > max(bar["high"] for bar in prior)
            snapshot["low"] += bars[i]["low"] < min(bar["low"] for bar in prior)
    breadth = {
        "advancing": sum(stock["change_percent"] > 0 for stock in stocks),
        "unchanged": sum(stock["change_percent"] == 0 for stock in stocks),
        "declining": sum(stock["change_percent"] < 0 for stock in stocks),
    }
    sectors = []
    for sector_id, name in SECTORS.items():
        members = [stock for stock in stocks if stock["industry"] == name]
        leader = max(members, key=lambda stock: stock["change_percent"])
        sectors.append({
            "id": sector_id, "name": name,
            "change_percent": round(sum(stock["change_percent"] for stock in members) / len(members), 2),
            **{f"return_{period}d": round(sum(stock[f"return_{period}d"] for stock in members) / len(members), 2)
               for period in (5, 20, 60, 120)},
            "advance_ratio": round(100 * sum(stock["change_percent"] > 0 for stock in members) / len(members), 2),
            "estimated_turnover": sum(stock["estimated_turnover"] for stock in members),
            "leader": instrument(leader), "stocks": members,
        })
    return {
        "range": range_,
        "market_status": "closed",
        "indices": [{**item, "trend": _index_trend(item, count), "intraday": _index_intraday(item)} for item in INDICES],
        "featured": [quote(code) for code in list(STOCKS)[:4]],
        "breadth": {**breadth, "total": len(stocks)},
        "above_ma": above_ma,
        "new_extremes": new_extremes,
        "breadth_history": breadth_history,
        "sectors": sectors,
        "calendar": [{"date": day, "event": event, **instrument(STOCKS[code])}
                     for day, code, event in _DEMO_CALENDAR],
        "editorial": {
            "ideas": editorial.IDEAS,
            "community": [{"code": code, "threads": threads, "change": change}
                          for code, threads, change in editorial.COMMUNITY],
            "news": editorial.NEWS,
            "ipo": editorial.IPO,
        },
        **META,
    }
