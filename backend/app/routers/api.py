import re

from fastapi import APIRouter, HTTPException, Query

from app.providers import mock

router = APIRouter(prefix="/api")
RANGES = {"1M", "3M", "1Y"}


def validate_range(range_: str) -> str:
    if range_ not in RANGES:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "range 必须为 1M、3M 或 1Y"})
    return range_


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/stocks/search")
def search_stocks(q: str = Query(min_length=1, max_length=32), limit: int = Query(default=8, ge=1, le=20)):
    if not q.strip():
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "q 去除空格后不能为空"})
    return {"items": mock.search(q, limit)}


@router.get("/stocks/{code}/history")
def stock_history(code: str, range: str = "1M"):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    selected_range = validate_range(range)
    result = mock.history(code, selected_range)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    return result


@router.get("/stocks/{code}")
def stock_quote(code: str):
    if not re.fullmatch(r"\d{6}", code):
        raise HTTPException(status_code=422, detail={"code": "INVALID_PARAMS", "message": "股票代码必须为六位数字"})
    result = mock.quote(code)
    if result is None:
        raise HTTPException(status_code=404, detail={"code": "STOCK_NOT_FOUND", "message": "未找到股票"})
    return result


@router.get("/market/overview")
def market_overview(range: str = "1M"):
    return mock.overview(validate_range(range))
