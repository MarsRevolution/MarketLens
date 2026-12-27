"""Compact, reproducible research batches. Keep analog and KiT forecasts separate."""
import argparse
import copy
import json
import threading
import time
import zlib
from collections import Counter
from contextlib import closing
from datetime import timedelta
from functools import lru_cache
import logging
import numpy as np
from app.providers import market_bars
from app.strategy import market_data
from app.strategy.decision import Config
from app.strategy.ledger import replay as simulate, metrics
from app.strategy.snapshot import digest, visible
from . import history_store as hs, replay, signals, kit_adapter, free_feed, bulk_paths, extract_v43, store
from .align import timestamp, boundary

VERSION = "free-v2"
SCHEMA = """
CREATE TABLE IF NOT EXISTS free_batches(id TEXT PRIMARY KEY, report TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS demand_batches(id TEXT PRIMARY KEY, report TEXT, data BLOB);
CREATE TABLE IF NOT EXISTS free_jobs(id INTEGER PRIMARY KEY, started TEXT, status TEXT, info TEXT);
"""
LOCK=threading.Lock()


def db():
    conn=hs.db()
    conn.executescript(SCHEMA)
    return conn


def catalog(selected=None):
    with closing(db()) as conn:
        custom=conn.execute("SELECT report FROM demand_batches WHERE id=?",(selected,)).fetchone()
        reports=[json.loads(r[0]) for r in conn.execute("SELECT report FROM free_batches ORDER BY rowid DESC")]
        last=conn.execute("SELECT * FROM free_jobs ORDER BY id DESC LIMIT 1").fetchone()
        online=conn.execute("""SELECT * FROM free_jobs WHERE status='completed'
            AND info LIKE '%"task": "quotes/%' ORDER BY id DESC LIMIT 1""").fetchone()
    # Expose the latest release of each model, not an ever-growing list of identical daily rebuilds.
    newest={}
    for report in reports:
        newest.setdefault(report["mode"],report)
    current=list(newest.values())
    if custom:
        current.append(json.loads(custom[0]))
    archived=next((r for r in reports if r["id"]==selected),None)
    if archived and archived not in current:
        current.append(archived)
    job=dict(last) if last else None
    if job and job["status"]=="completed":
        info=json.loads(job["info"])
        job["retained"]=any(s["status"]=="retained" and s["task"]=="all" for s in info["sources"])
        job["as_of"]=info["end"]
        job["requested_end"]=info["requested_end"]
    return dict(batches=current,job=job,last_collection=dict(online) if online else None)


@lru_cache(3)
def _load(path,key):
    with closing(db()) as conn:
        row=conn.execute("SELECT data FROM free_batches WHERE id=?",(key,)).fetchone()
        if not row:
            row=conn.execute("SELECT data FROM demand_batches WHERE id=?",(key,)).fetchone()
        if not row:
            raise ValueError("扩展批次不存在")
        groups = json.loads(zlib.decompress(row[0]))
        for rows in groups.values():
            for sample in rows:
                forecast = sample.get("forecast") or {}
                path_id = forecast.get("path_id")
                if not path_id:
                    continue
                cached = conn.execute("SELECT payload FROM path_cache WHERE id=?", (path_id,)).fetchone()
                if not cached:
                    continue
                value = json.loads(cached[0])
                version = value.get("model_version")
                if not version or store.digest([value.get("input_hash"),value.get("seed"),version])!=path_id:
                    continue
                try:
                    inputs = dict(input_hash=value["input_hash"],anchor_close=sample["bar"]["close"])
                    paths = kit_adapter.validate(inputs,value,91000)
                    summary = kit_adapter.summarize([p[:5] for p in paths],value["anchor_close"])
                except (ValueError,KeyError,TypeError):
                    continue
                if all(summary[k]==forecast[k] for k in ("mu","sigma","p_kit")):
                    sample.update(path_hash=store.digest(value["paths"]),model_version=version)
        return groups


