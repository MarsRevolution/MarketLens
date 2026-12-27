"""On-demand research. Disposable per-symbol inputs and durable, isolated replay releases."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
import json
import logging
import threading
import time
from typing import Literal
import uuid
import zlib

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from app.providers import market_bars, live, bar_sources
from app.strategy.decision import Config, decide
from ..analysis import free_batches as fb, free_feed as feed, history_store as hs
from ..analysis import bulk_paths, extract_v43, kit_adapter, replay, signals, store
from ..analysis.align import timestamp
from ..analysis.market import security_name
from ..analysis import research_events

router=APIRouter(prefix="/api/demand")
workers=ThreadPoolExecutor(max_workers=2,thread_name_prefix="demand")
locks=[threading.Lock() for _ in range(32)]
gpu=threading.Lock()
SCHEMA="""
CREATE TABLE IF NOT EXISTS demand_jobs (
 id TEXT PRIMARY KEY, fingerprint TEXT, updated REAL, status TEXT,
 progress INTEGER, message TEXT, result TEXT);
CREATE INDEX IF NOT EXISTS demand_lookup ON demand_jobs(fingerprint,updated);
CREATE TABLE IF NOT EXISTS demand_cache(code TEXT PRIMARY KEY,updated REAL,data BLOB);
"""


class Query(BaseModel):
    model_config=ConfigDict(extra="forbid")
    code: str=Field(pattern=r"^[0-9]{6}$")
    start: date|None=None
    end: date|None=None
    mode: Literal["auto","analog","kit"]="auto"
    offline: bool=False
    llm: bool=False

    @model_validator(mode="after")
    def check(self):
        if not live._exchange(self.code):
            raise ValueError("请输入沪深北 A 股代码")
        if (self.start is None)!=(self.end is None):
            raise ValueError("请同时填写起止日期")
        if self.start and not date(1991,1,1)<=self.start<self.end<=market_bars.clock().date():
            raise ValueError("起始日须早于结束日，且不能查询未来日期")
        return self


def database():
    db=fb.db()
    db.executescript(SCHEMA)
    return db


def cleanup():
    now=time.time()
    with closing(database()) as db,db:
        db.execute("DELETE FROM demand_cache WHERE updated<?",(now-30*86400,))
        db.execute("DELETE FROM demand_jobs WHERE updated<? AND status IN ('done','failed')",(now-7*86400,))
        db.execute("UPDATE demand_jobs SET status='failed',message='任务已超时，请重试' WHERE status IN ('queued','running') AND updated<?",(now-6*3600,))


def housekeeping():
    while True:
        try:
            cleanup()
        except Exception:
            logging.exception("Demand cache cleanup")
        time.sleep(86400)


def seed(code):
    with closing(database()) as db:
        row=db.execute("SELECT data FROM demand_cache WHERE code=?",(code,)).fetchone()
        cached=json.loads(zlib.decompress(row[0])) if row else {}
        last=db.execute("SELECT report FROM free_batches WHERE rowid=(SELECT max(rowid) FROM free_batches)").fetchone()
    key=json.loads(last[0])["dataset"] if last else feed.ARCHIVE
    if cached.get("seed")!=key:
        archive=hs.read(key)
        if archive:
            for symbol in (code,"benchmark"):
                prior={r["trade_date"]:r for r in cached.get(symbol,[])}
                prior.update({r["trade_date"]:r for r in archive["bars"].get(symbol,[])})
                cached[symbol]=[prior[t] for t in sorted(prior)]
            cached["texts"]=feed.unique_texts(cached.get("texts",[])+[v for v in archive["texts"] if v["code"]==code])
            if code in archive["names"]:
                cached["name"]=archive["names"][code]
        cached["seed"]=key
    if not cached.get(code):
        bars=market_bars.read_cache(code+"-1d")
        if bars and bars["code"]==code:
            cached[code]=[dict(r,adjustment="none",source=bars["source"],seen_at=r.get("observed_at") or bars["fetched_at"])
                          for r in bars["rows"] if r["is_closed"]]
    return cached


def save_cache(code,cache):
    payload=zlib.compress(json.dumps(cache,ensure_ascii=False,allow_nan=False).encode())
    with closing(database()) as db,db:
        db.execute("INSERT OR REPLACE INTO demand_cache VALUES(?,?,?)",(code,time.time(),payload))


def prices(cache,code,start,end,online,notes):
    prior={r["trade_date"]:r for r in cache.get(code,[])}
    left=(start-timedelta(days=560)).isoformat()
    right=end.isoformat()
    symbol="sh000300" if code=="benchmark" else live._exchange(code).lower()+code
    old=sorted(t for t in prior if left<=t<=right)
    if online and (len([t for t in old if t<start.isoformat()])<318 or not old or old[-1]<right):
        since=old[-5] if len(old)>5 and len([t for t in old if t<start.isoformat()])>=318 and old[-1]<right else left
        sources=[("tencent",lambda:bar_sources.tencent_daily(symbol,since,right)),
                 ("sina",lambda:bar_sources.sina(symbol,"1d"))]
        if code!="benchmark":
            sources.append(("eastmoney",lambda:bar_sources.eastmoney(code,"1d")))
        for source,fetch in sources:
            try:
                raw=fetch()
                now=market_bars.clock()
                rows,_=bar_sources.normalize(raw,"1d",now)
                new={r["trade_date"]:dict(r,source=source,adjustment="none",seen_at=now.isoformat())
                     for r in rows if r["is_closed"] and left<=r["trade_date"]<=right}
                overlap=sorted(prior.keys()&new.keys())
                if not new or any(abs(prior[t]["close"]-new[t]["close"])>=.005 for t in overlap[-5:]):
                    continue
                if old and not overlap and min(new)<=old[-1] and max(new)>=old[0]:
                    continue
                prior.update({k:v for k,v in new.items() if k not in prior})
                if len([t for t in prior if t<start.isoformat()])>=250 and max(new)>=right:
                    break
            except Exception as exc:
                logging.info("Daily source %s %s %s",source,code,type(exc).__name__)
    cache[code]=[prior[t] for t in sorted(prior)]
    result=[r for r in cache[code] if left<=r["trade_date"]<=right]
    if not result:
        raise ValueError("缺少日线，请检查网络、上市日期或证券代码")
    if result[-1]["trade_date"]<right:
        notes.append(("沪深 300" if code=="benchmark" else code)+" 最近收盘 "+result[-1]["trade_date"])
    return result


def gather(req,progress):
    code=req.code
    now=market_bars.clock()
    end=req.end or now.date()
    start=req.start or end-timedelta(days=14)
    notes=[]
    progress(5,"正在核对本机归档")
    cache=seed(code)
    online=not req.offline and feed.network_ready([])
    if not online and not req.offline:
        notes.append("外部数据源暂不可达，使用本机归档")
    if req.offline:
        notes.append("仅使用本地归档")
    name=cache.get("name") or (security_name(code) if online else "") or code
    cache["name"]=name
    progress(12,"正在补齐未复权日线")
    bars=prices(cache,code,start,end,online,notes)
    progress(24,"正在对齐沪深 300 交易日")
    try:
        index=prices(cache,"benchmark",start,end,online,notes)
    except ValueError:
        if req.start:
            raise
        index=[]
        notes.append("暂缺基准日历，仅展示已取得的个股行情及资讯")
    sessions=[x["trade_date"] for x in index]
    universe=set(sessions)
    if not req.start:
        sessions=sorted(universe|{r["trade_date"] for r in bars})
    else:
        bars=[r for r in bars if r["trade_date"] in universe]
    if req.start and len(bars)<250:
        raise ValueError(f"只有 {len(bars)} 根已收盘日线，模型至少需要 250 根")
    dates={r["trade_date"] for r in bars}
    days=[t for t in sessions if start.isoformat()<=t<=end.isoformat()] if req.start else [bars[-1]["trade_date"]]
    if not days or (req.start and len(days)<2):
        raise ValueError("区间内不足两个收盘交易日")
    if req.start and (date.fromisoformat(days[0])-start>timedelta(days=14) or end-date.fromisoformat(days[-1])>timedelta(days=14)):
        raise ValueError("行情未覆盖请求区间，请联网补采或缩短日期范围")
    first=sessions.index(days[0])
    missing=[t for t in sessions[max(0,first-249):sessions.index(days[-1])+1] if t not in dates]
    if req.start and (missing or first<249):
        raise ValueError("缺少连续行情或存在停牌，请调整区间 "+", ".join(missing[:4]))
    if not req.start and (missing or first<249 or not index):
        notes.append("日线预热不足、存在缺口或基准日历不可用")
    progress(33,"正在核对除权日与现金分红")
    actions={(code,k):v for k,v in cache.get("actions",{}).items()}
    if online and (req.start or len(bars)>=250) and any(r.get("corporate_action","unknown")=="unknown" for r in bars):
        try:
            ex,url=feed.provider.corporate_actions(code,actions)
            for row in bars:
                if row.get("corporate_action","unknown")=="unknown":
                    row.update(corporate_action="yes" if row["trade_date"] in ex else "no",corporate_action_source=url)
            cache["actions"]={k[1]:v for k,v in actions.items()}
        except Exception:
            notes.append("权益日历暂不可用")
    earliest=(start-timedelta(days=14)).isoformat() if req.start else (end-timedelta(days=30)).isoformat()
    texts=list(cache.get("texts",[]))
    known={feed.canonical(x["url"]) for x in texts}
    texts.extend(x for x in feed.official_facts() if x["code"]==code
                 and earliest<=x["published_at"][:10]<=end.isoformat()
                 and feed.canonical(x["url"]) not in known)
    data=dict(start=earliest,end=days[-1],sessions=sessions,codes=[code],names={code:name},
              bars={code:bars,"benchmark":index},
              texts=[x for x in texts if earliest<=x["published_at"][:10]<=end.isoformat()])
    progress(43,"正在获取新闻与公告")
    if online:
        log=[]
        # Earlier requests may precede the previously cached announcement window.
        window=cache.get("window")
        previous=list(data["texts"])
        if not window or earliest<window[0] or earliest>window[1]:
            data["texts"]=[]
        failures=cache.get("failed_bodies",{})
        progress(46,"正在核验公告与新闻正文")
        feed.extend_texts(data,end.isoformat(),log,limit=6 if req.start else 1,
                          failed={(code,url):count for url,count in failures.items()})
        for record in log:
            if record.get("article"):
                url=record["article"]
                failures[url]=1+failures.get(url,0)
        cache["failed_bodies"]=failures
        downloaded=sum(x["status"]=="ok" and x["task"].startswith("body/") for x in log)
        if downloaded:
            notes.append(f"新增 {downloaded} 份正文")
        data["texts"]=feed.unique_texts(previous+data["texts"])
        if any(x["source"]=="cninfo" and x["status"]=="ok" for x in log):
            cache["window"]=[earliest,end.isoformat()]
        for kind,title in (("news/","新闻"),("notices/","公告")):
            if not any(x["task"].startswith(kind) and x["status"]=="ok" for x in log):
                notes.append(title+"未取得新增记录")
        cache["texts"]=feed.unique_texts(texts+data["texts"])
        save_cache(code,cache)
    data["start"]=days[0]
    return hs.normalize(data),actions,notes


def latest(data,req,notes,progress):
    code=req.code
    now=market_bars.clock()
    progress(60,"正在识别近 14 天的事件与情绪")
    articles={}
    for v in data["texts"]:
        pub=timestamp(v["published_at"])
        lookback=30 if v["source"].endswith("announcement") else 14
        if (now-timedelta(days=lookback)<=pub<=now and timestamp(v["seen_at"])<=now
                and timestamp(v["version_effective_at"])<=now):
            key=feed.canonical(v["url"])
            priority=(v["body_kind"]=="body",v["version_effective_at"])
            if key not in articles or priority>articles[key][0]:
                articles[key]=(priority,v)
    events=[]
    extractor=research_events.Extractor(3 if req.llm and not req.offline else 0)
    for _,v in sorted(articles.values(),key=lambda item:item[1]["published_at"],reverse=True):
        if timestamp(v["published_at"])<now-timedelta(days=14):
            continue
        candidates,_=extractor(v,code,data["names"][code])
        events.extend(signals.enrich(e,now.isoformat()) for e in candidates)
    events=research_events.dedup(fb.distinct_events(events))
    if extractor.stats["failed"]:
        notes.append("LLM 暂不可用或未通过证据校验，保留规则结果")
    evidence=[{k:e.get(k) for k in ("type","label","quote","published_at","url","sentiment","extractor")}
              for e in sorted(events,key=lambda e:e["effective_weight"],reverse=True)[:8]]
    docs=[{k:v[k] for k in ("source","title","url","published_at","body_kind")} for _,v in articles.values()]
    docs.sort(key=lambda v:v["published_at"],reverse=True)
    last=data["bars"][code][-1]
    window=data["sessions"][:data["sessions"].index(data["end"])+1][-250:]
    have=sum(1 for r in data["bars"][code] if r["trade_date"]>=window[0])
    if have<250 or not data["bars"]["benchmark"]:
        return dict(code=code,name=data["names"][code],end=data["end"],close=last["close"],
                    as_of=now.isoformat(),model="仅行情与资讯",p=None,p0=None,
                    sentiment=signals.aggregate(events)["S"],events=len(events),signal="NONE",
                    reason=f"已取得 {have}/250 根预热日线，暂不生成预测",notes=notes,
                    articles=docs,evidence=evidence,llm=dict(extractor.stats),source=last["source"])
    value=replay.inputs(dict(data,texts=[]),code,data["end"],device="cuda",allow_mixed=True)
    progress(75,"正在计算未来五日走势")
    forecast=None
    if req.mode!="analog":
        inputs=bulk_paths.features(value)
        key=store.digest([inputs["input_hash"],91000,kit_adapter.MODEL_VERSION])
        try:
            with gpu:
                with closing(fb.db()) as db:
                    hit=db.execute("SELECT 1 FROM path_cache WHERE id=?",(key,)).fetchone()
                if not hit and (bulk_paths.automatic() or req.mode=="kit"):
                    out=kit_adapter.infer(inputs,91000)
                    kit_adapter.validate(inputs,out,91000)
                    if out["model_version"]!=kit_adapter.MODEL_VERSION or out["device"]!="cuda":
                        raise ValueError("KiT 版本或设备不一致")
                    replay.put("path_cache",key,out)
                    hit=True
                if hit:
                    forecast=fb.cached_kit(value,{key})
        except Exception:
            logging.exception("On-demand inference failed")
        if not forecast:
            if req.mode=="kit":
                raise ValueError("KiT 不可用，请检查本地模型或改用相似行情")
            notes.append("KiT 不可用，使用相似行情")
    model="KiT" if forecast else "相似行情"
    forecast=forecast or fb.analog(value["bars"])
    calc=signals.fuse(forecast,signals.aggregate(events),5)
    snapshot=dict(calc,bar=value["bars"][-1],date=data["end"],sigma=forecast["sigma"])
    decision=decide([snapshot],Config(code=code))
    if data["end"]!=data["sessions"][-1] or (now.date()-date.fromisoformat(data["end"])).days>4:
        decision=dict(signal="HOLD",reason="行情滞后，暂停开仓")
    return dict(code=code,name=data["names"][code],end=data["end"],close=value["anchor_close"],
                as_of=now.isoformat(),input_hash=value["input_hash"],model=model,p=calc["p"],p0=calc["p0"],sentiment=calc["S"],
                events=len(events),signal=decision["signal"],reason=decision["reason"],notes=notes,
                articles=docs,evidence=evidence,llm=dict(extractor.stats),source=value["source"])


def backtest(data,req,actions,notes,progress):
    code=req.code
    key=store.digest(data)[:32]
    unresolved=[r["trade_date"] for r in data["bars"][code] if data["start"]<=r["trade_date"]<=data["end"]
                and r.get("corporate_action")=="unknown"]
    if unresolved:
        with closing(fb.db()) as db:
            overlay=fb.market_data.overlay(db)
        provided=set(actions)|set(fb.market_data.local_actions())|set(dict(feed.previous_actions()))
        provided.update((c,a["ex"]) for c,a in feed.announcements())
        missing=[day for day in unresolved if (code,day) not in provided and not overlay.get((code,day),{}).get("action")]
        if missing:
            raise ValueError("权益日历缺失，请联网补采 "+", ".join(missing[:5]))
    if req.mode=="kit":
        progress(51,"正在逐日补算 KiT，已完成的路径可复用")
        key=hs.save(data)["id"]
        with gpu:
            bulk_paths.warm(key,codes=[code],progress=lambda n,total:progress(
                51+int(20*n/total),f"KiT 已完成 {n}/{total}"))
    with closing(fb.db()) as db:
        keys={r[0] for r in db.execute("SELECT id FROM path_cache")} if req.mode!="analog" else set()
        remote=fb.market_data.overlay(db)
    extractor=research_events.Extractor(6 if req.llm and not req.offline else 0)
    output=fb.assemble(data,key,keys,remote,actions=actions,extractor=extractor,
                       progress=lambda n,total:progress(72+int(23*n/total),f"逐日对齐行情与事件 {n}/{total}"))
    if req.llm:
        notes.append(f"LLM 请求 {extractor.stats['requests']} 次，采纳 {extractor.stats['accepted']} 条，失败 {extractor.stats['failed']} 次")
    full=len(output["kit"][code])==len(output["analog"][code])
    if req.mode=="kit" and not full:
        raise ValueError("KiT 路径不完整，请重试续算")
    mode="kit" if full else "analog"
    rows=output[mode][code]
    unknown=[r["date"] for r in rows if fb.market_data.unresolved(r["bar"])]
    if unknown:
        raise ValueError("权益明细尚未核实，请补采或避开 "+", ".join(unknown[:5]))
    if any(r["bar"].get("action",{}).get("estimated_payment") for r in rows):
        notes.append("部分现金分红按除息日模拟到账")
    if any(not r["bar"].get("upper") and not r["bar"].get("estimated_limits") for r in rows):
        notes.append("部分交易日缺少限价，普通模式未验证这些日期的涨跌停")
    texts=data["texts"]
    docs=Counter("公告" if v["source"].endswith("announcement") else "新闻"
                 for v in {feed.canonical(v["url"]):v for v in texts}.values())
    info=dict(dataset=key,documents={k:docs[k] for k in ("新闻","公告")},notes=notes,
              versions=len(texts),bodies=sum(x["body_kind"]=="body" for x in texts))
    progress(96,"正在模拟成交并核对收益")
    b=fb.publish(mode,output[mode],info,custom=True)
    return dict(batch=b["id"],code=code,name=data["names"][code],mode=mode,start=b["start"],
                end=b["end"],notes=notes,**b["stocks"][code])


def execute(job,req):
    def update(n,message,status="running",result=None):
        payload=json.dumps(result,ensure_ascii=False,allow_nan=False) if result else None
        with closing(database()) as db,db:
            db.execute("UPDATE demand_jobs SET updated=?,progress=?,message=?,status=?,result=? WHERE id=?",
                       (time.time(),n,message,status,payload,job))
    try:
        with locks[int(req.code)%len(locks)]:
            data,actions,notes=gather(req,update)
            result=backtest(data,req,actions,notes,update) if req.start else latest(data,req,notes,update)
            update(100,"已完成","done",result)
    except ValueError as exc:
        update(100,str(exc)[:240],"failed")
    except Exception:
        logging.exception("On-demand analysis failed")
        update(100,"分析失败，请检查数据源和模型环境","failed")


@router.post("/jobs",status_code=202)
def submit(req: Query):
    fingerprint=store.digest([research_events.VERSION,req.model_dump(mode="json")])
    now=time.time()
    ttl=900 if req.start else 180
    with closing(database()) as db,db:
        db.execute("BEGIN IMMEDIATE")
        prior=db.execute("""SELECT id FROM demand_jobs WHERE fingerprint=? AND
            ((status IN ('running','queued') AND updated>?) OR (status='done' AND updated>?))
            ORDER BY updated DESC LIMIT 1""",(fingerprint,now-21600,now-ttl)).fetchone()
        if prior:
            return dict(id=prior[0],reused=True)
        if db.execute("SELECT count(*) FROM demand_jobs WHERE status IN ('running','queued') AND updated>?",(now-21600,)).fetchone()[0]>=32:
            raise HTTPException(429,"任务较多，请稍后再试")
        job=uuid.uuid4().hex
        db.execute("INSERT INTO demand_jobs VALUES(?,?,?,?,?,?,NULL)",(job,fingerprint,now,"queued",0,"等待运行"))
    workers.submit(execute,job,req)
    return dict(id=job,reused=False)


@router.get("/jobs/{job}")
def status(job:str):
    with closing(database()) as db:
        row=db.execute("SELECT id,updated,status,progress,message,result FROM demand_jobs WHERE id=?",(job,)).fetchone()
    if not row:
        raise HTTPException(404,"任务不存在或已清理")
    return {**dict(row),"result":json.loads(row["result"]) if row["result"] else None}
