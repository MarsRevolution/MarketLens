from dataclasses import dataclass, field
from decimal import Decimal, ROUND_CEILING


def budget_details(price, lot, cash, weight, cfg):
    gross = price*lot
    one = gross + max(cfg.minimum, gross*cfg.commission) + gross*cfg.transfer
    minimum = (Decimal(str(one))/Decimal(str(weight))).quantize(Decimal(".01"), rounding=ROUND_CEILING)
    return dict(budget=cash*weight, lot=lot, price=price, one_lot=one,
                shortfall=max(0,one-cash*weight), minimum_cash=float(minimum))


@dataclass
class Account:
    cash: float
    shares: int = 0
    entry: float = 0
    bought: str = ""
    cost: float = 0
    pending: dict | None = None
    receivables: list = field(default_factory=list)
    locked_until: str = ""
    dividends: float = 0
    adjusted_basis: float = 0
    peak_cents: int = 0
    lock: dict | None = None

    @property
    def due(self):
        return sum(x["amount"] for x in self.receivables)

    def settle(self, day, bar):
        action = bar.get("action")
        # The position here is still the record-date closing position.
        income = added = 0
        if action and self.shares:
            units = self.shares*(Decimal(str(action["bonus"]))+Decimal(str(action["transfer"])))
            if units != int(units):
                raise ValueError("缺少零碎股结算明细")
            income = self.shares*action["cash"]
            self.dividends += income
            if income:
                self.receivables.append(dict(day=action["pay"],amount=income))
            added = int(units)
            if added:
                self.locked_until = max(self.locked_until,action["listing"])
            self.entry = (self.entry*self.shares-income)/(self.shares+added)
            self.shares += added
        paid = sum(x["amount"] for x in self.receivables if x["day"]<=day)
        self.receivables = [x for x in self.receivables if x["day"]>day]
        self.cash += paid
        return dict(accrued=income, paid=paid, added=added, due=self.due)

    def order(self, day, side, weight, reason):
        if self.pending is None and side != "HOLD":
            self.pending = dict(order_id=day+"-"+side, signal_date=day, side=side, weight=weight, reason=reason)

    def execute(self, day, bar, cfg):
        if not self.pending:
            return None
        order = self.pending
        buy = order["side"] == "BUY"
        def reject(message, **details):
            if buy:
                self.pending = None
            return dict(**order, date=day, quantity=0, status="拒绝" if buy else "顺延", error=message, **details)
        if day <= order["signal_date"]:
            return reject("不得当日成交")
        if bar.get("suspended"):
            return reject("停牌")
        # A closed zero-volume bar is not executable.  Keeping this check in
        # the matching layer prevents replay and live forward paths from
        # manufacturing fills from a non-trading session.
        if bar.get("volume") == 0:
            return reject("成交量为零")
        op, hi, lo = bar.get("open"), bar.get("upper"), bar.get("lower")
        if not cfg.strict_limits and not hi and not lo and bar.get("estimated_limits"):
            hi, lo = bar["estimated_limits"]["upper"], bar["estimated_limits"]["lower"]
        if not op or op < 0:
            return reject("缺少开盘价")
        if cfg.strict_limits and not (hi and lo):
            return reject("限价未知")
        if hi and op >= hi and buy or lo and op <= lo and not buy:
            return reject("开盘涨停" if buy else "开盘跌停")
        if hi and op > hi or lo and op < lo:
            return reject("开盘价越界")
        if not buy and (not self.shares or day <= self.bought):
            return reject("无可卖份额")
        if not buy and day < self.locked_until:
            return reject("送转股未上市，整笔顺延")
        if buy and self.shares:
            return reject("已有持仓")
        price = min(hi or float("inf"), max(lo or 0, op*(1+cfg.slip if buy else 1-cfg.slip)))
        if buy:
            budget = self.cash*order["weight"]
            gross_limit = min(budget/(1+cfg.transfer+cfg.commission), (budget-cfg.minimum)/(1+cfg.transfer))
            lot = bar.get("lot_size", 100)
            qty = int(gross_limit/(price*lot))*lot
            if qty <= 0:
                return reject("含费预算不足一手", **budget_details(price,lot,self.cash,order["weight"],cfg))
        else:
            qty = self.shares
        gross = price*qty
        commission = max(cfg.minimum, gross*cfg.commission)
        transfer, tax = gross*cfg.transfer, 0 if buy else gross*cfg.tax
        fee = commission+transfer+tax
        pnl = gross_pnl = None
        if buy:
            self.shares, self.entry, self.bought, self.cost = qty, price, day, gross+fee
            self.adjusted_basis = gross
            self.cash -= self.cost
        else:
            if self.cash+gross < fee:
                return reject("现金不足支付费用")
            pnl = gross-fee-self.cost+self.dividends
            gross_pnl = gross-self.adjusted_basis+self.dividends
            self.dividends = self.adjusted_basis = 0
            self.cash += gross-fee
            self.shares, self.entry, self.bought, self.cost = 0, 0, "", 0
        self.pending = None
        return dict(**order, date=day, quantity=qty, status="成交", price=price, fee=fee,
                    commission=commission, transfer=transfer, tax=tax, slip=abs(price-op)*qty,
                    gross=gross, pnl=pnl, gross_pnl=gross_pnl)
