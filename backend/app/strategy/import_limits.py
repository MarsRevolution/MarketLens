"""Import an original stk_limit CSV export, with row and OHLC validation."""
import argparse
import csv
import hashlib
import math
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import json
from app.analysis import history_store
from .market_data import TABLE, ts_code, iso
from .snapshot import snapshots


def load(path, universe):
    bars = {(code,x["date"]):x["bar"] for code,series in universe.items() for x in series}
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    accepted = {}
    with path.open("r",encoding="utf-8-sig",newline="") as stream:
        reader = csv.DictReader(stream)
        if not {"ts_code","trade_date","up_limit","down_limit"}.issubset(reader.fieldnames or ()):
            raise ValueError("需要原始字段 ts_code, trade_date, up_limit, down_limit")
        for line,row in enumerate(reader,2):
            code = row["ts_code"].strip().upper()
            symbol = code[:6]
            day = iso(row["trade_date"].strip().replace("-",""))
            key = symbol,day
            if key not in bars:
                continue
            lo,hi = float(row["down_limit"]),float(row["up_limit"])
            bar = bars[key]
            if (code!=ts_code(symbol) or key in accepted or not math.isfinite(hi)
                    or not 0<lo<hi or not lo<=bar["low"]<=bar["high"]<=hi):
                raise ValueError(f"第 {line} 行标的、限价或重复记录异常")
            if bar.get("upper") and (hi!=bar["upper"] or lo!=bar["lower"]):
                raise ValueError(f"第 {line} 行与已保存原始限价冲突")
            accepted[key] = dict(upper=hi,lower=lo,limit_source="user/stk_limit.csv",source_hash=fingerprint)
    if not accepted:
        raise ValueError("没有与历史批次匹配的限价")
    stamp = datetime.now(timezone.utc).isoformat()
    with closing(history_store.db()) as db, db:
        db.execute(TABLE)
        before=db.total_changes
        db.executemany("INSERT OR IGNORE INTO execution_data VALUES (?,?,?,?,?)",
                       [(code,day,"limits",json.dumps(v),stamp) for (code,day),v in accepted.items()])
        return dict(matched=len(accepted),added=db.total_changes-before,total=len(bars),sha256=fingerprint)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("csv",type=Path)
    args=parser.parse_args()
    print(json.dumps(load(args.csv,snapshots())))
