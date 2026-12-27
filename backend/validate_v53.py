"""Read original snapshots and compare archived v5.1 day books on a database copy."""
import argparse
import json
from math import isclose
from pathlib import Path
from app.analysis import history_store
from app.routers import strategy as api

SIX = "free-635efeb2a94a471659950744f7cd"
SHORT = "free-6ec108b61784836ce0bc68166c3a"


def validate():
    universe = api.source(api.BATCH)
    rows = sum(universe.values(),[])
    assert len(rows)==1025 and sum(len(r["events"]) for r in rows)==2815
    errors = {k:max(abs(r["recalculation"][k]["delta"]) for r in rows) for k in ("S","I","D","p")}
    assert max(errors.values())<1e-9
    catl = next(r for r in universe["300750"] if r["date"]=="2026-09-18")
    assert len(catl["events"])==24 and abs(catl["S"]+.639454091)<1e-9
    default = api.get_run(api.create(api.Config())["run_id"])
    days = default["days"]
    assert len(days)==81 and round(days[-1]["assets"],2)==103025.40
    assert [d["signal"]["signal"] for d in days if d["date"][5:] in ("08-27","08-28","09-04")]==["HOLD","BUY","SELL"]
    assert [d["date"][5:] for d in days if d["execution"]]==["08-31","09-07"]
    strict = api.run(universe["600036"],api.Config(strict_limits=True))
    assert strict["metrics"]["excess_hold"] is None and strict["trade_stats"]["rejected"]==3
    assert api.run(universe["600036"],api.Config(entry=.65))["trade_stats"]["buy_signals"]==0
    short = api.walk("600036",SHORT)
    assert not short["available"] and short["actual_sessions"]==123
    six = {}
    for code,series in api.source(SIX).items():
        cfg = api.Config(batch=SIX,code=code,start=series[0]["date"],end=series[-1]["date"])
        report = api.run(series,cfg)
        six[code] = dict(report["trade_stats"],closed=report["metrics"]["closed"],
                         rejected_orders=[d["execution"] for d in report["days"] if (d["execution"] or {}).get("budget")])
    assert [sum(item[k] for item in six.values()) for k in ("buy_signals","lot_short","buys")]==[52,28,24]
    assert six["600519"]["rejected_orders"][0]["date"]=="2026-01-06"
    with api.database() as db:
        keys = [r[0] for r in db.execute("SELECT id FROM strategy_runs")]
    comparisons=[]
    for key in keys:
        old = api.get_run(key)
        if old["version"]!="v5.1":
            continue
        cfg = api.Config(**old["config"])
        current = api.get_run(api.create(cfg)["run_id"])
        diffs=[]
        for a,b in zip(old["days"],current["days"],strict=True):
            assert isclose(b["assets"],b["cash"]+b["market_value"]+b["equity"]["due"],abs_tol=1e-8)
            changes=[k for k in ("date","shares") if a[k]!=b[k]]
            for field in ("execution","pending","signal"):
                for k in ("signal","side","quantity","signal_date","status"):
                    if (a[field] or {}).get(k)!=(b[field] or {}).get(k):
                        changes.append(field+"."+k)
            for k in ("assets","cash","nav","entry","weight","market_value","index","hold","equal"):
                if b[k] is not None and not isclose(a[k],b[k],abs_tol=1e-8,rel_tol=1e-10):
                    changes.append(k)
            if changes:
                diffs.append(dict(day=b["date"],changes=changes))
        comparisons.append(dict(old=key,new=current["run_id"],days=len(current["days"]),differences=diffs,
                                old_checksum=old["checksum"],checksum=current["checksum"]))
        print(key[:8],len(diffs),flush=True)
    return dict(default=default["run_id"],config=default["config"],engine=api.VERSION,errors=errors,
                six_batch=SIX,six=six,short_batch=SHORT,comparisons=comparisons)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("copy",type=Path)
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    if not args.copy.is_file() or args.copy.resolve()==Path(__file__).resolve().parents[1]/"marketlens_history.db":
        parser.error("Provide a separate SQLite backup")
    history_store.DB_PATH=args.copy
    args.output.write_text(json.dumps(validate(),ensure_ascii=False,indent=2),"utf8")
