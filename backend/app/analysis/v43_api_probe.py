"""Two bounded, synthetic probes for the configured Responses API.

Stops immediately on access errors; does not rotate credentials, change the
endpoint, or send any historical document. No response text is printed.
"""
import json
from urllib.parse import urlsplit
from urllib.request import Request
from . import llm_v43 as llm, openai_debate as api, store


def main():
    try:
        endpoint=api.endpoint(); api.credential()
        print('Configured host:',urlsplit(endpoint).hostname,'path:',urlsplit(endpoint).path,'model:',api.MODEL,flush=True)
    except Exception as exc:
        print('Configuration unavailable:',type(exc).__name__,flush=True); return 1
    try:
        payload={'model':api.MODEL,'store':False,'max_output_tokens':100,'input':'Reply with OK. This is a connectivity test.'}
        req=Request(endpoint,data=store.encode(payload).encode(),headers={'Authorization':'Bearer '+api.credential(),'Content-Type':'application/json'})
        with api._open(req,timeout=30) as res: data=json.load(res)
        if not isinstance(data,dict) or 'output' not in data: raise ValueError('unexpected_response_format')
        print('Plain Responses request: accepted',flush=True)
    except Exception as exc:
        print('Plain Responses request:',json.dumps(llm.error_details(exc)),flush=True); return 2
    version={'title':'测试公司签订采购合同','clean_content':'测试公司签订采购合同10亿元。','published_at':'2026-01-05T08:00:00+08:00',
             'seen_at':'2026-01-05T09:00:00+08:00','time_precision':'minute','source':'eastmoney_news','body_kind':'body',
             'version_id':'synthetic','intel_id':'synthetic','body_hash':'synthetic','url':'https://example.com/synthetic'}
    try:
        raw=llm.request(version,'600000','测试公司'); events,rejects=llm.checked(raw,version,'600000','测试公司')
        print('V4.3 structured request: accepted; verified synthetic events:',len(events),'rejected:',len(rejects),flush=True)
        if not events: print('Structured interface reachable but synthetic extraction not validated.',flush=True); return 3
    except Exception as exc:
        print('V4.3 structured request:',json.dumps(llm.error_details(exc)),flush=True); return 3
    return 0


if __name__=='__main__': raise SystemExit(main())
