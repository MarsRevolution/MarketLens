from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


ROOT = Path(__file__).resolve().parent


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        if self.path.split("?", 1)[0] in ("/", "/market", "/watchlist", "/experiments", "/forecast", "/strategy", "/paper", "/risks") or self.path.startswith("/stock/"):
            self.path = "/index.html"
        super().do_GET()


if __name__ == "__main__":
    print("MarketLens 前端已启动: http://localhost:5173")
    ThreadingHTTPServer(("0.0.0.0", 5173), Handler).serve_forever()
