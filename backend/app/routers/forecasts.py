"""Forecast submission, replay, evidence, and simulations."""
import re
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import AwareDatetime, BaseModel, Field

from app.analysis import experiments, forecast, jobs, kit_adapter, openai_debate, store
from app.analysis.align import timestamp
from app.providers import market_bars

router = APIRouter(prefix="/api")


class ForecastRequest(BaseModel):
    anchor_ts: AwareDatetime | None = None
    interval: Literal["1d"] = "1d"
    history: Literal[250] = 250
    horizon: Literal[20] = 20
    n_paths: Literal[16] = 16
    seed: int = Field(default=91000, ge=0, le=2**32 - 1)
    mode: Literal["frozen", "reconstructed"] = "frozen"
    device: Literal["auto", "cpu", "cuda"] = Field(default_factory=kit_adapter.default_device)


class Simulation(BaseModel):
    event_ids: list[str] = Field(max_length=500)


def error(status, code, message):
    return HTTPException(status, detail={"code": code, "message": message})


def report(run_id):
    value = forecast.read(run_id)
    if value is None:
        raise error(404, "FORECAST_NOT_FOUND", "预测报告不存在")
    return value


@router.post("/stocks/{code}/forecasts", status_code=202)
def submit(code: str, body: ForecastRequest, background: BackgroundTasks):
    if not re.fullmatch(r"[0-9]{6}", code):
        raise error(422, "INVALID_PARAMS", "证券代码必须为六位数字")
    if body.anchor_ts is not None and body.anchor_ts > market_bars.clock():
        raise error(422, "INVALID_PARAMS", "预测锚点不能晚于当前时间")
    if body.mode == "reconstructed" and body.anchor_ts is None:
        raise error(422, "INVALID_PARAMS", "事后重建需要显式提交预测锚点")
    request = body.model_dump(mode="json")
    if body.anchor_ts is not None:
        request["anchor_ts"] = timestamp(body.anchor_ts.isoformat()).isoformat()
    job, started = jobs.claim("forecast", code, store.digest(request))
    if started:
        background.add_task(forecast.run, job, request)
    return {"job_id": job["id"], "status": job["status"], "forecast_id": job.get("forecast_id")}


@router.get("/forecasts/{run_id}")
def get_forecast(run_id: str):
    return report(run_id)


@router.get("/stocks/{code}/forecasts/latest")
def latest_forecast(code: str):
    return forecast.latest_for_code(code)


@router.get("/forecasts/{run_id}/evidence/{ref}")
def evidence(run_id: str, ref: str):
    value = report(run_id)
    if ref == "K1":
        return {key: value[key] for key in ("kit", "calculation", "input_hash", "path_hash", "model")}
    event = next((e for e in value["events"] if e["ref"] == ref), None)
    if event is None:
        raise error(404, "EVIDENCE_NOT_FOUND", "预测证据不存在")
    return {"event": event, "version": store.version(event["version_id"])}


@router.post("/forecasts/{run_id}/simulate")
def simulate(run_id: str, body: Simulation):
    value = report(run_id)
    try:
        return forecast.simulate(value, body.event_ids)
    except ValueError as exc:
        raise error(422, "INVALID_PARAMS", str(exc)) from exc


@router.post("/forecasts/{run_id}/debate")
def debate(run_id: str):
    value = report(run_id)
    try:
        return openai_debate.build(value)
    except openai_debate.Unavailable as exc:
        raise error(503, "LLM_UNAVAILABLE", str(exc)) from exc


@router.get("/experiments/{experiment_id}")
def experiment(experiment_id: str):
    value = experiments.run() if experiment_id == "latest" else experiments.get(experiment_id)
    if value is None:
        raise error(404, "EXPERIMENT_NOT_FOUND", "实验结果不存在")
    return value


@router.get("/forecasts/{run_id}/graph")
def graph(run_id: str):
    value = report(run_id)
    nodes = [{"id": "K1", "type": "kit"}, {"id": "P", "type": "fusion"}]
    edges = [{"from": "K1", "to": "P", "relation": "盘面输入"}]
    for event in value["events"]:
        ref = event["ref"]
        nodes.extend([{"id": "source-" + ref, "type": "source", "title": event["title"], "ref": ref},
                      {"id": ref, "type": "event", "title": event["label"], "ref": ref}])
        edges.extend([{"from": "source-" + ref, "to": ref, "relation": "原文抽取"},
                      {"from": ref, "to": "P", "relation": "加权输入", "weight": event["effective_weight"]}])
    return {"nodes": nodes, "edges": edges, "quadrant": value["calculation"]["quadrant"]}
