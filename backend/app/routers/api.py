import re

from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field

from app.providers import live, market_bars, p2_data
from app.providers import intel
from app.providers import watch_polling

router = APIRouter(prefix="/api")
RANGES = {"1M", "3M", "1Y"}


class IntelQuery(BaseModel):
    query: str = Field(min_length=1, max_length=80)


BrowserId = Annotated[str, Path(pattern=r"^[0-9a-f]{32}$")]


class IntelWatchlist(BaseModel):
    codes: list[Annotated[str, Field(pattern=r"^[0-9]{6}$")]]


def validate_range(range_: str) -> str:
    if range_ not in RANGES:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "range 必须为 1M、3M 或 1Y"})
    return range_


@router.get("/health")
def health():
    return {"status": "ok"}


@router.post("/intel/fetch")
def fetch_intel(body: IntelQuery):
    if not body.query.strip():
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "请输入股票代码或关键词"})
    return intel.fetch_with_search(body.query)


@router.get("/intel/watchlist/{client_id}")
def get_intel_watchlist(client_id: BrowserId):
    return watch_polling.watch_status(client_id)


@router.post("/intel/watchlist/{client_id}")
def set_intel_watchlist(client_id: BrowserId, body: IntelWatchlist):
    return watch_polling.replace_watchlist(client_id, body.codes)


@router.get("/intel/hotspots")
def get_hotspots(limit: int = Query(default=12, ge=1, le=30)):
    return intel.hotspots(limit)


@router.get("/community")
def get_community():
    return intel.cached_community()


@router.get("/intel/refresh-status")
def get_intel_refresh_status():
    return {**intel._refresh_state, "running": intel._refresh_lock.locked()}


@router.get("/intel")
def get_intel(query: str = Query(min_length=1, max_length=80), source: str = "all", sort: str = "time"):
    if source not in intel.SOURCES:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "不支持的信息来源"})
    if sort not in {"time", "hot"}:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "sort 必须为 time 或 hot"})
    return intel.list_items(query, source, sort)


@router.get("/stocks/search")
def search_stocks(q: str = Query(min_length=1, max_length=32), limit: int = Query(default=8, ge=1, le=20)):
    if not q.strip():
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "q 去除空格后不能为空"})
    return {"items": live.search(q, limit)}


@router.get("/stocks/{code}/history")
def stock_history(code: str, range: str = "1M"):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    selected_range = validate_range(range)
    result = live.history(code, selected_range)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    return result


@router.get("/stocks/{code}/bars")
def stock_bars(
    code: str,
    interval: str = "1d",
    range: str = "3M",
    trade_date: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    if interval not in {"1d", "5m"}:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "interval 必须为 1d 或 5m"})
    if interval == "1d" and (trade_date or range not in RANGES):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "日线 range 必须为 1M、3M 或 1Y"})
    if interval == "5m" and range != "3M":
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "分钟行情不支持 range 参数"})
    try:
        result = live.chart_bars(code, interval, range, trade_date)
    except market_bars.Unavailable as error:
        raise HTTPException(status_code=503, detail={"code": "UPSTREAM_UNAVAILABLE", "message": str(error)}) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": str(error)}) from error
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    return result


@router.get("/stocks/{code}/comparison")
def stock_comparison(code: str, range: str = "3M"):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    selected_range = validate_range(range)
    try:
        result = market_bars.comparison(code, selected_range)
    except market_bars.Unavailable as error:
        raise HTTPException(status_code=503, detail={"code": "UPSTREAM_UNAVAILABLE", "message": str(error)}) from error
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    return result


@router.get("/stocks/{code}/money-flow")
def stock_money_flow(code: str, range: str = "3M"):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    if not live._exchange(code):
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    selected_range = validate_range(range)
    try:
        result = p2_data.money_flow(code, selected_range)
    except p2_data.P2Unavailable as error:
        raise HTTPException(status_code=503, detail={"code": "UPSTREAM_UNAVAILABLE", "message": str(error)}) from error
    return result


@router.get("/stocks/{code}")
def stock_quote(code: str):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    result = live.quote(code)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    return result


@router.get("/market/overview")
def market_overview(range: str = "1M"):
    return live.overview(validate_range(range))
