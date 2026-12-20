"""Mature frozen forecasts and compare methods on the same dated test sets."""
from contextlib import closing
import json
import math
import random

from app.providers import market_bars

from . import anchor, store
from .align import boundary
from .evaluate import _fit, _metrics, _sigmoid


def _outcome(run, sessions):
    session = run["bar_end"][:10]
    if session not in sessions:
        return None
    offset = sessions.index(session) + run["horizon"]
    if offset >= len(sessions):
        return None
    target = sessions[offset]
    market = anchor.observe(run["code"])
    if market["source"] != run["source"]:
        return None
    rows = {row["trade_date"]: row for row in market["rows"] if row["is_closed"]}
    window = [rows.get(day) for day in sessions[offset - run["horizon"]:offset + 1]]
    if any(row is None for row in window) or window[0]["close"] != run["anchor_close"]:
        return None
    if any(abs(current["open"] / prior["close"] - 1) > .301 for prior, current in zip(window, window[1:])):
        return None
    result = window[-1]["close"] / run["anchor_close"] - 1
    return {"target_ts": boundary(target).isoformat(), "label": int(result > 0), "actual_return": result,
            "source": market["source"], "seen_at": market["fetched_at"]}


def features(run, joint):
    c, k = run["calculation"], run["kit"]
    s = c["S"]
    text = [s or 0, c["I"], c["D"] or 0, c["positive_share"] or 0, int(s is None)]
    return [*text, k["mu"], k["sigma"], k["p_kit"], (s or 0) * k["sigma"]] if joint else text


def metrics(rows, estimates):
    y = [row["label"] for row in rows]
    predicted = [int(p >= .5) for p in estimates]
    tp = sum(a == p == 1 for a, p in zip(y, predicted))
    fp = sum(a == 0 and p == 1 for a, p in zip(y, predicted))
    fn = sum(a == 1 and p == 0 for a, p in zip(y, predicted))
    return {**_metrics(y, estimates), "accuracy": sum(a == p for a, p in zip(y, predicted)) / len(y),
            "precision": tp / (tp + fp) if tp + fp else None, "recall": tp / (tp + fn) if tp + fn else None,
            "f1": 2 * tp / max(1, 2 * tp + fp + fn)}


def _paired_ci(per_day, block_length=5):
    daily = [per_day[d] for d in sorted(per_day)]
    if len(daily) < 2 * block_length:
        return None
    blocks = [daily[i:i + block_length] for i in range(len(daily) - block_length + 1)]
    rng = random.Random(4)
    estimates = []
    for _ in range(1000):
        sample = [day for _ in range(math.ceil(len(daily) / block_length)) for day in rng.choice(blocks)][:len(daily)]
        values = [value for day in sample for value in day]
        estimates.append(sum(values) / len(values))
    estimates.sort()
    return [estimates[24], estimates[974]]


