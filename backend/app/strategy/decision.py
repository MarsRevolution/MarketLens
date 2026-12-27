from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .snapshot import BATCH
from .risk import cents, drawdown
from .swarm import poll, review, rulebook


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_default=True)
    code: str = Field(default="600036", pattern=r"^\d{6}$")
    batch: str = BATCH
    start: str = "2026-07-13"
    end: str = "2026-11-10"
    strategy: Literal["A","B","C","D","E"] = "B"
    strict_limits: bool = False
    visibility_mode: Literal["reconstructed","strict"] = "reconstructed"
    role_policy: Literal["archived","verified_actor_v1"] = "verified_actor_v1"
    capital: float = Field(default=100000, gt=0, le=1e10)
    entry: float = Field(default=.55, gt=0, le=1)
    exit: float = Field(default=.45, ge=0, lt=1)
    sentiment: float = Field(default=.2, ge=-1, le=1)
    cap: float = Field(default=.6, gt=0, le=1)
    stop: float = Field(default=-.04, ge=-1, lt=0)
    take: float = Field(default=.08, gt=0, le=10)
    commission: float = Field(default=.00025, ge=0, le=.1)
    minimum: float = Field(default=0, ge=0, le=10000)
    transfer: float = Field(default=.00001, ge=0, le=.1)
    tax: float = Field(default=.0005, ge=0, le=.1)
    slip: float = Field(default=.001, ge=0, le=.1)

    @model_validator(mode="after")
    def check(self):
        if self.entry <= self.exit or self.start > self.end:
            raise ValueError("请检查日期及入场、退出阈值")
        return self


def decide(history, cfg, shares=0, entry=0, weight=0, dd=0, feedback=None, blocked=False, risk=None):
    if risk is None:
        risk = drawdown(cfg.capital*(1-dd), cents(cfg.capital))
    blocked = blocked or bool(risk["lock"])
    r = history[-1]
    f = feedback or {}
    p, s = (r["p0"], None) if cfg.strategy == "A" else (r["p"], r["S"])
    close = r["bar"].get("close")
    crowd = audit = None
    if cfg.strategy in "CDE":
        crowd = poll(history, dd, f.get("weights", {}), 2*(cfg.commission+cfg.transfer+cfg.slip)+cfg.tax, f.get("target"))
    if cfg.strategy in "DE":
        audit = review(r, f.get("cases", []), f["rules"] if "rules" in f else rulebook(), history)
    checks = []
    def check(field, actual, op, threshold, passed):
        checks.append(dict(field=field, actual=actual, op=op, threshold=threshold, passed=passed))
    check("方向入场",p,"≥",cfg.entry,p is not None and p>=cfg.entry)
    check("方向退出",p,"≤",cfg.exit,p is not None and p<=cfg.exit)
    if cfg.strategy!="A":
        check("情感入场",s,"≥",cfg.sentiment,s is not None and s>=cfg.sentiment)
        check("情感退出",s,"≤",-.4,s is not None and s<=-.4)
    if shares and close:
        check("止损",close,"≤",entry*(1+cfg.stop),close<=entry*(1+cfg.stop)+1e-10)
        check("止盈",close,"≥",entry*(1+cfg.take),close>=entry*(1+cfg.take)-1e-10)
    if crowd:
        check("极化",crowd["polar"],"≤",.5,crowd["polar"]<=.5)
        check("净共识",crowd["mu"],"≥",.25,crowd["mu"]>=.25)
    check("开仓锁定",int(blocked),"=",0,not blocked)
    def result(action, why, target=0):
        return dict(checks=checks,signal=action, reason=why, target_weight=weight if action=="HOLD" else target,
                    current_weight=weight, p=p, S=s, swarm=crowd, review=audit,
                    anchor_ts=r["date"]+"T15:30:00+08:00", horizon_days=5,
                    status="PENDING" if action!="HOLD" else "HOLD")
    if not close or r["bar"].get("suspended"):
        return result("HOLD", "无有效行情")
    if shares:
        if close <= entry*(1+cfg.stop)+1e-10:
            return result("SELL", "触发止损")
        if close >= entry*(1+cfg.take)-1e-10:
            return result("SELL", "触发止盈")
    if p is not None and p <= cfg.exit or s is not None and s <= -.4:
        return result("SELL" if shares else "HOLD", "方向转弱" if p is not None and p <= cfg.exit else "负面情感")
    if shares:
        if crowd and crowd["ok"] and crowd["mu"] <= -.25:
            return result("SELL", "群体看空")
        return result("HOLD", "持仓未触发退出")
    if blocked:
        return result("HOLD", "风控暂停开仓")
    if cfg.strategy!="A" and r.get("news_gap"):
        return result("HOLD", "缺少合格资讯观察")
    if p is None or p < cfg.entry:
        return result("HOLD", "缺失预测" if p is None else "方向分数不足")
    if cfg.strategy != "A" and (s is None or s < cfg.sentiment):
        return result("HOLD", "缺失情感" if s is None else "情感未达标")
    cap = cfg.cap
    if crowd:
        if not crowd["ok"]:
            return result("HOLD", "有效票或角色组不足")
        if crowd["polar"] > .5:
            return result("HOLD", "多空分歧过高")
        if crowd["mu"] < .25:
            return result("HOLD", "净共识不足")
        cap = min(cap, crowd["cap"])
        if not cap:
            return result("HOLD", "波动率或风险预算不足")
    if audit:
        if not audit["cap"]:
            return result("HOLD", audit["reason"])
        cap = min(cap, audit["cap"])
    return result("BUY", "入场通过，回撤限仓" if risk["half"] else "入场条件通过", cap*(.5 if risk["half"] else 1))
