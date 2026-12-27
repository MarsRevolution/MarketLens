"""Historical-only point-in-time replay; immutable predictions precede outcome reads."""
import json
import threading
from contextlib import closing
from datetime import timedelta
from . import history_store as hs, store, kit_adapter, signals, forecast
from app.providers import market_bars
from .align import timestamp, boundary, FREEZE
from .extract import collect_events

HORIZONS = (1, 3, 5, 20)
LOCK = threading.Lock()


def inputs(dataset, code, day, lookback=14, device=None, use_llm=False, reconstructed_news=False, event_mode=None, event_extractor=None, allow_mixed=False, allow_observed=False):
    device = device or kit_adapter.default_device()
    end = boundary(day, FREEZE)
    days = [d for d in dataset["sessions"] if d <= day]
    expected = days[-250:]
    by_day = {r["trade_date"]: r for r in dataset["bars"].get(code, []) if r["trade_date"] <= day}
    if len(expected) != 250 or any(d not in by_day for d in expected):
        raise ValueError("Insufficient 250 closed trading-session bars")
    start = len(days) - 250
    while start > max(0, len(days) - 318) and days[start-1] in by_day:
        start -= 1
    bars = [by_day[d] for d in days[start:]]
    if not allow_mixed and len({r["source"] for r in bars}) != 1:
        raise ValueError("Mixed bar sources")
    eligible, excluded = {}, []
    for version in dataset["texts"]:
        if version["code"] != code:
            continue
        published, effective = timestamp(version["published_at"]), timestamp(version["version_effective_at"])
        reconstructed = reconstructed_news and bool(version.get("reconstructed_available_at"))
        available = timestamp(version["reconstructed_available_at"]) if reconstructed else max(published, effective)
        if version["time_precision"] == "date":
            available = max(available, published.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1))
        if available > end or available < end - timedelta(days=lookback):
            continue
        observed = (allow_observed and version["verification"].startswith("Archived search result;")
                    and published <= timestamp(version["seen_at"]) <= end
                    and timestamp(version["seen_at"]) - published <= timedelta(hours=72))
        if ((not version["verified_original"] and not reconstructed and not observed) or not version["verification"] or
                version["time_precision"] not in ("date", "minute", "second") or
                timestamp(version["seen_at"]) < max(published, effective)):
            excluded.append({"version_id": version["version_id"], "reason": "unverified_original_version"})
            continue
        # Separate historical availability field; actual observed timestamp retained.
        previous = eligible.get(version["intel_id"])
        if previous is None or effective > timestamp(previous["version_effective_at"]):
            eligible[version["intel_id"]] = {**version, "historical_available_at": available.isoformat()}
    from .llm_extract import extract as fallback, extract_cached
    extractor=None
    if event_mode=='v43_rules':
        from .extract_v43 import extract_version as extractor
    elif event_mode=='v43_cached':
        from .llm_v43 import preferred_cached as extractor
    if event_extractor is not None: extractor=event_extractor
    texts = collect_events(code, dataset["names"].get(code, code), day, days, list(eligible.values()),
                           end, forecast_since=end-timedelta(days=lookback), historical=True,
                           fallback=extract_cached if use_llm=="cached" else fallback if use_llm else None,
                           extractor=extractor)
    events = [signals.enrich(e, end.isoformat()) for e in texts["events"]]
    result = {"code": code, "name": dataset["names"].get(code, code), "anchor_ts": end.isoformat(), "mode": "historical_replay",
              "interval": "1d", "history": 250, "adjustment": "none", "source": bars[-1]["source"],
              "bar_end": bars[-1]["bar_end"], "anchor_close": bars[-1]["close"], "bars": bars, "events": events,
              "excluded": excluded + texts["candidates"], "versions": list(eligible.values()), "device": device}
    return {**result, "input_hash": store.digest(result)}


def outcome(dataset, value, horizon):
    sessions = dataset["sessions"]
    i = sessions.index(value["bar_end"][:10])
    if i+horizon >= len(sessions):
        return {"reason": "target_session_unavailable"}
    window = sessions[i:i+horizon+1]
    lookup = {r["trade_date"]: r for r in dataset["bars"].get(value["code"], [])}
    rows = [lookup.get(d) for d in window]
    target = boundary(window[-1]).isoformat()
    if any(r is None for r in rows):
        return {"target_ts": target, "reason": "missing_or_suspended_bar"}
    if any(r["source"] != value["source"] or r["corporate_action"] != "no" for r in rows):
        return {"target_ts": target, "reason": "corporate_action_or_source_unverified"}
    if rows[0]["close"] != value["anchor_close"] or any(abs(b["open"]/a["close"]-1) > .301 for a,b in zip(rows,rows[1:])):
        return {"target_ts": target, "reason": "price_discontinuity"}
    ret = rows[-1]["close"]/rows[0]["close"]-1
    return {"target_ts": target, "actual_return": ret, "label": int(ret>0), "actual_closes": [r["close"] for r in rows]}


