"""Independent immutable historical research datasets (not real-time snapshots)."""
import math
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from app.providers import intel, market_bars, bar_sources
from . import store
from .align import boundary, timestamp

DB_PATH = None
FIELDS = ("open", "high", "low", "close", "volume")


def db():
    path = DB_PATH or Path(intel.DB_PATH).with_name("marketlens_history.db")
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY, status TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS replay_inputs(id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS replay_predictions(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS replay_outcomes(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS replay_failures(id TEXT PRIMARY KEY, batch_id TEXT NOT NULL, reason TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS path_cache(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS event_cache(id TEXT PRIMARY KEY, payload TEXT NOT NULL);
    """)
    if "updated_at" not in {r[1] for r in conn.execute("PRAGMA table_info(batches)")}:
        try:
            conn.execute("ALTER TABLE batches ADD COLUMN updated_at TEXT")
            conn.execute("UPDATE batches SET updated_at=? WHERE updated_at IS NULL",(store.utc(market_bars.clock()),))
            conn.commit()
        except sqlite3.OperationalError as exc:
            if "duplicate column" not in str(exc).lower():
                raise
    return conn


def day(value):
    return date.fromisoformat(value).isoformat()


def normalize(data):
    codes = sorted(set(data["codes"]))
    if not codes or any(not re.fullmatch(r"\d{6}", c) for c in codes):
        raise ValueError("Invalid stock pool")
    start, end = day(data["start"]), day(data["end"])
    if start > end:
        raise ValueError("Invalid date range")
    sessions = sorted(set(day(d) for d in data["sessions"]))
    if not sessions:
        raise ValueError("Verified trading calendar required")
    bars = {}
    for code, rows in data["bars"].items():
        if code not in codes and code != "benchmark":
            raise ValueError("Unknown stock in bars")
        indexed = {}
        for raw in rows:
            d = day(raw["trade_date"])
            values = {k: float(raw[k]) for k in FIELDS}
            if d not in sessions or not all(math.isfinite(v) for v in values.values()):
                raise ValueError("Invalid bar date or value")
            o, h, l, c, v = (values[k] for k in FIELDS)
            if not 0 < l <= min(o, c) <= max(o, c) <= h or v < 0:
                raise ValueError("Invalid OHLCV")
            if raw.get("adjustment") != "none" or not raw.get("source") or not raw.get("seen_at"):
                raise ValueError("Unadjusted data with provenance required")
            if timestamp(raw["seen_at"]) < boundary(d):
                raise ValueError("Bar observed before close")
            row = {**values, "trade_date": d, "bar_end": boundary(d).isoformat(),
                   "source": raw["source"], "seen_at": timestamp(raw["seen_at"]).isoformat(),
                   "adjustment": "none", "amount": raw.get("amount"), "turnover": raw.get("turnover"),
                   "corporate_action": raw.get("corporate_action", "unknown"),
                   "corporate_action_source": raw.get("corporate_action_source")}
            if "upper" in raw or "lower" in raw:
                upper, lower = float(raw["upper"]), float(raw["lower"])
                if not (math.isfinite(upper) and 0 < lower <= l <= h <= upper and lower < upper
                        and raw.get("limit_source")):
                    raise ValueError("Invalid daily limits or missing source")
                row.update(upper=upper, lower=lower, limit_source=str(raw["limit_source"]))
            if "suspended" in raw:
                if type(raw["suspended"]) is not bool or (raw["suspended"] and v != 0):
                    raise ValueError("Invalid suspension status or volume")
                row["suspended"] = raw["suspended"]
            if not v and not row.get("suspended"):
                row["volume_conflict"] = True
            if "lot_size" in raw:
                if type(raw["lot_size"]) is not int or not 0 < raw["lot_size"] <= 100000:
                    raise ValueError("Invalid trading unit")
                row["lot_size"] = raw["lot_size"]
            if "fees" in raw:
                fees = raw["fees"]
                keys = {"commission", "transfer", "tax", "minimum"}
                if not isinstance(fees, dict) or set(fees) != keys or not raw.get("fee_source"):
                    raise ValueError("Complete daily fees and source required")
                if not all(0 <= float(fees[k]) <= (10000 if k == "minimum" else .1) for k in keys):
                    raise ValueError("Invalid fee rate")
                row.update(fees={k:float(fees[k]) for k in keys}, fee_source=str(raw["fee_source"]))
            if row["corporate_action"] not in ("yes", "no", "unknown") or (row["corporate_action"] != "unknown" and not row["corporate_action_source"]):
                raise ValueError("Corporate action status requires source")
            if d in indexed and indexed[d] != row:
                raise ValueError("Conflicting bars for " + code + " " + d)
            indexed[d] = row
        bars[code] = [indexed[d] for d in sorted(indexed)]
    texts = {}
    for raw in data.get("texts", []):
        if raw["code"] not in codes:
            raise ValueError("Unknown text stock")
        if not raw.get("url") or urlsplit(raw["url"]).scheme not in ("https", "http"):
            raise ValueError("Source URL required")
        body = str(raw["clean_content"])
        text = {k: raw[k] for k in ("code", "title", "source", "url", "body_kind", "published_at",
                                     "seen_at", "time_precision", "version_effective_at")}
        text.update(clean_content=body, verified_original=raw.get("verified_original") is True,
                    verification=raw.get("verification", ""), body_hash=store.digest(body))
        for k in ("published_at", "seen_at", "version_effective_at"):
            text[k] = timestamp(text[k]).isoformat()
        if raw.get("reconstructed_available_at"):
            if text["verified_original"] or text["source"] not in ("eastmoney_news", "cninfo_announcement") or text["body_kind"] != "body" or not text["verification"]:
                raise ValueError("Reconstruction must be separately labelled publisher body")
            inferred = timestamp(raw["reconstructed_available_at"])
            if not timestamp(text["published_at"]) <= inferred <= timestamp(text["seen_at"]):
                raise ValueError("Invalid reconstructed availability")
            text["reconstructed_available_at"] = inferred.isoformat()
        identity = store.digest([text["code"], text["url"]])
        version = store.digest([identity, text["body_hash"], text["title"], text["source"], text["body_kind"], text["version_effective_at"]])
        text.update(intel_id=identity, version_id=version)
        if version not in texts or text["seen_at"] < texts[version]["seen_at"]:
            texts[version] = text
    return {"codes": codes, "start": start, "end": end, "sessions": sessions, "bars": bars,
            "texts": sorted(texts.values(), key=lambda x: x["version_id"]),
            "names": {c: str(data.get("names", {}).get(c, c)) for c in codes},
            "calendar_source": data.get("calendar_source", "user_import"),
            "collection_errors": data.get("collection_errors", [])}


def coverage(data):
    days = [d for d in data["sessions"] if data["start"] <= d <= data["end"]]
    result = {}
    for code in [*data["codes"], "benchmark"]:
        rows = {r["trade_date"]: r for r in data["bars"].get(code, [])}
        texts = [t for t in data["texts"] if t["code"] == code]
        result[code] = {"bars": len(rows), "first": min(rows, default=None), "last": max(rows, default=None),
                        "missing_dates": [d for d in days if d not in rows],
                        "amount_missing": sum(r["amount"] is None for r in rows.values()),
                        "turnover_missing": sum(r["turnover"] is None for r in rows.values()),
                        "corporate_action_unknown": sum(r["corporate_action"] == "unknown" for r in rows.values()),
                        "texts": len(texts), "verified_texts": sum(t["verified_original"] for t in texts),
                        "reconstructed_news": sum(bool(t.get("reconstructed_available_at")) for t in texts),
                        "sources": dict(Counter(t["source"] for t in texts))}
    return result


def save(data):
    value = normalize(data)
    key = store.digest(value)[:32]
    with closing(db()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO datasets VALUES (?, ?)", (key, store.encode(value)))
    return {"id": key, "coverage": coverage(value), "errors": value["collection_errors"]}


def read(key):
    import json
    with closing(db()) as conn:
        row = conn.execute("SELECT payload FROM datasets WHERE id=?", (key,)).fetchone()
    return json.loads(row["payload"]) if row else None


def list_datasets():
    import json
    with closing(db()) as conn:
        rows = conn.execute("SELECT * FROM datasets ORDER BY rowid DESC").fetchall()
    return [{"id": r["id"], "codes": d["codes"], "start": d["start"], "end": d["end"],
             "coverage": coverage(d)} for r in rows for d in [json.loads(r["payload"])]]
