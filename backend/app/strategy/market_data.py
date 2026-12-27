"""Point-in-time market constraints. Observations and estimates never share a field."""
import json
import os
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from urllib.request import Request, urlopen
from datetime import date, datetime, timezone
from app.analysis import history_store
from contextlib import closing

POOL = ("000001","300750","600036","600519","601318")
SOURCE = "https://api.tushare.pro"
TABLE = """CREATE TABLE IF NOT EXISTS execution_data(
 code TEXT, day TEXT, kind TEXT, payload TEXT NOT NULL, observed TEXT NOT NULL,
 PRIMARY KEY(code,day,kind))"""


def local_actions():
    result = {}
    for code, record, day, cash, ref, url in json.loads(Path(__file__).with_name("actions.json").read_text("utf8")):
        if not url.startswith("https:"):
            url = "https://static.cninfo.com.cn/finalpage/"+url+".PDF"
        result[code,day] = dict(record=record, ex=day, pay=day, cash=cash, reference=ref,
                                bonus=0, transfer=0, listing=day, source=url)
    return result


def query(api, fields, **params):
    token = os.getenv("TUSHARE_TOKEN")
    if not token:
        raise ValueError("缺少 TUSHARE_TOKEN，未取得原始市场数据")
    body = json.dumps(dict(api_name=api, token=token, params=params, fields=fields)).encode()
    request = Request(SOURCE, body, {"Content-Type":"application/json"})
    with urlopen(request, timeout=15) as response:
        payload = json.load(response)
    if payload.get("code") != 0 or not payload.get("data"):
        raise ValueError(f"{api} 数据不可用，检查授权和配额")
    data = payload["data"]
    if not set(fields.split(",")).issubset(data["fields"]):
        raise ValueError(api+" 缺少字段")
    return [dict(zip(data["fields"], row)) for row in data["items"]]


def ts_code(code):
    return code+(".SH" if code.startswith("6") else ".SZ")


def iso(raw):
    return datetime.strptime(raw, "%Y%m%d").date().isoformat()


def limits(code, start, end):
    result = {}
    for r in query("stk_limit","ts_code,trade_date,up_limit,down_limit,pre_close",
                   ts_code=ts_code(code), start_date=start.replace("-",""), end_date=end.replace("-","")):
        day = iso(r["trade_date"])
        if not (r["ts_code"]==ts_code(code) and start<=day<=end and day not in result):
            raise ValueError("限价标的、日期或唯一性错误")
        if r["up_limit"] and r["down_limit"] and 0<r["down_limit"]<r["up_limit"]:
            result[day] = dict(upper=r["up_limit"],lower=r["down_limit"],
                               pre_close=r["pre_close"],limit_source="Tushare/stk_limit")
    return result


def dividends(code, start, end):
    result = {}
    fields = "ts_code,div_proc,record_date,ex_date,pay_date,div_listdate,stk_bo_rate,stk_co_rate,stk_div,cash_div_tax"
    for r in query("dividend", fields, ts_code=ts_code(code)):
        if r["div_proc"]!="实施" or not r["ex_date"]:
            continue
        day = iso(r["ex_date"])
        if not start<=day<=end:
            continue
        bonus, transfer, cash = (float(r[x] or 0) for x in ("stk_bo_rate","stk_co_rate","cash_div_tax"))
        if (day in result or r["ts_code"]!=ts_code(code) or min(cash,bonus,transfer)<0
                or not (cash+bonus+transfer) or abs(bonus+transfer-(r["stk_div"] or 0))>1e-7):
            raise ValueError("分红送转记录冲突")
        action = dict(record=iso(r["record_date"]), ex=day, pay=iso(r["pay_date"]) if cash else day,
                      listing=iso(r["div_listdate"]) if bonus+transfer else day,
                      bonus=bonus,transfer=transfer,cash=cash,source="Tushare/dividend")
        if not action["record"] < day <= min(action["pay"],action["listing"]):
            raise ValueError("权益日期顺序异常")
        result[day] = action
    return result


def sync(code,start,end):
    observed = datetime.now(timezone.utc).isoformat()
    with closing(history_store.db()) as db, db:
        db.execute(TABLE)
        for kind, reader in (("limits",limits),("action",dividends)):
            rows = reader(code,start,end)
            db.executemany("INSERT OR REPLACE INTO execution_data VALUES (?,?,?,?,?)",
                           [(code,d,kind,json.dumps(row),observed) for d,row in rows.items()])
            db.commit()
            print(code,kind,len(rows),flush=True)


def overlay(db):
    db.execute(TABLE)
    out = {}
    for code,day,kind,payload,seen in db.execute("SELECT * FROM execution_data"):
        out.setdefault((code,day),{})[kind] = dict(json.loads(payload),observed=seen)
    return out


def enrich(code, bar, prev, local, remote, estimate=False):
    bar = dict(bar)
    key = code,bar["trade_date"]
    extra = remote.get(key,{})
    limits_observed = extra.get("limits")
    if limits_observed:
        if not limits_observed["lower"]<=bar["low"]<=bar["high"]<=limits_observed["upper"]:
            raise ValueError(f"{key} 成交价与原始限价冲突")
        bar.update(limits_observed)
    action = local.get(key) or extra.get("action")
    if action and "action" in extra and any(abs(action[k]-extra["action"][k])>1e-6 for k in ("cash","bonus","transfer")):
        raise ValueError(f"{key} 公告与数据源冲突")
    if action:
        if not prev or prev["trade_date"]!=action["record"]:
            raise ValueError(f"{key} 缺少登记日行情")
        bar.update(action=action,corporate_action="yes")
    if estimate and prev and not bar.get("upper") and (bar.get("corporate_action")=="no" or action and "reference" in action):
        tick = Decimal(".01")
        rate = Decimal(".20" if code=="300750" else ".10")
        base = (Decimal(str(prev["close"]))-Decimal(str((action or {}).get("reference",0)))).quantize(tick,ROUND_HALF_UP)
        lo,hi = [float((base*x).quantize(tick,ROUND_HALF_UP)) for x in (1-rate,1+rate)]
        if 0<lo<=bar["low"]<=bar["high"]<=hi:
            bar["estimated_limits"] = dict(lower=lo,upper=hi,base=float(base),rate=float(rate))
    return bar


def unresolved(bar):
    return bar.get("corporate_action")!="no" and not bar.get("action")


if __name__=="__main__":
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[3]/".env")
    for symbol in POOL:
        sync(symbol,"2026-01-05",date.today().isoformat())
