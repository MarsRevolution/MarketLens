"""Independent historical dataset and replay APIs."""
import csv
import io
import json
from datetime import date
from typing import Literal
from contextlib import closing
from fastapi import APIRouter, BackgroundTasks, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from app.analysis import history_store as hs, history_import, kit_adapter, replay, replay_evaluate, signals, store
from app.providers import market_bars

router = APIRouter(prefix="/api/backtests")


class Collect(BaseModel):
    codes: list[str] = Field(min_length=1,max_length=30)
    start: date
    end: date


class Batch(BaseModel):
    dataset_id: str
    codes: list[str] = Field(default_factory=list,max_length=30)
    stride: int = Field(default=5,ge=1,le=250)
    limit_per_stock: int = Field(default=3,ge=1,le=1000)
    lookback: int = Field(default=14,ge=1,le=30)
    seed: int = Field(default=91000,ge=0,le=2**32-1)
    device: Literal["auto","cpu","cuda"] = Field(default_factory=kit_adapter.default_device)
    use_llm: bool = False


def require(key):
    value = replay.status(key)
    if value is None:
        raise HTTPException(404,detail={"message":"Backtest not found"})
    return value


@router.get("/datasets")
def datasets():
    return hs.list_datasets()


@router.post("/datasets")
def dataset(body: dict):
    try:
        return hs.save(body)
    except (KeyError,ValueError,TypeError) as exc:
        raise HTTPException(422,detail={"message":str(exc)}) from exc


@router.post("/datasets/collect")
def collect(body: Collect):
    import re
    if body.start > body.end or any(not re.fullmatch(r"\d{6}", c) for c in body.codes):
        raise HTTPException(422,detail={"message":"Invalid stock codes or dates"})
    try:
        return history_import.collect(body.codes,body.start.isoformat(),body.end.isoformat())
    except (ValueError,KeyError,TypeError) as exc:
        raise HTTPException(422,detail={"message":str(exc)}) from exc


@router.get("/datasets/{key}")
def get_dataset(key: str):
    value = hs.read(key)
    if value is None:
        raise HTTPException(404)
    return {"id":key,"coverage":hs.coverage(value),"start":value["start"],"end":value["end"],"errors":value["collection_errors"]}


@router.get("")
def batches():
    with closing(hs.db()) as conn:
        keys=[r["id"] for r in conn.execute("SELECT id FROM batches ORDER BY rowid DESC")]
    return [replay.status(k) for k in keys]


def enqueue(key, background, retry=False):
    current=require(key)
    if current["status"] in ("queued","running","completed"):
        return current
    with closing(hs.db()) as conn,conn:
        cursor=conn.execute("UPDATE batches SET status='queued',updated_at=? WHERE id=? AND status IN ('paused','interrupted','completed_with_errors')",(store.utc(market_bars.clock()),key))
        if cursor.rowcount:
            background.add_task(replay.run,key)
    return require(key)


@router.post("",status_code=202)
def submit(body: Batch, background: BackgroundTasks):
    try:
        key=replay.create(body.model_dump())
    except ValueError as exc:
        raise HTTPException(422,detail={"message":str(exc)}) from exc
    return enqueue(key,background)


@router.get("/{key}")
def status(key: str):
    return require(key)


@router.post("/{key}/pause")
def pause(key: str):
    current=require(key)
    if current["status"] in ("running","queued"):
        replay.set_status(key,"paused")
    return require(key)


@router.post("/{key}/resume",status_code=202)
def resume(key: str, background: BackgroundTasks):
    return enqueue(key,background,True)


@router.get("/{key}/samples")
def samples(key: str):
    require(key)
    return [{"id":s["id"],"code":s["input"]["code"],"anchor_ts":s["input"]["anchor_ts"],
             "events":len(s["input"]["events"]),"outcome":s["outcome"],
             "horizons":{h:v["calculation"] for h,v in s["prediction"]["horizons"].items()}} for s in replay.samples(key)]


@router.get("/{key}/samples/{sample_id}")
def sample(key: str,sample_id: str):
    require(key)
    value=next((s for s in replay.samples(key) if s["id"]==sample_id),None)
    if value is None: raise HTTPException(404)
    return value


@router.post("/{key}/samples/{sample_id}/simulate")
def simulate(key: str,sample_id: str,body: dict):
    value=sample(key,sample_id)
    h=str(body.get("horizon",20))
    refs=body.get("event_ids",[])
    events={e["ref"]:e for e in value["input"]["events"]}
    if h not in value["prediction"]["horizons"] or not isinstance(refs,list) or len(set(refs))!=len(refs) or not set(refs)<=events.keys():
        raise HTTPException(422)
    original=value["prediction"]["horizons"][h]
    calc=signals.fuse(original["kit"],signals.aggregate([events[r] for r in refs]),int(h))
    return {"calculation":calc,"delta_pp":100*(calc["p"]-original["calculation"]["p"]),"path_hash":value["prediction"]["path_hash"]}


@router.get("/{key}/metrics")
def metrics(key: str):
    require(key)
    return replay_evaluate.report(key)


@router.get("/{key}/export")
def export(key: str, format: Literal["json","csv","html"]="json"):
    job=require(key)
    rows=replay.samples(key)
    report=replay_evaluate.report(key)
    headers={"Content-Disposition":f'attachment; filename="marketlens-{key}.{format}"'}
    if format=="json":
        return Response(store.encode({"job":job,"samples":rows,"metrics":report}),media_type="application/json",headers=headers)
    if format=="html":
        from html import escape
        return Response("<!doctype html><meta charset=utf-8><title>MarketLens Historical Replay</title><h1>MarketLens Historical Replay</h1><pre>"+escape(json.dumps(report,ensure_ascii=False,indent=2))+"</pre>",media_type="text/html",headers=headers)
    buffer=io.StringIO()
    writer=csv.writer(buffer)
    writer.writerow(["sample_id","code","anchor","horizon","p0","p","news_pp","label","actual_return","excluded_reason","path_hash"])
    for s in rows:
        for h,p in s["prediction"]["horizons"].items():
            o=s["outcome"].get(h,{})
            c=p["calculation"]
            writer.writerow([s["id"],s["input"]["code"],s["input"]["anchor_ts"],h,c["p0"],c["p"],c["news_pp"],o.get("label"),o.get("actual_return"),o.get("reason"),s["prediction"]["path_hash"]])
    return Response("\ufeff"+buffer.getvalue(),media_type="text/csv",headers=headers)
