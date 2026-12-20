"""Build verified exploratory datasets from the real on-disk archive and sourced evidence."""
from contextlib import closing
from . import store, history_store
from .align import timestamp, boundary
from app.providers import market_bars
import json

def archived_dataset(codes, start, end, actions, evidence, confirmed_sessions=()):
    with closing(store.db()) as conn:
        snapshots=[json.loads(r[0]) for r in conn.execute("SELECT payload FROM market_snapshots ORDER BY seen_at DESC")]
    sessions=sorted({day for s in snapshots for day in s.get("sessions",[])} | set(confirmed_sessions))
    if not sessions:
        raise ValueError("No previously observed exchange sessions")
    bars={}
    errors=[]
    for code in codes:
        cached=market_bars.read_cache(code+"-1d")
        if not cached:
            errors.append({"code":code,"source":"archive","error":"no_cached_daily_bars"})
            continue
        a=actions.get(code,{})
        verified=set(a.get("dates",[]))
        def action(day):
            if not a.get("source") or not a["start"]<=day<=a["end"]:
                return "unknown",None
            return ("yes" if day in verified else "no"), a["source"]
        rows=[]
        for r in cached["rows"]:
            if not r.get("is_closed") or r["trade_date"] not in sessions:
                continue
            observed=r.get("observed_at",cached["fetched_at"])
            if timestamp(observed)<boundary(r["trade_date"]):
                continue
            status,source=action(r["trade_date"])
            rows.append({**r,"source":cached["source"],"seen_at":observed,"adjustment":"none",
                         "corporate_action":status,"corporate_action_source":source})
        bars[code]=rows
        errors.append({"code":code,"source":"archive","error":"reused_previously_collected_real_bars",
                       "fetched_at":cached["fetched_at"],"coverage":"no live refresh"})
    for snapshot in snapshots:
        b=snapshot.get("benchmark",{})
        if b.get("rows"):
            bars["benchmark"]=[{**r,"source":b["source"],"seen_at":r.get("observed_at",b["fetched_at"]),
                                "adjustment":"none","corporate_action":"unknown"} for r in b["rows"]
                               if r["trade_date"] in sessions and timestamp(r.get("observed_at",b["fetched_at"]))>=boundary(r["trade_date"])]
            break
    return history_store.save({"codes":codes,"start":start,"end":end,"sessions":sessions,"bars":bars,
        "names":{"600519":"贵州茅台","300750":"宁德时代"},"texts":[v for v in evidence if v["code"] in codes],
        "calendar_source":"previously observed Shanghai index sessions from archived market snapshot; additional dates independently verified with CSI index: " + ", ".join(confirmed_sessions),
        "collection_errors":errors})
