import os
import threading

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.analysis import jobs as analysis_jobs
from app.providers.intel import community_refresh_loop, refresh_loop, restore_community_cache
from app.providers.watch_polling import watch_refresh_loop
from app.routers.api import router
from app.routers.forecasts import router as forecast_router
from app.routers.backtests import router as backtest_router

app = FastAPI(title="MarketLens API", version="1.0.0")
origins = [item.strip() for item in os.getenv("ALLOWED_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173").split(",") if item.strip()]
app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False, allow_methods=["GET", "POST"], allow_headers=["*"])
app.include_router(router)
app.include_router(forecast_router)
app.include_router(backtest_router)


@app.on_event("startup")
def start_intel_refresh():
    if not getattr(app.state, "intel_refresh_started", False):
        from app.analysis import history_store
        from contextlib import closing
        with closing(history_store.db()) as conn, conn:
            from datetime import timedelta
            from app.analysis import store
            from app.providers import market_bars
            conn.execute("UPDATE batches SET status='interrupted' WHERE status IN ('queued','running') AND julianday(updated_at) < julianday(?)", (store.utc(market_bars.clock()-timedelta(minutes=20)),))
        restore_community_cache()
        threading.Thread(target=refresh_loop, name="market-intel-refresh", daemon=True).start()
        threading.Thread(target=community_refresh_loop, name="market-community-refresh", daemon=True).start()
        threading.Thread(target=watch_refresh_loop, name="watchlist-intel-refresh", daemon=True).start()
        if os.getenv("ANALYSIS_ENABLED", "1") == "1":
            threading.Thread(target=analysis_jobs.refresh_loop, name="analysis-close-refresh", daemon=True).start()
        app.state.intel_refresh_started = True


@app.get("/", include_in_schema=False)
def api_home():
    return {"service": app.title, "docs": "/docs", "health": "/api/health"}


@app.exception_handler(RequestValidationError)
async def validation_error(_request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"error": {"code": "INVALID_PARAMS", "message": "请求参数无效", "details": jsonable_encoder(exc.errors())}})


@app.exception_handler(StarletteHTTPException)
async def http_error(_request: Request, exc: StarletteHTTPException):
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    code = detail.get("code", "ROUTE_NOT_FOUND" if exc.status_code == 404 else "INVALID_PARAMS")
    message = detail.get("message", "接口路径不存在" if exc.status_code == 404 else "请求参数无效")
    return JSONResponse(status_code=exc.status_code, content={"error": {"code": code, "message": message}})


@app.exception_handler(Exception)
async def unexpected_error(_request: Request, _exc: Exception):
    return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL_ERROR", "message": "服务暂时不可用"}})


@app.exception_handler(500)
async def server_error(_request: Request, _exc):
    return JSONResponse(status_code=500, content={"error": {"code": "INTERNAL_ERROR", "message": "服务暂时不可用"}})
