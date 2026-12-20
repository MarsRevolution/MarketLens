"""Append-only SQLite inputs and report lookup."""
import hashlib
import json
from contextlib import closing
from datetime import timezone

from app.providers import intel


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(encode(value).encode("utf-8")).hexdigest()


def utc(stamp) -> str:
    return stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")


def db():
    conn = intel._db()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS market_snapshots (
            id TEXT PRIMARY KEY, code TEXT NOT NULL, session TEXT NOT NULL,
            seen_at TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS market_snapshot_session
            ON market_snapshots (code, session, seen_at);
        CREATE TABLE IF NOT EXISTS analysis_reports (
            id TEXT PRIMARY KEY, code TEXT NOT NULL, session TEXT NOT NULL, mode TEXT NOT NULL,
            as_of TEXT NOT NULL, input_hash TEXT NOT NULL, rule_version TEXT NOT NULL,
            snapshot_id TEXT NOT NULL REFERENCES market_snapshots(id),
            generated_at TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS report_session
            ON analysis_reports (code, session, mode, generated_at);
        CREATE UNIQUE INDEX IF NOT EXISTS report_frozen_session
            ON analysis_reports (code, session) WHERE mode = 'frozen';
        CREATE TABLE IF NOT EXISTS event_features (
            report_id TEXT NOT NULL REFERENCES analysis_reports(id), cluster_id TEXT NOT NULL,
            version_id INTEGER NOT NULL REFERENCES intel_versions(id), code TEXT NOT NULL,
            available_at TEXT NOT NULL, session TEXT NOT NULL, score REAL NOT NULL,
            weight REAL NOT NULL, quote TEXT NOT NULL, extractor_version TEXT NOT NULL,
            PRIMARY KEY (report_id, cluster_id)
        );
        CREATE INDEX IF NOT EXISTS event_security_session
            ON event_features (code, session, available_at);
        CREATE TABLE IF NOT EXISTS analysis_jobs (
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, code TEXT NOT NULL, session TEXT NOT NULL,
            status TEXT NOT NULL, updated_at TEXT NOT NULL, result TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS active_analysis_job
            ON analysis_jobs (kind, code, session) WHERE status = 'running';
        CREATE TABLE IF NOT EXISTS forecast_bars (
            code TEXT NOT NULL, bar_end TEXT NOT NULL, source TEXT NOT NULL,
            seen_at TEXT NOT NULL, payload TEXT NOT NULL,
            UNIQUE (code, bar_end, source, seen_at)
        );
        CREATE INDEX IF NOT EXISTS forecast_bar_cutoff
            ON forecast_bars (code, seen_at, bar_end);
        CREATE INDEX IF NOT EXISTS forecast_bar_revisions
            ON forecast_bars (code, bar_end, source, seen_at DESC);
        CREATE TABLE IF NOT EXISTS forecast_inputs (
            code TEXT NOT NULL, anchor_ts TEXT NOT NULL, mode TEXT NOT NULL,
            input_hash TEXT NOT NULL UNIQUE, payload TEXT NOT NULL,
            PRIMARY KEY (code, anchor_ts, mode)
        );
        CREATE TABLE IF NOT EXISTS forecast_runs (
            id TEXT PRIMARY KEY, input_hash TEXT NOT NULL, path_hash TEXT NOT NULL,
            payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS forecast_evidence (
            forecast_id TEXT NOT NULL REFERENCES forecast_runs(id),
            ref TEXT NOT NULL, version_id INTEGER NOT NULL REFERENCES intel_versions(id),
            PRIMARY KEY (forecast_id, ref)
        );
        CREATE TABLE IF NOT EXISTS forecast_outcomes (
            forecast_id TEXT PRIMARY KEY REFERENCES forecast_runs(id),
            target_ts TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS forecast_experiments (
            id TEXT PRIMARY KEY, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS forecast_debates (
            forecast_id TEXT NOT NULL, version TEXT NOT NULL, payload TEXT NOT NULL,
            PRIMARY KEY (forecast_id, version)
        );
    """)
    return conn


def versions(code: str, visible_at) -> list[dict]:
    with closing(intel._db()) as conn:
        rows = conn.execute("""
            SELECT v.id AS version_id, v.intel_id, v.title, v.source, v.url, v.body_kind,
                   v.published_at, v.seen_at, v.time_precision, v.clean_content
            FROM intel_versions v JOIN stock_intel i ON i.id = v.intel_id
            WHERE i.stock_code = ? AND v.seen_at <= ?
            UNION ALL
            SELECT NULL, i.id, i.title, i.source, i.url, i.body_kind,
                   i.published_at, i.fetched_at, 'legacy', i.clean_content
            FROM stock_intel i
            WHERE i.stock_code = ? AND i.fetched_at <= ? AND NOT EXISTS (
                SELECT 1 FROM intel_versions v WHERE v.intel_id = i.id
            )
            ORDER BY seen_at, intel_id, version_id
        """, (code, utc(visible_at), code, visible_at.strftime("%Y-%m-%d %H:%M:%S"))).fetchall()
        return [dict(row) for row in rows]


def version(version_id: int) -> dict | None:
    with closing(intel._db()) as conn:
        row = conn.execute("SELECT * FROM intel_versions WHERE id = ?", (version_id,)).fetchone()
        return dict(row) if row else None


def save_snapshot(snapshot: dict, seen_at) -> dict:
    snapshot_id = digest(snapshot)
    with closing(db()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO market_snapshots VALUES (?, ?, ?, ?, ?)",
                     (snapshot_id, snapshot["code"], snapshot["date"], utc(seen_at), encode(snapshot)))
    return {**snapshot, "snapshot_id": snapshot_id}


def snapshot(snapshot_id: str) -> dict | None:
    with closing(db()) as conn:
        row = conn.execute("SELECT payload FROM market_snapshots WHERE id = ?", (snapshot_id,)).fetchone()
    return {**json.loads(row["payload"]), "snapshot_id": snapshot_id} if row else None


def evidence(report_id: str, ref: str) -> dict | None:
    report = report_by_id(report_id)
    if not report:
        return None
    if ref == "M1":
        saved = snapshot(report["snapshot_id"])
        if saved:
            from .fusion import market_facts
            return {"id": "M1", "type": "market_snapshot",
                    "market": market_facts(saved), "sources": report["sources"]}
        return None
    event = next((item for item in report["events"] if item["ref"] == ref), None)
    if not event:
        return None
    stored_version = version(event["version_id"])
    if not stored_version:
        return None
    return {"id": ref, **event, "version": {
        "id": stored_version["id"], "revision": stored_version["revision"], "seen_at": stored_version["seen_at"],
        "published_at": stored_version["published_at"], "time_precision": stored_version["time_precision"],
        "title": stored_version["title"], "source": stored_version["source"], "url": stored_version["url"],
        "body_kind": stored_version["body_kind"], "body_hash": stored_version["body_hash"],
        "raw_content": stored_version["raw_content"], "clean_content": stored_version["clean_content"],
    }}


def snapshots_to_freeze(now) -> list[dict]:
    with closing(db()) as conn:
        rows = conn.execute("""
            SELECT m.* FROM market_snapshots m
            WHERE NOT EXISTS (
                SELECT 1 FROM analysis_reports r WHERE r.code = m.code AND r.session = m.session
                AND r.mode = 'frozen'
            ) AND json_extract(m.payload, '$.collection') = 'scheduled'
            ORDER BY m.seen_at DESC, m.id
        """).fetchall()
    # Leave unfinished sessions available to the scheduler after a restart.
    selected = {}
    for row in rows:
        value = json.loads(row["payload"])
        if value["freeze_at"] <= now.isoformat():
            key = (row["code"], row["session"])
            selected.setdefault(key, {**value, "snapshot_id": row["id"]})
    return list(selected.values())


def save_report(report: dict, generated_at) -> dict:
    with closing(db()) as conn, conn:
        cursor = conn.execute("""
            INSERT OR IGNORE INTO analysis_reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (report["id"], report["code"], report["date"], report["mode"], report["as_of"],
              report["input_hash"], report["rule_version"], report["snapshot_id"],
              utc(generated_at), encode(report)))
        if cursor.rowcount:
            conn.executemany("INSERT INTO event_features VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", [
                (report["id"], event["ref"], event["version_id"], report["code"],
                 event["available_at"], report["date"], event["sentiment"], event["weight"],
                 event["quote"], report["rule_version"]) for event in report["events"]
            ])
        if report["mode"] == "frozen":
            row = conn.execute("""
                SELECT payload FROM analysis_reports WHERE code = ? AND session = ? AND mode = 'frozen'
            """, (report["code"], report["date"])).fetchone()
        else:
            row = conn.execute("SELECT payload FROM analysis_reports WHERE id = ?", (report["id"],)).fetchone()
        return json.loads(row["payload"])


def read_report(code: str, day: str | None = None) -> tuple[dict | None, list[str]]:
    with closing(db()) as conn:
        rows = conn.execute("""
            SELECT DISTINCT session FROM analysis_reports WHERE code = ? ORDER BY session DESC
        """, (code,)).fetchall()
        row = conn.execute("""
            SELECT payload FROM analysis_reports WHERE code = ? AND (? IS NULL OR session = ?)
            ORDER BY (mode = 'frozen') DESC, session DESC, generated_at DESC LIMIT 1
        """, (code, day, day)).fetchone()
    return (json.loads(row["payload"]) if row else None), [item["session"] for item in rows]


def report_by_id(report_id: str) -> dict | None:
    with closing(db()) as conn:
        row = conn.execute("SELECT payload FROM analysis_reports WHERE id = ?", (report_id,)).fetchone()
    return json.loads(row["payload"]) if row else None
