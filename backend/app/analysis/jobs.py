"""Report jobs and the watchlist's scheduled close capture."""
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import time as clock_time, timedelta
from uuid import uuid4

from app.providers import intel, market_bars, watch_polling

from . import anchor, fusion, market, store
from .align import FREEZE, boundary

log = logging.getLogger(__name__)


def claim(kind: str, code: str, day: str) -> tuple[dict, bool]:
    now = market_bars.clock()
    with closing(store.db()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            UPDATE analysis_jobs SET status = 'failed', result = ?
            WHERE kind = ? AND code = ? AND session = ? AND status = 'running' AND updated_at < ?
        """, (store.encode({"error": "任务已超时，可重新提交"}), kind, code, day,
              store.utc(now - timedelta(minutes=12 if kind == "forecast" else 5))))
        existing = conn.execute("""
            SELECT * FROM analysis_jobs WHERE kind = ? AND code = ? AND session = ?
            AND (status = 'running' OR (status IN ('completed', 'ready') AND updated_at >= ?))
            ORDER BY updated_at DESC LIMIT 1
        """, (kind, code, day, store.utc(now - timedelta(minutes=2)))).fetchone()
        if existing:
            return _result(existing), False
        job = {"id": uuid4().hex, "kind": kind, "code": code, "session": day, "status": "running"}
        conn.execute("INSERT INTO analysis_jobs VALUES (?, ?, ?, ?, 'running', ?, NULL)",
                     (job["id"], kind, code, day, store.utc(now)))
        return job, True


def _result(row) -> dict:
    job = {key: row[key] for key in ("id", "kind", "code", "session", "status")}
    return {**job, **(json.loads(row["result"]) if row["result"] else {})}


def get(job_id: str) -> dict | None:
    with closing(store.db()) as conn:
        row = conn.execute("SELECT * FROM analysis_jobs WHERE id = ?", (job_id,)).fetchone()
    return _result(row) if row else None


def _finish(job: dict, result: dict, status: str = "completed") -> None:
    with closing(store.db()) as conn, conn:
        conn.execute("""
            UPDATE analysis_jobs SET status = ?, result = ?, updated_at = ? WHERE id = ? AND status = 'running'
        """, (status, store.encode(result), store.utc(market_bars.clock()), job["id"]))


def run(job: dict, sessions: list[str]) -> None:
    code, day = job["code"], job["session"]
    scheduled = job["kind"] == "collect"
    try:
        with ThreadPoolExecutor(max_workers=2) as pool:
            collecting = pool.submit(intel.fetch, code) if not scheduled else None
            inputs = market.capture(code, day, sessions, scheduled=scheduled)
            if scheduled:
                try:
                    anchor.observe(code)
                except (ValueError, market_bars.Unavailable):
                    log.info("Prediction bar archive unavailable for %s", code)
            if collecting:
                result = collecting.result()
                inputs["intel_collection"] = {key: result[key] for key in ("fetched", "inserted", "errors")}
        now = market_bars.clock()
        if scheduled and now > boundary(day, FREEZE):
            _finish(job, {"error": "采集于冻结截止后完成"}, "failed")
            return
        snapshot = store.save_snapshot(inputs, now)
        if scheduled:
            _finish(job, {"snapshot_id": snapshot["snapshot_id"]})
        else:
            report = fusion.publish(snapshot, "reconstructed", now)
            _finish(job, {"report_id": report["id"]})
    except Exception:
        log.exception("analysis job failed code=%s session=%s kind=%s", code, day, job["kind"])
        _finish(job, {"error": "采集或研判失败，可重新提交"}, "failed")


def _collect_stock(code: str, day: str, sessions: list[str]) -> None:
    now = market_bars.clock()
    if now >= boundary(day, clock_time(15, 28)):
        return
    with closing(store.db()) as conn:
        snapshot = conn.execute("""
            SELECT 1 FROM market_snapshots
            WHERE code = ? AND session = ? AND json_extract(payload, '$.collection') = 'scheduled'
              AND seen_at >= ? AND json_extract(payload, '$.stock.status') = 'ok'
            LIMIT 1
        """, (code, day, store.utc(now - timedelta(minutes=2)))).fetchone()
    if snapshot is None:
        job, started = claim("collect", code, day)
        if started:
            run(job, sessions)


def scheduled_cycle() -> None:
    now = market_bars.clock()
    for snapshot in store.snapshots_to_freeze(now):
        fusion.publish(snapshot, "frozen", now)
    if not clock_time(15, 1) <= now.time() < clock_time(15, 28):
        return
    codes = watch_polling.subscribed_codes()
    if not codes:
        return
    sessions = market_bars.trading_dates()
    day = now.date().isoformat()
    if day not in sessions:
        return
    with ThreadPoolExecutor(max_workers=5) as pool:
        list(pool.map(lambda code: _collect_stock(code, day, sessions), codes))


def refresh_loop() -> None:
    while True:
        try:
            scheduled_cycle()
        except Exception:
            log.exception("scheduled analysis failed")
        time.sleep(30)
