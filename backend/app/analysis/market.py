"""Collect genuine, time-stamped market inputs for one confirmed session."""
from concurrent.futures import ThreadPoolExecutor

from app.providers import bar_sources, intel, live, market_bars, p2_data

from . import store
from .align import CLOSE, FREEZE, boundary, previous_session, timestamp

BENCHMARK = "000300.SH"


class SessionUnavailable(ValueError):
    pass


def choose_session(day: str | None, sessions: list[str], now) -> str:
    completed = [session for session in sessions if boundary(session) <= now]
    if day is None and completed:
        return completed[-1]
    if day in completed:
        return day
    raise SessionUnavailable("所选日期尚无已确认收盘的市场交易日")


def _index_bars(interval: str) -> dict:
    def fetch() -> dict:
        started = market_bars.clock()
        raw = bar_sources.sina("sh000300", interval)
        fetched = market_bars.clock().isoformat()
        rows, _ = bar_sources.normalize(raw, interval, started)
        return {"source": "sina_sh000300", "fetched_at": fetched, "rows": rows,
                "version": store.digest(rows)[:16]}
    return live._cached(f"analysis-index:{interval}", 25, fetch)


def _stock_bars(code: str, interval: str) -> dict:
    value, failed = market_bars.load(code, interval)
    return {**value, "status": "stale" if failed else "ok"}


def _select(loader, day: str, interval: str, cutoff, source: str, scheduled: bool) -> dict:
    try:
        value = loader()
    except (market_bars.Unavailable, OSError, ValueError, TypeError, KeyError):
        return {"source": source, "status": "unavailable", "rows": [], "fetched_at": None}
    meta = {key: value.get(key) for key in ("source", "fetched_at", "version")}
    if value.get("status") == "stale":
        return {**meta, "status": "stale", "rows": []}
    rows = [row for row in value["rows"] if row["is_closed"]
            and timestamp(row.get("observed_at", value["fetched_at"])) <= cutoff
            and (row["trade_date"] == day or (interval == "1d" and row["trade_date"] < day))]
    if scheduled:
        rows = [row for row in rows if row["trade_date"] != day
                or timestamp(row.get("observed_at", value["fetched_at"])) >= boundary(day)]
    rows = rows[-21:] if interval == "1d" else rows
    present = any(row["trade_date"] == day for row in rows)
    return {**meta, "status": "ok" if present else "no_coverage", "rows": rows}


def _flow(code: str, day: str, cutoff, scheduled: bool) -> dict:
    try:
        data = p2_data.collect_money_flow(code)
    except p2_data.P2Unavailable:
        return {"source": "eastmoney_akshare", "status": "unavailable",
                "fetched_at": None, "main_net_amount": None}
    fetched = timestamp(data["fetched_at"])
    value = data["values"].get(day.replace("-", ""))
    if fetched > cutoff or (scheduled and fetched < boundary(day)):
        value = None
    return {"source": data["source"], "status": "ok" if value is not None else "no_coverage",
            "fetched_at": data["fetched_at"], "main_net_amount": value}


def security_name(code: str) -> str:
    if code in intel.STOCK_NAMES:
        return intel.STOCK_NAMES[code]
    try:
        quote = live.quote(code)
        return quote["name"] if quote else ""
    except (OSError, ValueError, TypeError, KeyError):
        return ""


def capture(code: str, day: str, sessions: list[str], *, scheduled: bool) -> dict:
    freeze_at = boundary(day, FREEZE)
    # Completed requests supply their actual observation time. The scheduled
    # capture also enforces the 15:30 upper bound on each source.
    from datetime import datetime
    cutoff = freeze_at if scheduled else datetime.max.replace(tzinfo=freeze_at.tzinfo)
    with ThreadPoolExecutor(max_workers=6) as pool:
        pending = {
            "stock": pool.submit(_select, lambda: _stock_bars(code, "1d"), day, "1d", cutoff, "stock", scheduled),
            "benchmark": pool.submit(_select, lambda: _index_bars("1d"), day, "1d", cutoff, "sina_sh000300", scheduled),
            "stock_minutes": pool.submit(_select, lambda: _stock_bars(code, "5m"), day, "5m", cutoff, "stock", scheduled),
            "benchmark_minutes": pool.submit(_select, lambda: _index_bars("5m"), day, "5m", cutoff, "sina_sh000300", scheduled),
            "flow": pool.submit(_flow, code, day, cutoff, scheduled),
            "name": pool.submit(security_name, code),
        }
        inputs = {key: job.result() for key, job in pending.items()}
    return {"code": code, "date": day, "calendar_source": "sina_shanghai_index_observed_sessions",
            "sessions": sessions, "previous_session": previous_session(day, sessions),
            "text_cutoff": boundary(day, CLOSE).isoformat(), "freeze_at": freeze_at.isoformat(),
            "collection": "scheduled" if scheduled else "manual", **inputs}
