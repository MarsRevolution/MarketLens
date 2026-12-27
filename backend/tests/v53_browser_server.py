"""Local browser acceptance on a disposable backup. No services or schedulers are started."""
import os
import sys
from pathlib import Path

import uvicorn
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

sys.path.insert(0,"backend")
sandbox = Path(".cache/v53")
os.environ["INTEL_DB_PATH"] = str(sandbox/"intel.db")
from app.analysis import history_store
from app.main import app

history_store.DB_PATH = Path(os.getenv("MARKETLENS_TEST_DB", sandbox/"lab.db"))
if not history_store.DB_PATH.is_file() or history_store.DB_PATH.samefile("marketlens_history.db"):
    raise RuntimeError("A separate .cache/v53/lab.db copy is required")


@app.get("/strategy")
@app.get("/paper")
@app.get("/risks")
def entry():
    html = Path("frontend/index.html").read_text("utf8")
    return HTMLResponse(html.replace("<head>",'<head><script>window.MARKETLENS_API_BASE="/api"</script>'))


app.mount("/",StaticFiles(directory="frontend"))
if __name__=="__main__":
    uvicorn.run(app,host="127.0.0.1",port=18753,lifespan="off")