def get_row(table, key):
    with closing(hs.db()) as conn:
        row = conn.execute(f"SELECT payload FROM {table} WHERE id=?", (key,)).fetchone()
    return json.loads(row["payload"]) if row else None


def put(table, key, value):
    with closing(hs.db()) as conn, conn:
        conn.execute(f"INSERT OR IGNORE INTO {table} VALUES (?,?)", (key, store.encode(value)))


def create(config):
    dataset = hs.read(config["dataset_id"])
    if dataset is None:
        raise ValueError("Dataset not found")
    days = [d for d in dataset["sessions"] if dataset["start"] <= d <= dataset["end"]][::config["stride"]]
    if config.get("anchor_dates"):
        requested = set(config["anchor_dates"])
        valid = {d for d in dataset["sessions"] if dataset["start"] <= d <= dataset["end"]}
        if not requested <= valid:
            raise ValueError("Anchor dates outside dataset coverage")
        days = sorted(requested)
    if config.get("limit_per_stock"):
        days = days[:config["limit_per_stock"]]
    selected = config.get("codes") or dataset["codes"]
    if not set(selected) <= set(dataset["codes"]) or not days:
        raise ValueError("Invalid stock selection or empty anchor dates")
    tasks = [[c,d] for c in sorted(set(selected)) for d in days]
    if config.get("anchor_pairs"):
        requested = {(c,d) for c,d in config["anchor_pairs"]}
        valid_days = {d for d in dataset["sessions"] if dataset["start"] <= d <= dataset["end"]}
        if not requested or any(c not in selected or d not in valid_days for c,d in requested):
            raise ValueError("Anchor pair outside dataset coverage")
        tasks = [list(pair) for pair in sorted(requested)]
    config = {**config, "device": config.get("device") or kit_adapter.default_device(), "tasks": tasks}
    key = store.digest(config)[:32]
    with closing(hs.db()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO batches(id,status,payload,updated_at) VALUES (?, 'paused', ?, ?)", (key,store.encode(config),store.utc(market_bars.clock())))
    return key


def status(key):
    with closing(hs.db()) as conn:
        row = conn.execute("SELECT * FROM batches WHERE id=?", (key,)).fetchone()
        if not row:
            return None
        cfg = json.loads(row["payload"])
        done = conn.execute("SELECT count(*) FROM replay_inputs i JOIN replay_predictions p ON p.id=i.id JOIN replay_outcomes o ON o.id=i.id WHERE i.batch_id=?", (key,)).fetchone()[0]
        failed = [dict(r) for r in conn.execute("SELECT id,reason FROM replay_failures WHERE batch_id=?", (key,))]
    return {"id": key, "status": row["status"], "config": cfg, "total": len(cfg["tasks"]), "completed": done, "failures": failed}


def set_status(key, state):
    with closing(hs.db()) as conn, conn:
        conn.execute("UPDATE batches SET status=?,updated_at=? WHERE id=?", (state,store.utc(market_bars.clock()),key))


def archived_path(model_input, seed):
    """Reuse a real frozen KiT path only after exact equality of every model feature.
    KiT receives no anchor time beyond the last observed bar datetime; the worker
    uses anchor_ts only in the separate controlled-path experiment.
    """
    fields = ("trade_date", "bar_end", "open", "high", "low", "close", "volume")
    with closing(store.db()) as conn:
        candidates = conn.execute("""
            SELECT i.payload AS inputs,r.payload AS report FROM forecast_inputs i
            JOIN forecast_runs r ON r.input_hash=i.input_hash WHERE i.code=?
        """,(model_input["code"],)).fetchall()
    for record in candidates:
        original=json.loads(record["inputs"])
        report=json.loads(record["report"])
        model=report.get("model",{})
        if (report.get("seed")!=seed or model.get("model_version")!=kit_adapter.MODEL_VERSION
            or model_input["device"] not in ("auto",model.get("device")) or model.get("steps")!=32
            or report["anchor_close"]!=model_input["anchor_close"]):
            continue
        if [{k:r[k] for k in fields} for r in original["bars"]] != model_input["bars"]:
            continue
        if store.digest(report["paths"]) != report["path_hash"]:
            continue
        return {**model,"input_hash":model_input["input_hash"],"anchor_close":model_input["anchor_close"],
                "seed":seed,"paths":report["paths"],"reused_from_forecast":report["id"],
                "original_input_hash":original["input_hash"],"original_path_hash":report["path_hash"]}
    return None


def run(key, progress=None):
    # Only one batch performs model inference per process. Pause at sample boundaries.
    with LOCK:
        job = status(key)
        if not job or job["status"] != "queued":
            return
        set_status(key, "running")
        cfg = job["config"]
        data = hs.read(cfg["dataset_id"])
        for index,(code, day) in enumerate(cfg["tasks"],1):
            if status(key)["status"] != "running":
                return
            with closing(hs.db()) as conn,conn:
                conn.execute("UPDATE batches SET updated_at=? WHERE id=? AND status='running'",(store.utc(market_bars.clock()),key))
            sample = store.digest([key,code,day])[:32]
            try:
                value = get_row("replay_inputs", sample)
                if value is None:
                    value = inputs(data, code, day, cfg["lookback"], cfg["device"], cfg.get("use_llm", False), cfg.get("reconstructed_news", False))
                    with closing(hs.db()) as conn, conn:
                        conn.execute("INSERT OR IGNORE INTO replay_inputs VALUES (?,?,?)", (sample,key,store.encode(value)))
                prediction = get_row("replay_predictions", sample)
                if prediction is None:
                    # Model subprocess receives only the truncated bars, never labels or future data.
                    model_input = {k:value[k] for k in ("code","anchor_ts","anchor_close","bars","device")}
                    model_input["bars"] = [{k:r[k] for k in ("trade_date","bar_end","open","high","low","close","volume")} for r in value["bars"]]
                    model_input["input_hash"] = store.digest(model_input)
                    cache_key = store.digest([model_input["input_hash"], cfg["seed"], kit_adapter.MODEL_VERSION])
                    output = get_row("path_cache", cache_key)
                    if output is None:
                        output = archived_path(model_input, cfg["seed"])
                    if output is None:
                        output = kit_adapter.infer(model_input, cfg["seed"])
                        kit_adapter.validate(model_input, output, cfg["seed"])
                        put("path_cache", cache_key, output)
                    put("path_cache", cache_key, output)
                    paths = kit_adapter.validate(model_input, output, cfg["seed"])
                    news = signals.aggregate(value["events"])
                    horizons = {}
                    for h in HORIZONS:
                        kit = kit_adapter.summarize([p[:h] for p in paths], value["anchor_close"])
                        horizons[str(h)] = {"kit": kit, "calculation": signals.fuse(kit, news, h)}
                    prediction = {"paths": paths, "path_hash": store.digest(paths), "horizons": horizons,
                                  "input_hash": value["input_hash"], "model_input_hash": model_input["input_hash"],
                                  "model": {k:v for k,v in output.items() if k != "paths"}}
                    put("replay_predictions", sample, prediction)
                if get_row("replay_outcomes", sample) is None:
                    put("replay_outcomes", sample, {str(h):outcome(data,value,h) for h in HORIZONS})
                with closing(hs.db()) as conn, conn:
                    conn.execute("DELETE FROM replay_failures WHERE id=?", (sample,))
            except Exception as exc:
                with closing(hs.db()) as conn, conn:
                    conn.execute("INSERT OR REPLACE INTO replay_failures VALUES (?,?,?)", (sample,key,str(exc)[:500]))
            if progress and (index == 1 or index % 10 == 0 or index == len(cfg["tasks"])):
                progress(status(key))
        if status(key)["status"] == "running":
            set_status(key, "completed_with_errors" if status(key)["failures"] else "completed")


def samples(key):
    with closing(hs.db()) as conn:
        rows = conn.execute("""SELECT i.id,i.payload AS input,p.payload AS prediction,o.payload AS outcome
            FROM replay_inputs i JOIN replay_predictions p ON p.id=i.id LEFT JOIN replay_outcomes o ON o.id=i.id
            WHERE i.batch_id=? ORDER BY i.rowid""",(key,)).fetchall()
    return [{"id":r["id"],"input":json.loads(r["input"]),"prediction":json.loads(r["prediction"]),
             "outcome":json.loads(r["outcome"]) if r["outcome"] else {}} for r in rows]
