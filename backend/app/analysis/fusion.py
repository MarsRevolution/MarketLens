"""Build a report from a fixed market snapshot and visible text versions."""
from app.providers import market_bars

from . import store
from .align import timestamp
from .extract import RULE_VERSION, collect_events

CAVEAT = "情绪指数衡量文本方向。同期行情用于核对方向，因果关系仍需验证。"


def _return(current: dict | None, prior: dict | None) -> float | None:
    return (current["close"] / prior["close"] - 1) * 100 if current and prior else None


def _round(value: float | None, places: int = 4) -> float | None:
    return round(value, places) if value is not None else None


def market_facts(snapshot: dict) -> dict:
    day, prior_day = snapshot["date"], snapshot["previous_session"]
    stock = {row["trade_date"]: row for row in snapshot["stock"]["rows"]}
    index = {row["trade_date"]: row for row in snapshot["benchmark"]["rows"]}
    current, previous = stock.get(day), stock.get(prior_day)
    stock_return = _return(current, previous)
    benchmark_return = _return(index.get(day), index.get(prior_day))
    excess = stock_return - benchmark_return if stock_return is not None and benchmark_return is not None else None
    volumes = [row["volume"] for date, row in sorted(stock.items()) if date < day and row["volume"] >= 0][-20:]
    average = sum(volumes) / 20 if len(volumes) == 20 else None
    multiple = current["volume"] / average if current and average else None
    amount = snapshot["flow"]["main_net_amount"]
    # Unadjusted jumps beyond the highest regular listed-stock limit need review.
    abnormal_gap = bool(current and previous and abs(current["open"] / previous["close"] - 1) > 0.301)
    return {
        "stock_return_pct": _round(stock_return), "benchmark_return_pct": _round(benchmark_return),
        "excess_pct": excess, "volume_multiple": _round(multiple), "volume_baseline": _round(average),
        "volume_observations": len(volumes), "volume_spike": multiple is not None and multiple >= market_bars.VOLUME_SPIKE_THRESHOLD,
        "main_net_amount": amount, "main_net_yi": _round(amount / 1e8) if amount is not None else None,
        "abnormal_gap": abnormal_gap, "benchmark": "000300.SH", "adjustment": "none",
        "stock_close": current["close"] if current else None, "stock_prior_close": previous["close"] if previous else None,
        "benchmark_close": index[day]["close"] if day in index else None,
        "benchmark_prior_close": index[prior_day]["close"] if prior_day in index else None,
    }


def _direction(value: float | None, threshold: float) -> int | None:
    if value is None:
        return None
    return 1 if value >= threshold else -1 if value <= -threshold else 0


def _conclusion(text: dict, market: dict) -> tuple[str, str, list[str]]:
    problems = []
    if len(text["events"]) < 2:
        problems.append("有效事件少于两条")
    elif all(event["source"] in {"eastmoney_guba", "xueqiu_discussion", "taoguba_discussion"}
             for event in text["events"]):
        problems.append("有效事件仅来自讨论帖")
    if market["excess_pct"] is None:
        problems.append("个股或沪深300缺少同一对交易日的有效收盘价")
    if market["abnormal_gap"]:
        problems.append("开盘异常跳变，除权除息或交易状态待核验")
    if problems:
        return "evidence_limited", "证据不足，暂缓综合判断", problems
    sentiment = _direction(text["score"], 20)
    relative = _direction(market["excess_pct"], 0.5)
    if not sentiment or not relative:
        return "undetermined", "文本与盘面方向未定", []
    if sentiment == relative:
        return "aligned", "消息偏多，盘面相对强势" if sentiment > 0 else "消息偏空，盘面相对弱势", []
    return "divergent", "消息偏多，盘面相对弱势" if sentiment > 0 else "消息偏空，盘面相对强势", []


def build(snapshot: dict, versions: list[dict], as_of, mode: str) -> dict:
    code, day, name = snapshot["code"], snapshot["date"], snapshot["name"]
    text = collect_events(code, name, day, snapshot["sessions"], versions, as_of)
    market = market_facts(snapshot)
    status, headline, warnings = _conclusion(text, market)
    excess = market["excess_pct"]
    amount = market["main_net_yi"]
    refs = [event["ref"] for event in text["events"]]
    if market["stock_close"] is not None or market["benchmark_close"] is not None:
        refs.append("M1")
    summary = []
    if text["score"] is not None:
        summary.append(f"情绪指数 {text['score']:+.2f}，正向 {text['positive_count']} 条，负向 {text['negative_count']} 条，中性 {text['neutral_count']} 条。")
    if market["stock_return_pct"] is not None:
        summary.append(f"个股收盘涨跌 {market['stock_return_pct']:+.2f}%。")
    if excess is not None:
        summary.append(f"相对沪深300 {excess:+.2f} 个百分点。")
    if market["volume_multiple"] is not None:
        suffix = "，达到放量阈值" if market["volume_spike"] else ""
        summary.append(f"成交量为此前20根有效日线均量的 {market['volume_multiple']:.2f} 倍{suffix}。")
    if amount is not None:
        summary.append(f"主力资金净流入 {amount:+.2f} 亿元。")
    else:
        warnings.append("当日主力资金未覆盖")
    risks = [{"ref": event["ref"], "quote": event["quote"]} for event in text["events"]
             if event["sentiment"] is not None and event["sentiment"] < 0]
    if excess and amount and excess * amount < 0:
        risks.append({"ref": "M1", "quote": "主力资金净流入与相对收益方向相反。"})
    sources = {key: {field: snapshot[key].get(field) for field in ("source", "status", "fetched_at", "version")}
               for key in ("stock", "benchmark", "stock_minutes", "benchmark_minutes", "flow")}
    input_hash = store.digest({"snapshot": snapshot["snapshot_id"], "text": text, "rule": RULE_VERSION})
    report_id = store.digest([code, day, mode, input_hash])[:24]
    market["excess_pct"] = _round(excess)
    text["score"] = _round(text["score"], 2)
    return {
        "id": report_id, "code": code, "name": name or code, "date": day, "session": day,
        "previous_session": snapshot["previous_session"], "mode": mode, "status": status,
        "headline": headline, "as_of": as_of.isoformat(), "text_cutoff": snapshot["text_cutoff"],
        "freeze_at": snapshot["freeze_at"], "snapshot_id": snapshot["snapshot_id"],
        "input_hash": input_hash, "rule_version": RULE_VERSION, "calendar_source": snapshot["calendar_source"],
        **text, "text": {"sentiment": text["score"], "eligible_events": len(text["events"]),
                         "excluded": len(text["candidates"])},
        "market": market, "sources": sources, "warnings": warnings,
        "report": {"headline": headline, "summary": "".join(summary), "evidence_ids": refs, "risks": risks},
        "prediction": None, "caveat": CAVEAT,
    }


def publish(snapshot: dict, mode: str, now) -> dict:
    as_of = timestamp(snapshot["freeze_at"]) if mode == "frozen" else now
    versions = store.versions(snapshot["code"], as_of)
    return store.save_report(build(snapshot, versions, as_of, mode), now)