def load(key):
    return _load(str(hs.DB_PATH),key)


load.cache_clear = _load.cache_clear


def analog(bars):
    """Nearest historical windows with fully settled returns as of this close."""
    if len(bars)<250:
        raise ValueError("Missing warmup")
    c=np.array([r["close"] for r in bars],float)
    vol=np.log1p([r["volume"] for r in bars])
    ret=np.diff(np.log(c))
    i=np.arange(20,len(c))
    feats=np.column_stack([np.log(c[i]/c[i-h]) for h in (1,5,20)]+[
        np.std(np.lib.stride_tricks.sliding_window_view(ret,20),axis=1),
        vol[i]-np.lib.stride_tricks.sliding_window_view(vol,20)[:-1].mean(axis=1)])
    # A candidate ending at i must already have its whole five-day outcome.
    valid=np.array([not any(r.get("corporate_action")=="yes" for r in bars[j-19:j+6]) for j in i[:-5]])
    candidates=i[:-5][valid]
    if len(candidates)<24:
        raise ValueError("Insufficient settled neighbors")
    train=feats[:-5][valid]
    dist=np.sum(((train-feats[-1])/np.maximum(train.std(axis=0),1e-6))**2,axis=1)
    neighbors=candidates[np.argsort(dist,kind="stable")[:24]]
    paths=np.log(c[neighbors[:,None]+np.arange(1,6)]/c[neighbors,None])
    terminal=paths[:,-1]
    sigma=np.diff(paths,axis=1,prepend=0).std(axis=1,ddof=1).mean()
    return dict(mu=float(terminal.mean()),sigma=float(sigma),p_kit=float((terminal>0).mean()),
                median=float(np.expm1(np.median(terminal))),tail=float(np.expm1(np.quantile(terminal,.05))),
                neighbors=[bars[j]["trade_date"] for j in neighbors])


def cached_kit(value, keys):
    inputs=bulk_paths.features(value)
    key=store.digest([inputs["input_hash"],91000,kit_adapter.MODEL_VERSION])
    if key not in keys:
        return None
    output=replay.get_row("path_cache",key)
    if output["model_version"]!=kit_adapter.MODEL_VERSION or output["device"]!="cuda":
        return None
    paths=kit_adapter.validate(inputs,output,91000)
    kit=kit_adapter.summarize([p[:5] for p in paths],inputs["anchor_close"])
    return dict(mu=kit["mu"],sigma=kit["sigma"],p_kit=kit["p_kit"],median=kit["terminal_returns"]["q50"],
                tail=kit["terminal_returns"]["q05"],path_id=key)


def trading_bar(code, bars, j, primary, remote):
    day=bars[j]["trade_date"]
    bar=market_data.enrich(code,bars[j],bars[j-1],primary,remote,False)
    if not bar.get("upper") and code in (*market_data.POOL,free_feed.EXTRA):
        # Match the two ChiNext instruments to the same board rule.
        from decimal import Decimal, ROUND_HALF_UP
        rate=Decimal(".20" if code.startswith("30") else ".10")
        tick=Decimal(".01")
        adj=bar.get("action",{}).get("reference",0)
        base=(Decimal(str(bars[j-1]["close"]))-Decimal(str(adj))).quantize(tick,ROUND_HALF_UP)
        lo,hi=[float((base*x).quantize(tick,ROUND_HALF_UP)) for x in (1-rate,1+rate)]
        if (bar.get("corporate_action")=="no" or "reference" in bar.get("action",{})) and 0<lo<=bar["low"]<=bar["high"]<=hi:
            bar["estimated_limits"]=dict(lower=lo,upper=hi,base=float(base),rate=float(rate))
    return bar


