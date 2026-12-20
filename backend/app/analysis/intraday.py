"""Minute-level event reaction windows and evidence graph."""
from __future__ import annotations

from datetime import datetime, timedelta

from app.providers import bar_sources, live, market_bars


def reaction_window(event: dict, bars: list[dict]) -> dict:
    if event.get("time_precision") not in {"minute", "second"}:
        return {"status": "precision_insufficient", "reason": "日期精度文本不用于分钟异动连线"}
    available = datetime.fromisoformat(event.get("reaction_at", event["available_at"]).replace("Z", "+00:00"))
    complete = [b for b in bars if b.get("is_closed")]
    starts = [(datetime.fromisoformat(b["bar_end"]) - timedelta(minutes=5), i) for i, b in enumerate(complete)]
    candidates = [(start, i) for start, i in starts if start >= available]
    if not candidates:
        return {"status": "incomplete", "reason": "消息后没有完整的 5 分钟线"}
    start, i = candidates[0]
    window = complete[i:i+6]
    if len(window) != 6:
        return {"status": "incomplete", "reason": "不足连续 6 根完整 K 线"}
    ends = [datetime.fromisoformat(x["bar_end"]) for x in window]
    if any((ends[n] - ends[n-1]).total_seconds() != 300 for n in range(1, 6)):
        return {"status": "incomplete", "reason": "窗口中间存在缺线"}
    if not all((x.hour * 60 + x.minute <= 690) or 780 <= x.hour * 60 + x.minute <= 900 for x in ends):
        return {"status": "incomplete", "reason": "窗口跨越午休或收盘"}
    first, last = window[0], window[-1]
    change = (float(last["close"]) / float(first["open"]) - 1) * 100
    return {"status": "complete", "start": start.isoformat(), "end": ends[-1].isoformat(),
            "first_open": first["open"], "last_close": last["close"], "return_pct": round(change, 4),
            "candidate_anomaly": abs(change) >= 1, "bar_ends": [x["bar_end"] for x in window]}


def _bars_for_day(code: str, day: str, snapshot: dict | None) -> tuple[list[dict], str]:
    if snapshot is not None:
        value = snapshot.get("stock_minutes", {})
        return list(value.get("rows", [])), value.get("source") or "unavailable"
    value, failed = market_bars.load(code, "5m")
    rows = [] if failed else [dict(row, is_closed=datetime.fromisoformat(row["bar_end"]) <= datetime.fromisoformat(value["fetched_at"]))
                              for row in value["rows"] if row["trade_date"] == day]
    return rows, value["source"] + ("_stale" if failed else "")


def graph(code: str, day: str, events: list[dict], snapshot: dict | None = None) -> dict:
    try:
        stock, source = _bars_for_day(code, day, snapshot)
    except (OSError, ValueError, TypeError, KeyError):
        stock, source = [], "unavailable"
    index_rows = list(snapshot.get("benchmark_minutes", {}).get("rows", [])) if snapshot is not None else []
    if snapshot is None:
        try:
            raw = bar_sources.sina("sh000300", "5m")
            normalized, _ = bar_sources.normalize(raw, "5m", market_bars.clock())
            index_rows = [row for row in normalized if row["trade_date"] == day]
        except (OSError, ValueError, TypeError, KeyError):
            pass
    nodes, edges, windows = [], [], []
    for number, event in enumerate(events, 1):
        ref = f"E{event['id']}"
        window = reaction_window(event, stock)
        nodes.extend([{"id": f"text-{ref}", "type": "原文", "label": event["title"], "evidence_id": event["id"]},
                      {"id": f"event-{ref}", "type": "事件", "label": event["type"], "evidence_id": event["id"]}])
        edges.append({"from": f"text-{ref}", "to": f"event-{ref}", "relation": "原文抽取", "causal": False})
        if window["status"] != "complete":
            windows.append({"event_id": event["id"], **window})
            continue
        wid = f"window-{ref}"
        nodes.append({"id": wid, "type": "反应窗口", "label": f"30 分钟 {window['return_pct']:+.2f}%"})
        edges.append({"from": f"event-{ref}", "to": wid, "relation": "时间先后", "causal": False,
                      "start": window["start"], "end": window["end"], "evidence_id": event["id"]})
        matching = {row["bar_end"]: row for row in index_rows}
        benchmark = [matching.get(stamp) for stamp in window["bar_ends"]]
        if all(benchmark):
            excess = (float(benchmark[-1]["close"]) /
                      float(benchmark[0]["open"]) - 1) * 100
        else:
            excess = None
        aid = f"move-{ref}"
        nodes.append({"id": aid, "type": "价格异动", "label": "候选异动" if window["candidate_anomaly"] else "未达 1% 阈值",
                      "return_pct": window["return_pct"], "benchmark_return_pct": round(excess, 4) if excess is not None else None})
        edges.append({"from": wid, "to": aid, "relation": "窗口观测", "causal": False,
                      "evidence_id": event["id"], "benchmark_available": excess is not None})
        first_index = next((i for i, row in enumerate(stock) if row["bar_end"] == window["bar_ends"][0]), -1)
        pre = stock[first_index-6:first_index] if first_index >= 6 else []
        pre_return = None
        if len(pre) == 6 and all((datetime.fromisoformat(pre[n]["bar_end"]) - datetime.fromisoformat(pre[n-1]["bar_end"])).total_seconds() == 300 for n in range(1, 6)):
            pre_return = round((float(pre[-1]["close"]) / float(pre[0]["open"]) - 1) * 100, 4)
        windows.append({"event_id": event["id"], **window, "benchmark_return_pct": round(excess, 4) if excess is not None else None,
                        "pre_30m_return_pct": pre_return, "overlapping_events": [x["id"] for x in events if x["id"] != event["id"] and window["start"] <= x.get("available_at", "") <= window["end"]]})
    return {"code": code, "date": day, "source": source, "benchmark_source": "sina_sh000300" if index_rows else None,
            "nodes": nodes, "edges": edges, "windows": windows,
            "caveat": "时间顺序和窗口收益不证明因果。对照趋势、前置窗口及重叠事件需结合完整数据核验。"}
