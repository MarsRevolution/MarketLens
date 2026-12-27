"""Read only model inputs and predictions. Never join replay_outcomes."""
import hashlib
import json
import datetime as dt
from contextlib import closing
from functools import lru_cache
from pathlib import Path

from app.analysis import history_store, signals
from app.providers import intel
from .market_data import local_actions, overlay, enrich, unresolved

BATCH = "1bd7e4cfdb2986b04f53d819ff0cd184"


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def visible(item, day, strict=False):
    cutoff = dt.datetime.fromisoformat(day + "T15:00:00+08:00")
    keys = ["published_at", "version_effective_at", "available_at", "historical_available_at"]
    if strict:
        keys.append("seen_at")
        if not all(item.get(k) for k in ("seen_at", "version_effective_at")):
            return False
    if not item.get("published_at"):
        return False
    for key in keys:
        raw = item.get(key)
        if key == "version_effective_at" and not strict and item.get("reconstructed_available_at"):
            raw = item["reconstructed_available_at"]
        if raw:
            try:
                stamp = dt.datetime.fromisoformat(raw)
            except (TypeError, ValueError):
                return False
            if not stamp.tzinfo:
                stamp = stamp.replace(tzinfo=cutoff.tzinfo)
            stamp = stamp.astimezone(cutoff.tzinfo)
            date_only = len(raw) == 10 or (key == "published_at" and item.get("time_precision") == "date")
            if stamp >= cutoff or (date_only and stamp.date() >= cutoff.date()):
                return False
    return True


def snapshots(batch=BATCH):
    path = history_store.DB_PATH or Path(intel.DB_PATH).with_name("marketlens_history.db")
    with closing(history_store.db()) as db:
        row = db.execute("SELECT payload FROM batches WHERE id=?", (batch,)).fetchone()
        if not row:
            raise ValueError("未找到历史批次，请先导入 V4 历史库")
        manifest = json.loads(row[0])
        count = db.execute("SELECT count(*) FROM replay_inputs i JOIN replay_predictions p USING(id) WHERE batch_id=?", (batch,)).fetchone()[0]
        remote = overlay(db)
    local = local_actions()
    return _load(str(path), batch, digest(manifest), count, digest([sorted(local.items()),sorted(remote.items())]))


@lru_cache(3)
def _load(path, batch, manifest_hash, count, revision):
    with closing(history_store.db()) as db:
        meta = json.loads(db.execute("SELECT payload FROM batches WHERE id=?", (batch,)).fetchone()[0])
        ds = json.loads(db.execute("SELECT payload FROM datasets WHERE id=?", (meta["dataset_id"],)).fetchone()[0])
        dates = sorted({d for _, d in meta["tasks"]})
        bars = {code: {r["trade_date"]: r for r in rows} for code, rows in ds["bars"].items()}
        universe = {}
        remote, local = overlay(db), local_actions()
        prev = {code:{b["trade_date"]:a for a,b in zip(rows,rows[1:])} for code,rows in ds["bars"].items()}
        for code, day in meta["tasks"]:
            bar = bars[code].get(day, {})
            if bar:
                bar = enrich(code,bar,prev[code].get(day),local,remote,batch==BATCH)
            index = bars.get("benchmark", {}).get(day, {})
            universe.setdefault(code, {})[day] = dict(
                code=code, name=ds["names"].get(code, code), date=day, bar=bar,
                index=index.get("close"), dataset=meta["dataset_id"], batch=batch,
                p=None, p0=None, S=None, D=None, I=None, sigma=None, events=[])
        sql = """SELECT i.id,i.payload,p.payload FROM replay_inputs i
                 JOIN replay_predictions p USING(id) WHERE i.batch_id=?"""
        for sid, raw, pred in db.execute(sql, (batch,)):
            sample = json.loads(raw)
            day = sample["anchor_ts"][:10]
            r = universe[sample["code"]][day]
            prediction = json.loads(pred)
            h = prediction["horizons"].get("5")
            if not h or sample["anchor_close"] != r["bar"].get("close"):
                continue
            versions = {v["version_id"]: v for v in sample["versions"] if visible(v, day)}
            references = {}
            events = []
            for e in sample["events"]:
                v = versions.get(e.get("version_id"))
                events.append(dict(e,ordinal=len(events),role="input",verified=bool(v and v.get("verified_original")),
                                   version_effective_at=(v or {}).get("version_effective_at")))
                if not v or not visible(e, day) or v["code"] != r["code"]:
                    continue
                references[e["title"]] = {k: e.get(k) for k in (
                    "id", "version_id", "subject", "title", "quote", "url", "label", "published_at",
                    "available_at", "seen_at", "sentiment", "confidence", "source","reconstructed_available_at","time_precision")}
                references[e["title"]].update(verified=v.get("verified_original"),
                                          version_effective_at=v.get("version_effective_at"))
            kit = h["kit"]
            calc = h["calculation"]
            if calc.get("version") in ("route-a-2",signals.VERSION) and calc.get("parameters")==signals.PARAMETERS:
                computed = signals.fuse(kit,signals.aggregate(events),5)
                r["recalculation"] = {k:dict(value=computed[k],delta=(
                    computed[k]-calc[k] if None not in (computed[k],calc[k]) else 0 if computed[k]==calc[k] else None))
                    for k in ("S","I","D","p")}
            r.update(anchor_ts=sample["anchor_ts"],path_hash=prediction.get("path_hash"),model_version=prediction["model"].get("model_version"),
                     fusion_version=calc.get("version"),forecast={k:kit[k] for k in ("mu","sigma","p_kit")})
            r.update({k: h["calculation"].get(k) for k in ("p", "p0", "S", "D", "I")})
            r.update(sample_id=sid, input_hash=sample["input_hash"], events=events, references=list(references.values()),
                     sigma=kit["sigma"], median=kit["bands"]["q50"][-1]/sample["anchor_close"]-1,
                     tail=kit["bands"]["q05"][-1]/sample["anchor_close"]-1)
        for code, rows in universe.items():
            if sorted(rows) != [d for d in ds["sessions"] if dates[0] <= d <= dates[-1]]:
                raise ValueError("批次与交易日历不连续")
            universe[code] = [rows[d] for d in dates]
        return universe


def audit(rows):
    return dict(start=rows[0]["date"], end=rows[-1]["date"], sessions=len(rows),
                forecasts=sum(r["p"] is not None for r in rows),
                sentiment=sum(r["S"] is not None for r in rows),
                missing_index=[r["date"] for r in rows if not r["index"]],
                missing_quotes=[r["date"] for r in rows if not r["bar"].get("close")],
                actions=[r["date"] for r in rows if unresolved(r["bar"])],
                resolved=[r["bar"]["action"] for r in rows if r["bar"].get("action")],
                estimated=sum("estimated_limits" in r["bar"] for r in rows),
                missing_limits=sum(not (r["bar"].get("upper") and r["bar"].get("lower")) for r in rows),
                classification="重建回放 · 未经独立样本验证")