def distinct_events(events):
    # A long filing can repeat the same claim in several sections.
    best={}
    for e in events:
        sign=None if e["sentiment"] is None else np.sign(e["sentiment"])
        key=(free_feed.canonical(e["url"]),e["type"],e["stage"],sign)
        if key not in best or e["effective_weight"]>best[key]["effective_weight"]:
            best[key]=e
    return list(best.values())


def price_control(data, key, remote):
    """Separate, price-only previous year with an independent capital reset."""
    index={r["trade_date"]:r["close"] for r in data["bars"]["benchmark"]}
    days=[d for d in data["sessions"] if d.startswith("2025-")]
    if len(days)!=243:
        return {}
    actions=dict(free_feed.previous_actions())
    result={}
    for code in data["codes"]:
        bars=data["bars"][code]
        positions={r["trade_date"]:i for i,r in enumerate(bars)}
        if any(positions.get(d,0)<317 for d in days):
            return {}
        rows=[]
        for day in days:
            j=positions[day]
            window=bars[j-317:j+1]
            forecast=analog(window)
            calc=signals.fuse(forecast,signals.aggregate([]),5)
            bar=trading_bar(code,bars,j,actions,remote)
            rows.append(dict(code=code,name=data["names"][code],date=day,index=index[day],bar=bar,
                             events=[],model="price2025",dataset=key,input_hash=digest(window),
                             sample_id=digest([key,code,day,VERSION,"price2025"]),forecast=forecast,
                             sigma=forecast["sigma"],median=forecast["median"],tail=forecast["tail"],
                             **{k:calc[k] for k in ("p","p0","S","D","I")}))
        result[code]=rows
    return result


def assemble(data, key, keys, remote, *, progress=None, actions=None, extractor=None):
    calendar=[t for t in data["sessions"] if data["start"]<=t<=data["end"]]
    index={r["trade_date"]:r["close"] for r in data["bars"]["benchmark"]}
    primary=dict(actions or {})
    primary.update(dict(free_feed.previous_actions()))
    primary.update(market_data.local_actions())
    primary.update({(code,a["ex"]):a for code,a in free_feed.announcements()})
    output={"analog":{},"kit":{}}
    for code in data["codes"]:
        bars=data["bars"][code]
        positions={r["trade_date"]:i for i,r in enumerate(bars)}
        memo={}
        def extract(v,symbol,name):
            if v["version_id"] not in memo:
                memo[v["version_id"]]=(extractor or extract_v43.extract_version)(v,symbol,name)
            return copy.deepcopy(memo[v["version_id"]])
        articles=[]
        for v in data["texts"]:
            if v["code"]!=code:
                continue
            available=timestamp(v.get("reconstructed_available_at") or v["version_effective_at"])
            pub=timestamp(v["published_at"])
            if v["time_precision"]=="date":
                available=max(available,pub.replace(hour=0,minute=0,second=0)+timedelta(days=1))
            articles.append((max(available,pub),v))
        analog_rows,kit_rows=[],[]
        for step,day in enumerate(calendar):
            if progress and step%10==0:
                progress(step,len(calendar))
            end=boundary(day)
            trimmed=dict(data,texts=[v for t,v in articles if end-timedelta(days=14)<=t<end])
            value=replay.inputs(trimmed,code,day,device="cuda",reconstructed_news=True,
                                event_extractor=extract,allow_mixed=True,allow_observed=True)
            j=positions[day]
            bar=trading_bar(code,bars,j,primary,remote)
            if progress and code.startswith(("688","689")):
                bar.setdefault("lot_size",200)
            versions={v["version_id"]:v for v in value["versions"] if visible(v,day)}
            events=[]
            for e in value["events"]:
                v=versions.get(e["version_id"])
                if v and visible(e,day):
                    events.append(dict(e,verified=v["verified_original"],version_effective_at=v["version_effective_at"]))
            events=distinct_events(events)
            if extractor:
                from .research_events import dedup
                events=dedup(events)
            news=signals.aggregate(events)
            for mode,forecast,rows in (("analog",analog(value["bars"]),analog_rows),("kit",cached_kit(value,keys),kit_rows)):
                if forecast is None:
                    continue
                calc=signals.fuse(forecast,news,5)
                rows.append(dict(code=code,name=data["names"][code],date=day,index=index[day],bar=bar,events=events,
                                 model=mode,dataset=key,input_hash=value["input_hash"],
                                 sample_id=digest([key,code,day,VERSION,mode]),forecast=forecast,
                                 sigma=forecast["sigma"],median=forecast["median"],tail=forecast["tail"],
                                 **{k:calc[k] for k in ("p","p0","S","D","I")}))
        output["analog"][code]=analog_rows
        if progress or code in market_data.POOL:
            output["kit"][code]=kit_rows
        print(code,"analog",len(analog_rows),"KiT",len(kit_rows),flush=True)
    if not output["kit"]:
        return output
    available=set.intersection(*({r["date"] for r in series} for series in output["kit"].values()))
    stop=next((d for d in calendar if d not in available),"9999")
    output["kit"]={k:[r for r in series if r["date"]<stop] for k,series in output["kit"].items()}
    if not progress:
        output["price2025"]=price_control(data,key,remote)
    return output


