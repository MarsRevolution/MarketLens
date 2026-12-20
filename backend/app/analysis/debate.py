"""Evidence-linked bull/bear analysis when no language-model key is configured."""


def build(report: dict) -> dict:
    events = report.get("events", [])
    market = report.get("market", {})
    valid = {x["ref"] for x in events} | {"M1"}
    positive = [x for x in events if x.get("sentiment", 0) > 0]
    negative = [x for x in events if x.get("sentiment", 0) < 0]
    evidence = [{"id": x["ref"], "type": x["type"], "quote": x["quote"], "sentiment": x["sentiment"]} for x in events]
    if market.get("excess_pct") is not None:
        evidence.append({"id": "M1", "type": "same_day_market", "excess_pct": market["excess_pct"],
                         "stock_return_pct": market.get("stock_return_pct"), "volume_multiple": market.get("volume_multiple")})
    bull_claim = "；".join(x["quote"] for x in positive) or "当前没有可核验的正向事件证据。"
    bear_claim = "；".join(x["quote"] for x in negative) or "当前没有可核验的负向事件证据。"
    bull_ref = [x["ref"] for x in positive]
    bear_ref = [x["ref"] for x in negative]
    if market.get("excess_pct") is not None:
        (bull_ref if market["excess_pct"] > 0 else bear_ref).append("M1")
    arguments = [
        {"role": "多头分析师", "claim": bull_claim, "counterevidence": bear_claim, "falsifiable_condition": "后续披露显示合同未履行、业绩未兑现或相对收益转弱时，正向判断应下调。", "evidence_ids": bull_ref},
        {"role": "空头分析师", "claim": bear_claim, "counterevidence": bull_claim, "falsifiable_condition": "后续公告确认业绩兑现且相对收益持续走强时，负向判断应下调。", "evidence_ids": bear_ref},
    ]
    for argument in arguments:
        argument["evidence_ids"] = [ref for ref in argument["evidence_ids"] if ref in valid]
    return {"mode": "rule_template", "model_enabled": False, "evidence": evidence, "rounds": [
        {"round": 1, "arguments": arguments},
        {"round": 2, "challenges": [
            {"role": a["role"], "challenge": a["counterevidence"], "evidence_ids": a["evidence_ids"]} for a in arguments]}],
        "judge": {"consensus": "單日价格反应只能作为同期佐证，不能证明事件因果。",
                  "disagreements": ["事件方向与市场反应是否一致，需要逐条核对事件精度和完整窗口。"],
                  "unresolved": ["履约、利润兑现与后续交易日反应尚待验证。"], "winner": None}}
