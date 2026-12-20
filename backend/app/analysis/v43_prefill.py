"""Bounded, diagnosable multi-event API prefill. No prices/labels are read."""
import argparse
from collections import Counter,defaultdict
from contextlib import closing
import json
from . import history_store as hs, extract as old, extract_v43 as scoped, llm_v43 as llm, store
from .v41_evaluate import ROOT

DEFAULT='b9ff75002542be27e8b605f799f02a44'


def eligible(data):
    by_doc={}
    for v in data['texts']:
        if not(v['verified_original'] or v.get('reconstructed_available_at')) or v['published_at'][:10]>data['end']: continue
        if old.SOURCE_WEIGHT.get(v['source'],0)<.8 or v['body_kind'] not in old.BODY_WEIGHT: continue
        identity=(v['code'],v['intel_id'])
        previous=by_doc.get(identity)
        if previous is None or old.BODY_WEIGHT[v['body_kind']]>old.BODY_WEIGHT[previous['body_kind']]: by_doc[identity]=v
    return list(by_doc.values())


def run(dataset,limit):
    data=hs.read(dataset)
    if data is None: raise ValueError('Missing dataset')
    docs=eligible(data); all_stats=Counter(); kinds_before=Counter(); kinds_after=Counter(); audit=[]; groups=defaultdict(list)
    with closing(hs.db()) as c: cached={r[0]:r[1] for r in c.execute('SELECT id,payload FROM event_cache')}
    for v in docs:
        code=v['code']; name=data['names'].get(code,code)
        before,_=old._extract_version(v,code,name); after,reasons=scoped.extract_version(v,code,name)
        all_stats.update(documents=1,before_mentions=len(before),after_events=len(after),before_event_docs=bool(before),after_event_docs=bool(after))
        kinds_before.update(e['type'] for e in before); kinds_after.update(e['type'] for e in after)
        audit.append({'version_id':v['version_id'],'code':code,'title':v['title'],'source':v['source'],'body_kind':v['body_kind'],
                      'before':len(before),'after':len(after),'exclusions':reasons})
        key=llm.cache_key(v,code)
        if key in cached:
            all_stats['cached']+=1
            try:
                events,_=llm.checked(json.loads(cached[key]),v,code,name)
                all_stats['cached_valid_events']+=len(events)
            except (ValueError,TypeError,KeyError): all_stats['invalid_cache']+=1
            continue
        priority=(len(before)-len(after),bool(before),v['body_kind']=='body')
        groups[(code,v['source'])].append((priority,v,code,name,key))
    for group in groups.values(): group.sort(key=lambda x:x[0],reverse=True)
    ordered=[item for i in range(max(map(len,groups.values()),default=0)) for key in sorted(groups) for item in groups[key][i:i+1]]
    result={'dataset':dataset,'version':llm.VERSION,'audit':dict(all_stats),'before_types':dict(kinds_before),'after_types':dict(kinds_after),
            'documents':audit,'attempts':[],'uncached':len(ordered)}
    path=ROOT/'docs'/'validation'/f'v43-extraction-audit-{dataset}.json'
    if path.exists():
        try: result['attempts']=json.loads(path.read_text(encoding='utf-8')).get('attempts',[])
        except (ValueError,OSError): pass
    def save(): path.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print('audit',dict(all_stats),'types before',dict(kinds_before),'types after',dict(kinds_after),flush=True); save()
    consecutive=0; new_valid_events=0
    for _,v,code,name,key in ordered[:limit]:
        entry={'version_id':v['version_id'],'code':code,'title':v['title']}
        try:
            raw=llm.request(v,code,name); events,rejects=llm.checked(raw,v,code,name)
            if raw['events'] and not events:
                entry.update(status='evidence_rejected',reasons=rejects); consecutive+=1
            elif not raw['events'] and not raw['no_event_reason'].strip():
                entry.update(status='missing_no_event_reason'); consecutive+=1
            else:
                with closing(hs.db()) as c,c: c.execute('INSERT OR IGNORE INTO event_cache VALUES (?,?)',(key,store.encode(raw)))
                entry.update(status='valid_events' if events else 'valid_no_event',accepted=len(events),rejected=len(rejects),reasons=rejects); consecutive=0
                new_valid_events+=len(events)
        except Exception as exc:
            entry['status']=llm.error_category(exc); entry['diagnostic']=llm.error_details(exc); consecutive+=1
        result['attempts'].append(entry); save()
        print('attempt',len(result['attempts']),entry['status'],entry.get('accepted',0),flush=True)
        if entry['status'] in ('http_401','http_403','http_404','http_429') or consecutive>=3: break
    result['available_valid_events']=all_stats['cached_valid_events']+new_valid_events
    save(); print('available valid events',result['available_valid_events'],'report',path,flush=True)
    return result['available_valid_events']


if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--dataset',default=DEFAULT); p.add_argument('--limit',type=int,default=0); p.add_argument('--require-events',action='store_true'); a=p.parse_args()
    if a.limit<0: p.error('limit must be nonnegative')
    count=run(a.dataset,a.limit)
    if a.require_events and not count:
        print('STOP: no validated LLM events. Fix API access before replaying.',flush=True)
        raise SystemExit(2)
