"""Versioned chart windows, real-data cache, source failover and indicator warm-up."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from app.providers import bar_sources as sources, live, p2_data
from app.providers.indicators import enrich

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3] / ".cache" / "market-bars"
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_calendar: tuple[float, list[str]] = (0, [])
_calendar_lock = threading.Lock()
_memory: dict[str, dict] = {}
VOLUME_SPIKE_THRESHOLD = float(os.getenv("VOLUME_SPIKE_THRESHOLD", "2.0"))


class Unavailable(Exception):
    pass


def clock() -> datetime:
    return datetime.now(sources.CST)


def session_status(now: datetime, trading_dates: list[str]) -> str:
    day = now.date().isoformat()
    if now.weekday() >= 5:
        return "closed"
    if day not in trading_dates:
        return "unknown"
    minute = now.hour * 60 + now.minute
    if minute < 570:
        return "pre_open"
    if 690 <= minute < 780:
        return "lunch_break"
    return "open" if 570 <= minute < 690 or 780 <= minute < 900 else "closed"


def trading_dates() -> list[str]:
    """Observed exchange sessions from the Shanghai index; never invent holidays."""
    global _calendar
    with _calendar_lock:
        if _calendar[0] > time.monotonic():
            return _calendar[1]
        days = set(_calendar[1])
        try:
            rows, _ = sources.normalize(sources.sina("sh000001", "1d"), "1d", clock())
            days.update(row["trade_date"] for row in rows)
        except (OSError, ValueError, TypeError):
            log.warning("calendar unavailable; retained %s observed sessions", len(days))
        if clock().date().isoformat() not in days and clock().weekday() < 5:
            try:
                rows, _ = sources.normalize(sources.sina("sh000001", "5m"), "5m", clock())
                days.update(row["trade_date"] for row in rows)
            except (OSError, ValueError, TypeError):
                log.warning("minute calendar confirmation unavailable")
        _calendar = (time.monotonic() + (300 if days else 60), sorted(days))
        return _calendar[1]


def read_cache(key: str) -> dict | None:
    if key in _memory:
        return _memory[key]
    path = ROOT / f"{key}.json"
    if not path.exists():
        return None
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        if value.get("schema") == 1 and value.get("rows"):
            _memory[key] = value
            return value
    except (OSError, ValueError):
        log.warning("unreadable market cache: %s", key)
    return None


def load(code: str, interval: str) -> tuple[dict, bool]:
    key = f"{code}-{interval}"
    with _guard:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        cached = read_cache(key)
        now = clock()
        # The same canonical series powers every range and trade-date request.
        if cached and (now - datetime.fromisoformat(cached.get("attempted_at", cached["fetched_at"]))).total_seconds() < 25:
            log.info("bars cache_hit code=%s interval=%s", code, interval)
            return cached, cached.get("failed", False)
        errors = []
        symbol = live._exchange(code).lower() + code
        providers = [("sina", lambda: sources.sina(symbol, interval)),
                     ("eastmoney", lambda: sources.eastmoney(code, interval))]
        preferred = os.getenv("BARS_PRIMARY_SOURCE", "sina")
        if preferred == "eastmoney":
            providers.reverse()
        for name, fetch in providers:
            started = time.monotonic()
            try:
                raw = fetch()
                observed = clock()
                rows, bad = sources.normalize(raw, interval, now)
                if not rows:
                    raise ValueError("空行情，无法确认停牌或覆盖范围")
                # Only merge the same source and price convention. Other-source success replaces the window.
                for row in rows:
                    row["observed_at"] = observed.isoformat()
                if cached and cached["source"] == name:
                    merged = {row["bar_end"]: row for row in cached["rows"]}
                    merged.update((row["bar_end"], row) for row in rows)
                    rows = [merged[key] for key in sorted(merged)]
                version = hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()[:16]
                value = dict(schema=1, code=code, source=name, rows=rows, fetched_at=observed.isoformat(),
                             bad_rows=bad, version=version, failed=False)
                _memory[key] = value
                try:
                    ROOT.mkdir(parents=True, exist_ok=True)
                    path = ROOT / f"{key}.json"
                    temp = path.with_suffix(".tmp")
                    temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
                    temp.replace(path)
                except OSError:
                    log.exception("cannot persist market cache %s", key)
                log.info("bars source=%s code=%s interval=%s rows=%s bad=%s elapsed=%.2f switched=%s",
                         name, code, interval, len(rows), bad, time.monotonic() - started,
                         bool(cached and cached["source"] != name))
                return value, False
            except (OSError, ValueError, TypeError, KeyError) as error:
                errors.append(f"{name}: {type(error).__name__}")
                log.warning("bars source_failed=%s code=%s elapsed=%.2f error=%s", name, code, time.monotonic() - started, error)
        if cached:
            cached.update(attempted_at=now.isoformat(), failed=True)
            return cached, True
        raise Unavailable("行情源暂不可用，且没有真实历史缓存；请稍后重试（" + "; ".join(errors) + "）")


def expected_minute_ends(day: str, now: datetime) -> list[str]:
    start = datetime.fromisoformat(day).replace(tzinfo=sources.CST)
    return [(start + timedelta(minutes=minute)).isoformat()
            for minute in [*range(575, 691, 5), *range(785, 901, 5)]
            if start + timedelta(minutes=minute) <= now]


def mark_volume_spikes(rows: list[dict], threshold: float = VOLUME_SPIKE_THRESHOLD) -> list[dict]:
    """Compare each daily volume with the preceding 20 valid sessions."""
    for index, row in enumerate(rows):
        row["volume_spike"] = None
        if not row.get("is_closed", True):
            continue
        prior = [item["volume"] for item in rows[:index]
                 if item.get("is_closed", True) and item.get("volume") is not None and item["volume"] >= 0][-20:]
        baseline = sum(prior) / len(prior) if len(prior) == 20 else None
        ratio = row["volume"] / baseline if baseline else None
        row["volume_spike"] = ({"volume": row["volume"], "baseline_volume": baseline,
                                "ratio": ratio, "threshold": threshold}
                               if baseline and ratio is not None and ratio >= threshold else None)
    return rows


def comparison(code: str, range_: str) -> dict | None:
    if not live._exchange(code):
        return None
    stock, failed = load(code, "1d")
    if failed:
        raise Unavailable("个股日线使用过期缓存，无法提供可信的同期基准比较")
    try:
        index = live._cached("comparison:000300.SH", 300,
                             lambda: live._index("000300.SH", "沪深300", "1.000300", 260))
        benchmark = {row["date"]: float(row["close"]) for row in index["trend"] if row.get("close") is not None}
    except (OSError, ValueError, TypeError, KeyError, IndexError) as error:
        log.warning("benchmark source_failed=000300.SH error=%s", error)
        raise Unavailable("沪深300历史数据暂不可用") from error
    stocks = {row["trade_date"]: row for row in stock["rows"] if row["is_closed"]}
    common = sorted(stocks.keys() & benchmark.keys())
    count = {"1M": 22, "3M": 64, "1Y": 252}[range_]
    common = common[-count:]
    if not common:
        return {"code": code, "benchmark": "000300.SH", "benchmark_name": "沪深300", "range": range_,
                "adjustment": "none", "source": {"stock": stock["source"], "benchmark": "sina"},
                "data_status": "no_common_dates", "start_date": None, "data": []}
    first_stock = stocks[common[0]]["close"]
    first_index = benchmark[common[0]]
    if first_stock <= 0 or first_index <= 0:
        return {"code": code, "benchmark": "000300.SH", "benchmark_name": "沪深300", "range": range_,
                "adjustment": "none", "source": {"stock": stock["source"], "benchmark": "sina"},
                "data_status": "no_common_dates", "start_date": common[0], "data": []}
    data = [{"trade_date": day, "stock_close": stocks[day]["close"], "benchmark_close": benchmark[day],
             "stock_return": (stocks[day]["close"] / first_stock - 1) * 100,
             "benchmark_return": (benchmark[day] / first_index - 1) * 100}
            for day in common]
    return {"code": code, "benchmark": "000300.SH", "benchmark_name": "沪深300", "range": range_,
            "adjustment": "none", "source": {"stock": stock["source"], "benchmark": "sina"},
            "data_status": "ok", "start_date": common[0], "data": data}


def bars(code: str, interval: str, range_: str, trade_date: str | None) -> dict | None:
    if trade_date:
        try:
            requested = date.fromisoformat(trade_date)
        except ValueError as error:
            raise ValueError("trade_date 必须为有效日期") from error
        if requested > clock().date():
            raise ValueError("trade_date 不能晚于今天")
    if not live._exchange(code):
        return None
    value, failed = load(code, interval)
    now = clock()
    rows = [{**row, "is_closed": datetime.fromisoformat(row["bar_end"]) <= datetime.fromisoformat(value["fetched_at"])}
            for row in value["rows"]]
    closed = enrich([row for row in rows if row["is_closed"]])
    indicator_fields = ("ma5", "ma10", "ma20", "dif", "dea", "macd_hist")
    indicators = {row["bar_end"]: row for row in closed}
    for row in rows:
        if row["bar_end"] in indicators:
            row.update({key: indicators[row["bar_end"]][key] for key in indicator_fields})
    # Unclosed observations are displayed separately and cannot seed any indicator.
    for row in rows:
        if not row["is_closed"]:
            row.update({key: None for key in ("ma5", "ma10", "ma20", "dif", "dea", "macd_hist")})
    available = sorted({row["trade_date"] for row in rows})
    calendar = sorted(set(trading_dates()) | set(available))
    chosen = trade_date or (calendar[-1] if calendar else available[-1])
    if interval == "1d":
        mark_volume_spikes(rows)
        selected = rows[-{"1M": 22, "3M": 64, "1Y": 252}[range_]:]
        limit_status, limit_reason = p2_data.attach_limits(code, selected)
    else:
        selected = [row for row in rows if row["trade_date"] == chosen]
        limit_status, limit_reason = "daily_only", "涨跌停标记仅用于日 K"
        if selected and selected[-1]["is_closed"] is False:
            selected[-1].update({key: None for key in indicator_fields})
    gaps = []
    if selected:
        actual = {row["bar_end"] for row in selected if row["is_closed"]}
        expected = expected_minute_ends(chosen, now) if interval == "5m" else [
            day + "T15:00:00+08:00" for day in calendar
            if selected[0]["trade_date"] <= day <= selected[-1]["trade_date"] and day + "T15:00:00+08:00" <= now.isoformat()]
        gaps = [end for end in expected if end not in actual]
    latest_closed = next((row for row in reversed(rows) if row["is_closed"]), None)
    latest_end = latest_closed["bar_end"] if latest_closed else None
    status = session_status(now, calendar)
    stale = failed
    latest_day = calendar[-1] if calendar else available[-1]
    if latest_end:
        if interval == "5m":
            expected_latest = expected_minute_ends(latest_day, now)
            stale |= bool(expected_latest and datetime.fromisoformat(expected_latest[-1]) - datetime.fromisoformat(latest_end) > timedelta(minutes=10))
        else:
            completed_days = [day for day in calendar if day + "T15:00:00+08:00" <= now.isoformat()]
            stale |= bool(completed_days and latest_end[:10] < completed_days[-1])
    data_status = "stale" if stale else "partial" if gaps or value["bad_rows"] else "ok"
    reason = "上游不可用，展示最近成功缓存" if failed else "行情落后于最近应闭合周期" if stale else ""
    if not selected:
        data_status = "no_trading" if chosen not in calendar and date.fromisoformat(chosen).weekday() >= 5 else "no_coverage"
        reason = "非交易日" if data_status == "no_trading" else "来源未覆盖该日；无法据此确认停牌"
    affected = gaps[0] if gaps else None
    for row in selected:
        row["indicator_status"] = "gap_affected" if affected and row["bar_end"] >= affected else "ok"
    return dict(code=code, security=f"{code}.{live._exchange(code)}", interval=interval,
                range=range_ if interval == "1d" else None, trade_date=chosen if interval == "5m" else None,
                adjustment="none", source=value["source"], is_mock=False, as_of=latest_end,
                fetched_at=value["fetched_at"], market_status=status, data_status=data_status, reason=reason,
                limit_status=limit_status, limit_reason=limit_reason,
                version=value["version"], available_dates=available, gaps=gaps, bad_rows=value["bad_rows"],
                calendar_source="sina_shanghai_index_observed_sessions", calendar_verified=now.date().isoformat() in calendar,
                units={"price": "CNY", "volume": "shares", "amount": "CNY"}, data=selected)
