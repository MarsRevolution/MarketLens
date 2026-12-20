"""Read-only source connectivity probe: DNS, HTTPS, and adapter availability."""
import concurrent.futures
import socket
from time import monotonic
from urllib.parse import urlsplit
from urllib.request import Request,urlopen

URLS={
 "sina_daily":"https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketData.getKLineData?symbol=sh600519&scale=240&ma=no&datalen=2",
 "eastmoney_daily":"https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=1.600519&klt=101&fqt=0&lmt=2&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57",
 "tencent_daily":"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh600519,day,,,2,",
 "cninfo":"https://www.cninfo.com.cn/",
 "control_baidu":"https://www.baidu.com/",
 "control_github":"https://github.com/"}

def probe(item):
    name,url=item
    start=monotonic()
    result={"source":name,"host":urlsplit(url).hostname}
    try:
        socket.getaddrinfo(result["host"],443)
    except OSError as exc:
        return {**result,"status":"dns_failure","error":str(exc),"elapsed_s":round(monotonic()-start,2)}
    try:
        with urlopen(Request(url,headers={"User-Agent":"Mozilla/5.0","Referer":"https://"+result["host"]+"/"}),timeout=8) as response:
            return {**result,"status":"http_reachable","http_status":response.status,
                    "bytes":len(response.read(256)),"elapsed_s":round(monotonic()-start,2)}
    except Exception as exc:
        return {**result,"status":"http_failure","error":str(exc),"elapsed_s":round(monotonic()-start,2)}

def diagnose():
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        rows=list(pool.map(probe,URLS.items()))
    return {"all_dns_failed":all(r["status"]=="dns_failure" for r in rows),"sources":rows}

if __name__=="__main__":
    import json
    print(json.dumps(diagnose(),ensure_ascii=False,indent=2))
