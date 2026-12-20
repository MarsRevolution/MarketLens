"""Optional licensed daily limits and real money-flow series."""
from __future__ import annotations

import json
import logging
import math
import os
from datetime import date, datetime, timezone
from urllib.request import Request, urlopen

from app.providers import live

log = logging.getLogger(__name__)
_cache: dict[str, tuple[float, dict]] = {}


class P2Unavailable(Exception):
    pass


def _tushare(api_name: str, params: dict, fields: str) -> list[dict] | None:
    token = os.getenv("TUSHARE_TOKEN", "").strip()
    if not token:
        return None
    request = Request("https://api.tushare.pro", data=json.dumps({
        "api_name": api_name, "token": token, "params": params, "fields": fields,
    }).encode("utf-8"), headers={"Content-Type": "application/json", "User-Agent": live.HEADERS["User-Agent"]})
    with urlopen(request, timeout=8) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if payload.get("code"):
        raise P2Unavailable(f"Tushare {api_name} 查询失败：{payload.get('msg', '上游错误')}")
    result = payload.get("data") or {}
    columns, items = result.get("fields", []), result.get("items", [])
    return [dict(zip(columns, item)) for item in items]


def attach_limits(code: str, rows: list[dict]) -> tuple[str, str]:
    if not rows:
        return "no_coverage", "当前区间没有日 K"
    dates = [row["trade_date"].replace("-", "") for row in rows]
    key = f"limits:{code}:{min(dates)}:{max(dates)}"
    cached = _cache.get(key)
    if cached and cached[0] > datetime.now().timestamp():
        result = cached[1]
    else:
        try:
            result = _tushare("stk_limit", {
                "ts_code": f"{code}.{live._exchange(code)}", "start_date": min(dates), "end_date": max(dates),
            }, "trade_date,up_limit,down_limit")
            _cache[key] = (datetime.now().timestamp() + 300, result)
        except (OSError, ValueError, TypeError, P2Unavailable) as error:
            log.warning("daily limits unavailable code=%s error=%s", code, error)
            for row in rows:
                row["price_limit"] = None
            return "unavailable", "涨跌停价源暂不可用"
    if result is None:
        for row in rows:
            row["price_limit"] = None
        return "not_configured", "未配置 TUSHARE_TOKEN，涨跌停价未覆盖"
    limits = {str(item["trade_date"]): item for item in result if item.get("trade_date")}
    covered = 0
    for row in rows:
        item = limits.get(row["trade_date"].replace("-", ""))
        up = float(item["up_limit"]) if item and item.get("up_limit") is not None else None
        down = float(item["down_limit"]) if item and item.get("down_limit") is not None else None
        if not up or not down:
            row["price_limit"] = None
            continue
        covered += 1
        # A-share stock quotes use fen ticks. Tushare prices are already rounded to this precision.
        tolerance = 0.005 + 1e-9
        row["price_limit"] = {
            "up_limit": up, "down_limit": down,
            "upper_touched": row["high"] >= up - tolerance,
            "lower_touched": row["low"] <= down + tolerance,
            "close_at_upper": abs(row["close"] - up) <= tolerance,
            "close_at_lower": abs(row["close"] - down) <= tolerance,
        }
    status = "ok" if covered == len(rows) else "partial" if covered else "no_coverage"
    return status, "" if covered == len(rows) else "部分交易日没有有效涨跌停价；可能为新股、停牌或限价规则不适用"


def _akshare_money_flow(code: str) -> dict[str, float]:
    import akshare

    market = live._exchange(code)
    if not market:
        raise P2Unavailable("无法识别股票所属市场")
    frame = akshare.stock_individual_fund_flow(stock=code, market=market.lower())
    if frame.empty:
        return {}
    values = {}
    for day, amount in frame[["日期", "主力净流入-净额"]].itertuples(index=False, name=None):
        if not isinstance(day, date):
            continue
        day_key = day.isoformat()[:10].replace("-", "")
        if day_key.isdigit() and len(day_key) == 8 and math.isfinite(amount):
            values[day_key] = float(amount)
    return values


def collect_money_flow(code: str) -> dict:
    key = f"flow-source:{code}"
    cached = _cache.get(key)
    if cached and cached[0] > datetime.now().timestamp():
        return cached[1]
    try:
        values = _akshare_money_flow(code)
    except Exception as error:
        log.warning("money flow unavailable code=%s error=%s", code, error)
        raise P2Unavailable("AkShare 东方财富资金流数据暂不可用") from error
    fetched_at = datetime.now(timezone.utc)
    result = {"source": "eastmoney_akshare", "fetched_at": fetched_at.isoformat(), "values": values}
    _cache[key] = (fetched_at.timestamp() + 60, result)
    return result


def money_flow(code: str, range_: str) -> dict:
    key = f"{code}:{range_}"
    if key in _cache and _cache[key][0] > datetime.now().timestamp():
        return _cache[key][1]
    count = {"1M": 22, "3M": 64, "1Y": 252}[range_]
    observed = collect_money_flow(code)
    values = observed["values"]

    try:
        bars = live._cached(f"p2-daily:{code}", 30, lambda: live._bars(code, count=260))
    except (OSError, ValueError, TypeError, KeyError) as error:
        log.warning("money flow daily bars unavailable code=%s error=%s", code, error)
        bars = []
    dates = {row["date"].replace("-", "") for row in bars[-count:]}
    end_date = max(dates | {datetime.now().strftime("%Y%m%d")})
    start_date = min(dates, default="")
    flow_dates = {day for day in values if start_date <= day <= end_date}
    display_dates = sorted(dates | flow_dates)[-count:]
    source = "eastmoney"
    data = [{"trade_date": day, "main_net_amount": values.get(day),
             "source": source, "unit": "CNY"} for day in display_dates]
    available = sum(row["main_net_amount"] is not None for row in data)
    status = "no_coverage" if not available else "partial" if not dates or available < len(data) else "ok"
    reasons = {
        "no_coverage": "当前区间没有可用的东方财富资金流数据",
        "partial": "部分交易日未覆盖，或日线暂不可用；空值表示缺失",
        "ok": "",
    }
    result = {"code": code, "range": range_, "benchmark": "主力净流入额",
              "definition": "东方财富主力净流入（AkShare）", "unit": "CNY", "source": source,
              "data_status": status, "reason": reasons[status], "data": data,
              "fetched_at": observed["fetched_at"]}
    _cache[key] = (datetime.now().timestamp() + 60, result)
    return result
