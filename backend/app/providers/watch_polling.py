"""Synchronize browser watchlists and refresh the union of their stock codes."""
from contextlib import closing
from datetime import datetime
import logging
import os
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from app.providers import intel


logger = logging.getLogger("uvicorn.error")
_poll_lock = threading.Lock()


def interval_seconds() -> int:
    return max(1, int(os.getenv("INTEL_WATCH_REFRESH_SECONDS", "300")))


def _db():
    conn = sqlite3.connect(intel.DB_PATH)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS intel_watch_subscriptions (
            client_id TEXT NOT NULL, code TEXT NOT NULL, PRIMARY KEY (client_id, code)
        );
        CREATE TABLE IF NOT EXISTS intel_watch_runs (
            code TEXT PRIMARY KEY, last_run TEXT NOT NULL, last_success TEXT, error TEXT
        );
    """)
    return conn


def replace_watchlist(client_id: str, codes: list[str]) -> dict:
    with closing(_db()) as conn, conn:
        conn.execute("DELETE FROM intel_watch_subscriptions WHERE client_id = ?", (client_id,))
        conn.executemany("INSERT INTO intel_watch_subscriptions (client_id, code) VALUES (?, ?)",
                         [(client_id, code) for code in dict.fromkeys(codes)])
    return watch_status(client_id)


def watch_status(client_id: str) -> dict:
    with closing(_db()) as conn:
        rows = conn.execute("""SELECT watch.code, runs.last_run, runs.last_success, runs.error
            FROM intel_watch_subscriptions AS watch LEFT JOIN intel_watch_runs AS runs USING (code)
            WHERE watch.client_id = ? ORDER BY watch.code""", (client_id,)).fetchall()
    return {
        "interval_seconds": interval_seconds(),
        "stocks": [{"code": code, "last_run": ran, "last_success": success, "error": error}
                   for code, ran, success, error in rows],
    }


def _refresh_stock(code: str) -> None:
    errors = []
    fetched = 0
    try:
        result = intel.fetch(code, 12)
        errors = result["errors"]
        fetched = result["fetched"]
    except Exception as exc:
        errors = [type(exc).__name__]
    now = datetime.now(intel.CHINA_TIME).isoformat(timespec="seconds")
    error = "；".join(errors) if errors and not fetched else None
    with closing(_db()) as conn, conn:
        conn.execute("""INSERT INTO intel_watch_runs (code, last_run, last_success, error) VALUES (?, ?, ?, ?)
            ON CONFLICT(code) DO UPDATE SET last_run = excluded.last_run,
                last_success = COALESCE(excluded.last_success, intel_watch_runs.last_success),
                error = excluded.error""", (code, now, now if error is None else None, error))
    logger.info("自选资讯轮询 %s，抓取 %d 条%s", code, fetched, f" · {error}" if error else "")


def subscribed_codes() -> list[str]:
    with closing(_db()) as conn:
        return [row[0] for row in conn.execute("SELECT DISTINCT code FROM intel_watch_subscriptions ORDER BY code")]


def refresh_watchlists() -> None:
    if not _poll_lock.acquire(blocking=False):
        return
    try:
        codes = subscribed_codes()
        logger.info("自选资讯轮询开始，共 %d 只股票", len(codes))
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(_refresh_stock, codes))
        logger.info("自选资讯轮询结束，共处理 %d 只股票", len(codes))
    finally:
        _poll_lock.release()


def watch_refresh_loop() -> None:
    interval = interval_seconds()
    while True:
        start = time.monotonic()
        try:
            refresh_watchlists()
        except Exception:
            logger.exception("自选资讯轮询失败")
        time.sleep(max(1, interval - (time.monotonic() - start)))
