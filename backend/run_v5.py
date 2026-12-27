"""Local single-origin MarketLens launcher for course demonstrations."""
from pathlib import Path

import uvicorn
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.main import app

WEB = Path(__file__).resolve().parents[1] / "frontend"


@app.get("/market", include_in_schema=False)
@app.get("/watchlist", include_in_schema=False)
@app.get("/stock/{code}", include_in_schema=False)
@app.get("/forecast", include_in_schema=False)
@app.get("/experiments", include_in_schema=False)
@app.get("/strategy", include_in_schema=False)
def frontend():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("<head>", '<head><script>window.MARKETLENS_API_BASE="/api"</script>', 1))


app.mount("/", StaticFiles(directory=WEB), name="frontend")


if __name__ == "__main__":
    print("MarketLens V5  http://127.0.0.1:18174/strategy", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=18174)
