"""Recover historical publisher texts without altering original dataset versions."""
import argparse
from collections import Counter
from datetime import timedelta
import re
import time
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from app.providers import intel, market_bars
from . import history_store as hs, history_news
from .align import timestamp


def announcement_body(candidate, name):
    import pypdfium2 as pdfium
    url = urlsplit(candidate["url"])
    match = re.fullmatch(r"/finalpage/(\d{4}-\d{2}-\d{2})/\d+\.pdf", url.path, re.I)
    if url.scheme != "https" or url.hostname != "static.cninfo.com.cn" or not match:
        raise ValueError("Not a dated original CNInfo PDF")
    published = timestamp(candidate["published_at"])
    if abs((timestamp(match[1]).date()-published.date()).days)>1:
        raise ValueError("PDF URL date differs from metadata")
    with urlopen(Request(candidate["url"], headers=intel.HEADERS), timeout=20) as response:
        if response.geturl()!=candidate["url"]:
            raise ValueError("Unexpected PDF redirect")
        raw=response.read(35_000_001)
    if len(raw)>35_000_000 or not raw.startswith(b"%PDF-"):
        raise ValueError("Not a supported PDF")
    doc=pdfium.PdfDocument(raw)
    try:
        pages=[]
        for page in doc:
            try:
                tp=page.get_textpage()
                try: pages.append(tp.get_text_range())
                finally: tp.close()
            finally: page.close()
    finally: doc.close()
    body="\n".join(pages).strip()
    compact=re.sub(r"\s+", "", body)
    if len(compact)<80 or not (candidate["code"] in compact or (name and name in compact)):
        raise ValueError("PDF text missing or issuer not identifiable")
    now=market_bars.clock()
    inferred=max(published.replace(hour=0,minute=0,second=0,microsecond=0),timestamp(match[1]))+timedelta(days=1)
    if inferred>now: raise ValueError("PDF availability after retrieval")
    return {**candidate,"body_kind":"body","clean_content":body,"seen_at":now.isoformat(),
            "version_effective_at":now.isoformat(),"verified_original":False,
            "verification":"Dated CNInfo PDF, issuer matched; fetched retrospectively; historical version not certified",
            "reconstructed_available_at":inferred.isoformat()}


def backfill(dataset_id, limit=None):
    data=hs.read(dataset_id)
    if data is None: raise ValueError("Dataset not found")
    done={(t["code"],t["url"]) for t in data["texts"] if t.get("reconstructed_available_at")}
    errors=[]
    existing={(t["code"],t["url"]) for t in data["texts"]}
    # Date keywords are a discovery hint; only publisher dates passing explicit range filters count.
    months=sorted({d[:7] for d in data["sessions"] if data["start"]<=d<=data["end"]})
    counts=Counter(t["published_at"][:7] for t in data["texts"] if t["source"]=="eastmoney_news" and t.get("reconstructed_available_at"))
    consecutive_discovery=0
    for month in sorted(months,key=lambda m:counts[m]):
        for code in data["codes"]:
            name=data["names"].get(code,code)
            query=f"{name} {month[:4]}年{int(month[5:])}月"
            try:
                rows=intel._eastmoney_news(query,60,sort="相关度")
                consecutive_discovery=0
                found=0
                for row in rows:
                    pub,precision=intel._publication(row.get("publication_raw"),"eastmoney_news")
                    url=row.get("url","")
                    if not pub or pub[:7]!=month or not data["start"]<=pub[:10]<=data["end"] or (code,url) in existing: continue
                    try: history_news.article_url(url)
                    except ValueError: continue
                    title=intel.clean_text(row["title"])
                    if name not in title and code not in title: continue
                    now=market_bars.clock().isoformat()
                    data["texts"].append(dict(code=code,title=title,clean_content=intel.clean_text(row["raw_content"]),
                            body_kind=row["body_kind"],source="eastmoney_news",url=url,published_at=pub,
                            seen_at=now,version_effective_at=now,time_precision=precision,verified_original=False,
                            verification="Search metadata only; publisher body pending"))
                    existing.add((code,url)); found+=1
                print(month,code,"new candidates",found,flush=True)
            except Exception as exc:
                consecutive_discovery+=1
                errors.append(dict(code=code,source="news_month",month=month,error=str(exc)[:300]))
                print(month,code,str(exc)[:150],flush=True)
                if consecutive_discovery>=3:
                    break
            time.sleep(.25)
        if consecutive_discovery>=3: break
    data["collection_errors"].extend(errors)
    data_id=hs.save(data)["id"]
    print("Discovery checkpoint",data_id,flush=True)
    candidates=[t for t in data["texts"] if (t["code"],t["url"]) not in done and
                ((t["source"]=="cninfo_announcement" and t["body_kind"]=="title") or
                 (t["source"]=="eastmoney_news" and t["body_kind"] in ("title","summary")))]
    candidates=list({(t["code"],t["url"]):t for t in candidates}.values())
    # Interleave sources so a limited run tests both publisher endpoints.
    news=[t for t in candidates if t["source"]=="eastmoney_news"]
    pdfs=[t for t in candidates if t["source"]=="cninfo_announcement"]
    candidates=[t for i in range(max(len(news),len(pdfs)))
                for group in (news,pdfs) for t in group[i:i+1]]
    if limit: candidates=candidates[:limit]
    good=0; consecutive=0
    for i,t in enumerate(candidates,1):
        try:
            value=announcement_body(t,data["names"].get(t["code"],"")) if t["source"]=="cninfo_announcement" else history_news.fetch(t)
            data["texts"].append(value); good+=1; consecutive=0
        except Exception as exc:
            consecutive+=1
            data["collection_errors"].append(dict(code=t["code"],source="backfill_body",url=t["url"],error=str(exc)[:300]))
            if i<=5: print(t["url"],str(exc)[:200],flush=True)
        if i%20==0:
            print(i,len(candidates),"success",good,"checkpoint",hs.save(data)["id"],flush=True)
        if consecutive>=10: break
        time.sleep(.25)
    result=hs.save(data)
    print("Final dataset",result["id"],"new bodies",good,flush=True)
    for source in ("eastmoney_news","cninfo_announcement"):
        bodies={(t["code"],t["url"]) for t in data["texts"] if t["source"]==source and t["body_kind"]=="body"}
        total={(t["code"],t["url"]) for t in data["texts"] if t["source"]==source}
        print(source,"body coverage",len(bodies),"/",len(total),flush=True)
    return result


if __name__=="__main__":
    p=argparse.ArgumentParser(); p.add_argument("dataset_id"); p.add_argument("--limit",type=int)
    a=p.parse_args(); backfill(a.dataset_id,a.limit)
