"""Decision restrictions and their user-visible causes. Money rounds half up to fen."""
from decimal import Decimal, ROUND_HALF_UP


def cents(value):
    return int((Decimal(str(value))*100).to_integral_value(rounding=ROUND_HALF_UP))


def drawdown(equity, peak, lock=None, day=None):
    current = cents(equity)
    peak = max(current, peak)
    loss = peak - current
    if not lock and loss*100 >= peak*8:
        lock = dict(date=day, peak_cents=peak, equity_cents=current, actual=loss/peak)
    return dict(peak_cents=peak, equity_cents=current, dd=loss/peak, lock=lock,
                half=not lock and loss*100 >= peak*5)


RULES = {
    "SENTIMENT_MISSING": ("S","score","BLOCK_ENTRY","无有效情感评分，暂停新开仓","取得有效评分后重新判断，已有持仓仍检查退出"),
    "POLAR_HIGH": ("polar","score","BLOCK_ENTRY","多空分歧过高","极化值回落至 0.50 或以下后重新判断"),
    "DD_HALF": ("dd","ratio","HALVE_BUDGET","开仓预算减半，不强制减持","回撤低于 5% 后恢复，达到 8% 后禁止开仓"),
    "DD_LOCK": ("dd","ratio","BLOCK_ENTRY","回撤达到 8%，暂停开仓，继续估值和退出","本账户永久限制开仓，复核后可另建账户"),
    "LOT_SHORT": ("budget","CNY","REJECT_BUY","含费预算不足一手","本单已拒绝，等待新信号或复制方案调整资金"),
    "EXEC_BLOCK": ("execution","text","REJECT_BUY","无法成交","原卖单顺延至可交易日，拒买后须等待新信号"),
    "DATA_GAP": ("data","text","BLOCK_SETTLEMENT","数据待核验","原时限内核验通过后继续，无法复原时保留缺口并封存"),
    "PROTOCOL_CHANGED": ("protocol","text","BLOCK_PLAN","计划版本无法通过核验","保留原账，按新协议另行登记"),
}


def event(code, actual, threshold=None, effects=None, **details):
    field,unit,effect,message,resolution = RULES[code]
    effects = effects or [effect]
    return dict(code=code, field=field, actual=actual, threshold=threshold, unit=unit,
                effects=effects, level="warning" if code in ("SENTIMENT_MISSING","POLAR_HIGH","DD_HALF") else "block",
                message=message, resolution=resolution, details=details)


def execution_risks(fill):
    if not fill or fill["quantity"]:
        return []
    if fill.get("budget") is not None:
        return [event("LOT_SHORT",fill["budget"],fill["one_lot"],**fill)]
    return [event("EXEC_BLOCK",fill["error"],effects=["WAIT_SELL" if fill["side"]=="SELL" else "REJECT_BUY"],**fill)]


def evaluate(row,cfg,risk,signal,fill):
    items = execution_risks(fill)
    if risk["lock"]:
        items.append(event("DD_LOCK",risk["lock"]["actual"],.08,trigger=risk["lock"]))
    elif risk["half"]:
        items.append(event("DD_HALF",risk["dd"],.05,peak_cents=risk["peak_cents"],cap=cfg.cap, reduced=cfg.cap/2))
    if cfg.strategy!="A":
        if row.get("news_gap"):
            items.append(event("DATA_GAP","缺少合格资讯观察",effects=["BLOCK_ENTRY"]))
        if row["S"] is None:
            items.append(event("SENTIMENT_MISSING",None,cfg.sentiment))
    polar = (signal.get("swarm") or {}).get("polar")
    if polar is not None and polar>.5:
        items.append(event("POLAR_HIGH",polar,.5))
    return [dict(item,date=row["date"],symbol=row["code"]) for item in items]