def evaluate(rows):
    days = sorted({row["anchor_ts"][:10] for row in rows})
    folds, paired = [], {"kit": {}, "news": {}}
    for offset in range(0, len(days) - 124, 10):
        cal_days = set(days[offset + 80:offset + 115])
        test_days = set(days[offset + 115:offset + 125])
        cal_start, test_start = min(cal_days), min(test_days)
        train_days = set(days[:offset + 80])
        train = [r for r in rows if r["anchor_ts"][:10] in train_days and r["target_ts"][:10] < cal_start]
        cal = [r for r in rows if r["anchor_ts"][:10] in cal_days and r["target_ts"][:10] < test_start]
        test = [r for r in rows if r["anchor_ts"][:10] in test_days]
        if any(len({r["label"] for r in partition}) < 2 for partition in (train, cal, test)):
            continue
        prevalence = sum(r["label"] for r in train) / len(train)
        predictions = {"frequency": [prevalence] * len(test),
                       "kit": [r["calculation"]["p0"] for r in test],
                       "rule": [r["calculation"]["p"] for r in test]}
        for name, joint in (("news", False), ("learned", True)):
            fitted = _fit([features(r, joint) for r in train], [r["label"] for r in train])
            calibrate = _fit([[fitted(features(r, joint))] for r in cal], [r["label"] for r in cal])
            predictions[name] = [_sigmoid(calibrate([fitted(features(r, joint))])) for r in test]
        for baseline in paired:
            for row, fused, base in zip(test, predictions["learned"], predictions[baseline]):
                y = row["label"]
                paired[baseline].setdefault(row["anchor_ts"][:10], []).append((fused - y) ** 2 - (base - y) ** 2)
        subset = [i for i, row in enumerate(test) if row["calculation"]["S"] is not None]
        coverage = sum(r["kit"]["terminal_returns"]["q05"] <= r["actual_return"] <= r["kit"]["terminal_returns"]["q95"] for r in test)
        folds.append({"train_through": max(r["target_ts"] for r in train), "calibration_start": cal_start,
                      "calibration_through": max(r["target_ts"] for r in cal),
                      "test_days": [test_start, max(test_days)], "models": {k: metrics(test, v) for k, v in predictions.items()},
                      "news_subset": {k: metrics([test[i] for i in subset], [v[i] for i in subset]) for k, v in predictions.items()} if subset else {},
                      "q05_q95_coverage": coverage / len(test),
                      "q05_q95_width": sum(r["kit"]["terminal_returns"]["q95"] - r["kit"]["terminal_returns"]["q05"] for r in test) / len(test),
                      "median_return_mae": sum(abs(r["kit"]["terminal_returns"]["q50"] - r["actual_return"]) for r in test) / len(test)})
    intervals = {key: _paired_ci(value) for key, value in paired.items()}
    passed = len(folds) >= 3 and all(ci and ci[1] < 0 for ci in intervals.values()) and all(
        fold["models"]["learned"]["ece_10_bins"] <= .05
        and all(fold["models"]["learned"]["brier"] < fold["models"][baseline]["brier"] for baseline in paired)
        for fold in folds)
    return {"status": "passed" if passed else "pending_validation", "folds": folds, "paired_brier_ci": intervals,
            "sample_count": len(rows), "codes": sorted({r["code"] for r in rows}), "days": days,
            "interval": "1d", "horizon": 20}


def run(mature=False):
    with closing(store.db()) as conn:
        raw = conn.execute("""
            SELECT r.payload, o.payload AS outcome FROM forecast_runs r
            LEFT JOIN forecast_outcomes o ON r.id = o.forecast_id
            WHERE json_extract(r.payload, '$.mode') = 'frozen'
            AND json_extract(r.payload, '$.seed') = 91000
            ORDER BY r.id
        """).fetchall()
    sessions = market_bars.trading_dates() if mature else []
    rows, missing, keys = [], [], set()
    for record in raw:
        forecast = json.loads(record["payload"])
        key = (forecast["code"], forecast["bar_end"])
        if key in keys:
            continue
        keys.add(key)
        outcome = json.loads(record["outcome"]) if record["outcome"] else None
        if mature and outcome is None:
            try:
                outcome = _outcome(forecast, sessions)
            except (ValueError, OSError, market_bars.Unavailable):
                pass
            if outcome:
                with closing(store.db()) as conn, conn:
                    conn.execute("INSERT OR IGNORE INTO forecast_outcomes VALUES (?, ?, ?)",
                                 (forecast["id"], outcome["target_ts"], store.encode(outcome)))
        if outcome:
            rows.append({**{k: forecast[k] for k in ("id", "code", "anchor_ts", "calculation", "kit")}, **outcome})
        else:
            missing.append({"id": forecast["id"], "reason": "outcome_unavailable"})
    value = {**evaluate(rows), "excluded": missing, "sample_ids": [r["id"] for r in rows]}
    value["id"] = store.digest(value)[:24]
    with closing(store.db()) as conn, conn:
        conn.execute("INSERT OR IGNORE INTO forecast_experiments VALUES (?, ?)", (value["id"], store.encode(value)))
    return value


def get(experiment_id):
    with closing(store.db()) as conn:
        row = conn.execute("SELECT payload FROM forecast_experiments WHERE id = ?", (experiment_id,)).fetchone()
    return json.loads(row["payload"]) if row else None


if __name__ == "__main__":
    print(store.encode(run(mature=True)))