def publish(mode,universe,info,*,custom=False):
    if not universe or not all(universe.values()):
        return None
    if mode=="price2025":
        info=dict(info,documents={"新闻":0,"公告":0},versions=0,bodies=0)
    calendar=[r["date"] for r in next(iter(universe.values()))]
    if calendar!=sorted(set(calendar)) or any([r["date"] for r in rows]!=calendar for rows in universe.values()):
        raise ValueError("批次交易日不一致")
    universe={code:[{k:v for k,v in r.items() if k!="batch"} for r in rows] for code,rows in universe.items()}
    key="free-"+digest([VERSION,mode,universe])[:28]
    stocks={}
    for code,rows in universe.items():
        for r in rows:
            r["batch"]=key
        stats=dict(days=len(rows),text_days=sum(x["S"] is not None for x in rows),groups={})
        stocks[code]=stats
        if any(market_data.unresolved(r["bar"]) for r in rows):
            stats["blocked"]=True
            continue
        for group in (("A",) if mode=="price2025" else ("A","B")):
            cfg=Config(code=code,start=rows[0]["date"],end=rows[-1]["date"],strategy=group,batch=key)
            days=simulate(rows,cfg)
            stats["groups"][group]=metrics(days,cfg.capital)
    first=next(iter(universe.values()))
    used={(r["code"],free_feed.canonical(e["url"])) for rows in universe.values() for r in rows for e in r["events"]}
    report=dict(used_documents=len(used),id=key,mode=mode,version=VERSION,stocks=stocks,start=first[0]["date"],end=first[-1]["date"],
                samples=sum(map(len,universe.values())),dataset=info["dataset"],documents=info["documents"],
                versions=info["versions"],bodies=info["bodies"],days=len(first),created=market_bars.clock().isoformat())
    with closing(db()) as conn,conn:
        table="demand_batches" if custom else "free_batches"
        if custom:
            report.update(custom=True,notes=info.get("notes",[]))
        conn.execute(f"INSERT OR IGNORE INTO {table} VALUES(?,?,?)",
                     (key,json.dumps(report,ensure_ascii=False),zlib.compress(json.dumps(universe,ensure_ascii=False,allow_nan=False).encode())))
    return report


def failed_bodies(conn):
    counts=Counter()
    for row in conn.execute("SELECT info FROM free_jobs WHERE status='completed' AND info LIKE '%\"article\"%' ORDER BY id DESC LIMIT 30"):
        for s in json.loads(row[0])["sources"]:
            if s.get("article") and s["status"]=="failed" and s["task"].startswith("body/"):
                counts[s["task"].split("/",1)[1],s["article"]]+=1
    return counts


