"""Point-in-time daily inputs and append-only market observations."""
from contextlib import closing
from datetime import timedelta
import json
from concurrent.futures import ThreadPoolExecutor

from app.providers import intel, live, market_bars

from . import store
from .align import boundary, timestamp
from .extract import collect_events
from .market import security_name

CONTEXT = 250
WARMUP = 68
FIELDS = ("open", "high", "low", "close", "volume")


def observe(code: str) -> dict:
    value, stale = market_bars.load(code, "1d")
    if stale:
        raise ValueError("日线来源暂不可用，缓存已过期")
    with closing(store.db()) as conn, conn:
        observed = store.utc(market_bars.clock())
        conn.executemany("""
            INSERT INTO forecast_bars (code, bar_end, source, seen_at, payload)
            SELECT ?, ?, ?, ?, ? WHERE ? IS NOT (
                SELECT payload FROM forecast_bars WHERE code = ? AND bar_end = ? AND source = ?
                ORDER BY seen_at DESC, rowid DESC LIMIT 1
            )
        """, [(code, end, source, observed, payload, payload, code, end, source)
              for end, source, payload in (
                  (row["bar_end"], value["source"], store.encode({key: row[key] for key in FIELDS}))
                  for row in value["rows"] if row["is_closed"] and row.get("observed_at") == value["fetched_at"]
              )])
    return value


def _archived(code: str, end) -> dict:
    with closing(store.db()) as conn:
        rows = conn.execute("""
            SELECT bar_end, source, seen_at, payload FROM forecast_bars
            WHERE code = ? AND seen_at <= ? AND bar_end <= ?
            ORDER BY seen_at, rowid
        """, (code, store.utc(end), end.isoformat())).fetchall()
    series = {}
    for row in rows:
        series.setdefault(row["source"], {})[row["bar_end"]] = {
            **json.loads(row["payload"]), "bar_end": row["bar_end"],
            "trade_date": row["bar_end"][:10], "seen_at": row["seen_at"],
        }
    return series


def build(code: str, requested, mode: str) -> dict:
    if requested:
        saved = read_input(code, requested, mode)
        if saved:
            return saved
    now = market_bars.clock()
    if requested and requested > now:
        raise ValueError("预测锚点不能晚于当前时间")
    if not live._exchange(code):
        raise ValueError("无法识别股票市场")
    name = security_name(code)
    sessions = market_bars.trading_dates()
    live_data = None
    if requested is None:
        with ThreadPoolExecutor(max_workers=2) as pool:
            news = pool.submit(intel.fetch, code, 20)
            live_data = observe(code)
            news.result()
    elif mode == "reconstructed":
        live_data = observe(code)
    end = requested or market_bars.clock()
    inputs = build_input(code, name, end, mode, sessions, live_data)
    with closing(store.db()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO forecast_inputs VALUES (?, ?, ?, ?, ?)",
                     (code, store.utc(end), mode, inputs["input_hash"], store.encode(inputs)))
    return read_input(code, end, mode)


def read_input(code: str, end, mode: str) -> dict | None:
    with closing(store.db()) as conn:
        row = conn.execute("""
            SELECT payload FROM forecast_inputs WHERE code = ? AND anchor_ts = ? AND mode = ?
        """, (code, store.utc(end), mode)).fetchone()
    return json.loads(row["payload"]) if row else None


def build_input(code: str, name: str, end, mode: str, sessions: list[str], live_data=None) -> dict:
    days = [day for day in sessions if boundary(day) <= end]
    expected = days[-CONTEXT:]
    if mode == "reconstructed":
        source = live_data["source"]
        rows = {row["trade_date"]: {**{key: row[key] for key in FIELDS}, "bar_end": row["bar_end"],
                                    "trade_date": row["trade_date"], "seen_at": row.get("observed_at", live_data["fetched_at"])}
                for row in live_data["rows"] if row["is_closed"] and timestamp(row["bar_end"]) <= end}
    else:
        series = _archived(code, end)
        source, values = max(series.items(), default=("", {}), key=lambda item: (
            sum(boundary(day).isoformat() in item[1] for day in expected),
            item[0] == "sina",
        ))
        rows = {row["trade_date"]: row for row in values.values()}
    missing = [day for day in expected if day not in rows]
    if missing or len(expected) < CONTEXT:
        raise ValueError(f"冻结日线不足：需要 {CONTEXT} 根，缺 {CONTEXT - len(expected) + len(missing)} 根"
                         + (f"（{missing[0]} 至 {missing[-1]}）" if missing else ""))
    start = len(days) - CONTEXT
    while start > max(0, len(days) - CONTEXT - WARMUP) and days[start - 1] in rows:
        start -= 1
    bars = [rows[day] for day in days[start:]]
    versions = store.versions(code, end)
    texts = collect_events(code, name, end.date().isoformat(), days, versions, end,
                           forecast_since=end - timedelta(days=14))
    inputs = {"code": code, "name": name or code, "anchor_ts": end.isoformat(), "mode": mode,
              "interval": "1d", "history": CONTEXT, "adjustment": "none", "source": source,
              "bar_end": bars[-1]["bar_end"], "anchor_close": bars[-1]["close"], "bars": bars,
              "events": texts["events"], "excluded": texts["candidates"],
              "max_text_available_at": max((item["available_at"] for item in texts["events"]), default=None)}
    return {**inputs, "input_hash": store.digest(inputs)}
