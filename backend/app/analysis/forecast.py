"""Persist the immutable Kit distribution and generate a reproducible report."""
from contextlib import closing
import argparse
import json
from pathlib import Path
import subprocess

from app.providers import market_bars

from . import anchor, jobs, kit_adapter, signals, store
from .align import timestamp


def _sections(kit, calculation, events):
    q = kit["terminal_returns"]
    direction = "偏多" if calculation["p"] > .5 else "偏空" if calculation["p"] < .5 else "中性"
    return [
        {"title": "核心结论", "text": f"20 步融合估计{direction}，上涨估计 {calculation['p']:.2%}。该估计尚未校准。"},
        {"title": "KiT 分布", "text": f"16 条路径的上涨占比 {kit['p_kit']:.2%}，期末中位收益 {q['q50']:+.2%}，q75 至 q95 为 {q['q75']:+.2%} 至 {q['q95']:+.2%}。"},
        {"title": "场外事件", "text": f"{len(events)} 条去重事件参与计算。" if events else "本次锚点缺少有效事件文本。", "refs": [e["ref"] for e in events]},
        {"title": "融合修正", "text": f"纯盘面估计 {calculation['p0']:.2%}，新闻净贡献 {calculation['news_pp']:+.2f} 个百分点。"},
        {"title": "下行风险", "text": f"期末 q05 对应收益 {q['q05']:+.2%}，16 条路径的尾部分位数对单条路径较敏感。"},
        {"title": "失效条件", "text": "若发生重大新披露、停牌、复权口径变化或超出历史波动的价格跳变，应重新建立锚点。"},
    ]


def publish(inputs, output, seed):
    paths = kit_adapter.validate(inputs, output, seed)
    kit = kit_adapter.summarize(paths, inputs["anchor_close"])
    events = [signals.enrich(event, inputs["anchor_ts"]) for event in inputs["events"]]
    calculation = signals.fuse(kit, signals.aggregate(events), kit_adapter.HORIZON)
    horizons = {}
    for h in (1, 3, 5, 20):
        summary = kit_adapter.summarize([path[:h] for path in paths], inputs["anchor_close"])
        horizons[str(h)] = {"kit": summary, "calculation": signals.fuse(summary, signals.aggregate(events), h)}
    path_hash = store.digest(paths)
    run_id = store.digest([inputs["input_hash"], output["model_version"], seed, signals.VERSION, path_hash, output.get("device")])[:32]
    value = {**{key: val for key, val in inputs.items() if key not in {"bars", "events"}},
             "id": run_id, "horizon": kit_adapter.HORIZON, "n_paths": kit_adapter.N_PATHS,
             "seed": seed, "paths": paths, "path_hash": path_hash, "kit": kit, "events": events,
             "calculation": calculation, "horizons": horizons, "sections": _sections(kit, calculation, events),
             "model": {key: val for key, val in output.items() if key not in {"paths", "input_hash", "anchor_close"}},
             "excluded_count": len(inputs["excluded"]),
             "warnings": ["未来横轴按交易步编号。", "上涨估计尚未校准。"]}
    with closing(store.db()) as conn, conn:
        cursor = conn.execute("INSERT OR IGNORE INTO forecast_runs VALUES (?, ?, ?, ?)",
                              (run_id, inputs["input_hash"], path_hash, store.encode(value)))
        if cursor.rowcount:
            conn.executemany("INSERT INTO forecast_evidence VALUES (?, ?, ?)",
                             [(run_id, e["ref"], e["version_id"]) for e in events])
    return value


def read(run_id):
    with closing(store.db()) as conn:
        row = conn.execute("SELECT payload, path_hash FROM forecast_runs WHERE id = ?", (run_id,)).fetchone()
    if row is None:
        return None
    value = json.loads(row["payload"])
    if store.digest(value["paths"]) != row["path_hash"]:
        raise ValueError("路径记录哈希不匹配")
    if "horizons" not in value:
        news = signals.aggregate(value["events"])
        value["horizons"] = {}
        for h in (1, 3, 5, 20):
            kit = kit_adapter.summarize([p[:h] for p in value["paths"]], value["anchor_close"])
            value["horizons"][str(h)] = {"kit": kit, "calculation": signals.fuse(kit, news, h)}
    return value


def simulate(value, refs):
    events = {e["ref"]: e for e in value["events"]}
    if len(refs) != len(set(refs)) or not set(refs) <= events.keys():
        raise ValueError("事件编号必须唯一且来自原报告")
    selected = [events[key] for key in refs]
    calculate = lambda selection: signals.fuse(value["kit"], signals.aggregate(selection), value["horizon"])
    result = calculate(selected)
    return {"id": value["id"], "path_hash": value["path_hash"], "calculation": result,
            "event_ids": refs, "delta_pp": 100 * (result["p"] - value["calculation"]["p"]),
            "marginal_pp": {key: 100 * (result["p"] - calculate([e for e in selected if e["ref"] != key])["p"])
                            for key in refs}}


def run(job, body):
    import logging
    try:
        anchor_ts = timestamp(body["anchor_ts"]) if body["anchor_ts"] else None
        inputs = anchor.build(job["code"], anchor_ts, body["mode"])
        device = body.get("device") or kit_adapter.default_device()
        report = latest(inputs["input_hash"], body["seed"], device)
        if report is None:
            output = kit_adapter.infer({**inputs, "device": device}, body["seed"])
            report = publish(inputs, output, body["seed"])
        jobs._finish(job, {"forecast_id": report["id"], "anchor_ts": inputs["anchor_ts"]}, "ready")
    except (ValueError, OSError, subprocess.TimeoutExpired, market_bars.Unavailable) as exc:
        jobs._finish(job, {"error": str(exc)}, "failed")
    except Exception:
        logging.getLogger(__name__).exception("Forecast job failed")
        jobs._finish(job, {"error": "预测任务执行失败"}, "failed")


def latest(input_hash, seed, device=None):
    device = device or kit_adapter.default_device()
    with closing(store.db()) as conn:
        row = conn.execute("""
            SELECT id FROM forecast_runs WHERE input_hash = ?
              AND json_extract(payload, '$.seed') = ?
              AND json_extract(payload, '$.calculation.version') = ?
              AND json_extract(payload, '$.model.model_version') = ?
              AND (? = 'auto' OR json_extract(payload, '$.model.device') = ?)
            ORDER BY rowid DESC LIMIT 1
        """, (input_hash, seed, signals.VERSION, kit_adapter.MODEL_VERSION, device, device)).fetchone()
    return read(row["id"]) if row else None


def latest_for_code(code):
    with closing(store.db()) as conn:
        row = conn.execute("""
            SELECT id FROM forecast_runs WHERE json_extract(payload, '$.code') = ?
            ORDER BY (json_extract(payload, '$.mode') = 'frozen') DESC,
                     json_extract(payload, '$.anchor_ts') DESC, rowid DESC LIMIT 1
        """, (code,)).fetchone()
    return read(row["id"]) if row else None


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Import a KiT output for an existing MarketLens anchor")
    parser.add_argument("code")
    parser.add_argument("anchor")
    parser.add_argument("path", type=Path)
    parser.add_argument("--mode", choices=("frozen", "reconstructed"), default="frozen")
    args = parser.parse_args()
    inputs = anchor.read_input(args.code, timestamp(args.anchor), args.mode)
    if inputs is None:
        parser.error("no saved input for the given code, anchor and mode")
    output = json.loads(args.path.read_text(encoding="utf-8-sig"))
    if "ode_experiment" in output:
        parser.error("controlled outputs belong to the separate research experiment")
    print(publish(inputs, output, output["seed"])["id"])