def refresh(online=True, infer=False, body_limit=6):
    if body_limit<0:
        raise ValueError("body_limit must be nonnegative")
    with LOCK:
        with closing(db()) as conn,conn:
            job=conn.execute("INSERT INTO free_jobs(started,status,info) VALUES(?,?,?)",
                             (market_bars.clock().isoformat(),"running","{}")).lastrowid
            last=conn.execute("SELECT report FROM free_batches ORDER BY rowid DESC LIMIT 1").fetchone()
            failed=failed_bodies(conn) if online else {}
        try:
            print(f"[job {job}] {'online' if online else 'offline'}",flush=True)
            info=free_feed.build(json.loads(last[0])["dataset"] if last else None,online,body_limit,failed)
            print(info["dataset"],info["documents"],flush=True)
            print(f"Through {info['end']} | bodies {info['bodies']} | {info['days']} sessions",flush=True)
            if infer:
                try:
                    bulk_paths.warm(info["dataset"],codes=market_data.POOL)
                except Exception as exc:
                    info["sources"].append(dict(task="paths",source="KiT",status="failed",error=type(exc).__name__))
                    logging.getLogger(__name__).exception("KiT failed, retaining complete cached range")
            with closing(db()) as conn:
                keys={r[0] for r in conn.execute("SELECT id FROM path_cache")}
                remote=market_data.overlay(conn)
            universe=assemble(hs.read(info["dataset"]),info["dataset"],keys,remote)
            reports=[publish(mode,rows,info) for mode,rows in universe.items()]
            with closing(db()) as conn,conn:
                conn.execute("UPDATE free_jobs SET status=?,info=? WHERE id=?",
                             ("completed",json.dumps(info,ensure_ascii=False),job))
            return reports
        except BaseException as exc:
            with closing(db()) as conn,conn:
                conn.execute("UPDATE free_jobs SET status='failed',info=? WHERE id=?",(type(exc).__name__,job))
            raise


def claim_refresh(now):
    """At most three attempts, shared by all server workers via SQLite."""
    if now.weekday()>=5 or not 17<=now.hour<23:
        return False
    today=now.date().isoformat()
    with closing(db()) as conn,conn:
        conn.execute("CREATE TABLE IF NOT EXISTS free_schedule(day TEXT PRIMARY KEY, started TEXT)")
        last=conn.execute("SELECT started FROM free_schedule WHERE day=?",(today,)).fetchone()
        if last:
            if now-timestamp(last[0])<timedelta(hours=2):
                return False
            job=conn.execute("SELECT status,info FROM free_jobs WHERE started>=? ORDER BY id DESC LIMIT 1",
                             (last[0],)).fetchone()
            if job and job["status"]=="completed":
                info=json.loads(job["info"])
                if info["end"]>=today and not any(s["status"]=="retained" for s in info["sources"]):
                    return False
            # Compare-and-swap prevents concurrent retries after an outage.
            return bool(conn.execute("UPDATE free_schedule SET started=? WHERE day=? AND started=?",
                                     (now.isoformat(),today,last[0])).rowcount)
        return bool(conn.execute("INSERT OR IGNORE INTO free_schedule VALUES(?,?)",
                                 (today,now.isoformat())).rowcount)


def daily_loop():
    while True:
        try:
            if claim_refresh(market_bars.clock()):
                refresh(online=True,infer=bulk_paths.automatic())
        except Exception:
            logging.getLogger(__name__).exception("Daily free source refresh failed")
        time.sleep(300)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--offline",action="store_true")
    parser.add_argument("--infer",action="store_true")
    parser.add_argument("--body-limit",type=int,default=6,help="Maximum body requests per symbol per source (default 6)")
    args=parser.parse_args()
    for report in refresh(not args.offline,args.infer,args.body_limit):
        if report:
            print(report["id"],report["samples"],{k:{g:x["closed"] for g,x in v["groups"].items()} for k,v in report["stocks"].items()})
