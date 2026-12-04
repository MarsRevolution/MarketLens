"""Print real raw A-share news articles and save the collected records."""
import argparse
import json
from pathlib import Path
import sys


def main() -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent / "backend"))
    from app.providers import intel

    parser = argparse.ArgumentParser(description="抓取真实场外资讯，打印新闻正文并去重入库。")
    parser.add_argument("code", help="六位股票代码，例如 600519")
    parser.add_argument("--limit", type=int, default=30, choices=range(10, 51), metavar="10-50")
    args = parser.parse_args()
    code = intel.stock_code(args.code)
    if not code:
        parser.error("请输入六位股票代码")

    items, errors = intel.collect_items(code, args.limit)
    seen = set()
    for item in items:
        if item.get("body_kind") != "body" or not all(item.get(key) for key in ("title", "published_at", "url")):
            continue
        if item["url"] in seen:
            continue
        seen.add(item["url"])
        print(json.dumps({"stock_code": code, **item}, ensure_ascii=False))

    summary = intel.save_items(code, items, errors)
    print(json.dumps({**summary, "full_articles": len(seen)}, ensure_ascii=False), file=sys.stderr)
    if len(seen) < 10:
        print("本次少于 10 条可核验全文，请查看来源错误并重试。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
