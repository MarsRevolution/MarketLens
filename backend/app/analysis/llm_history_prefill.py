"""Bounded historical LLM fallback prefill. Never reads price targets.

Only documents that the existing rule collector would pass to its fallback
are eligible. Errors are not cached as valid no-event judgments. The limit
counts actual uncached API requests; resume safely using the existing cache.
"""
import argparse
from collections import defaultdict, Counter
from contextlib import closing

from . import history_store as hs, llm_extract as llm, openai_debate, store
from .extract import _extract_version, SOURCE_WEIGHT, BODY_WEIGHT


def prefill(dataset,limit):
    data=hs.read(dataset)
    if data is None: raise ValueError('Missing dataset')
    candidates={}; groups=defaultdict(list)
    with closing(hs.db()) as c:
        cached={r[0] for r in c.execute('SELECT id FROM event_cache')}
    for v in data['texts']:
        if not (v['verified_original'] or v.get('reconstructed_available_at')): continue
        if v['source'] not in SOURCE_WEIGHT or SOURCE_WEIGHT[v['source']]<.8 or v['body_kind'] not in BODY_WEIGHT: continue
        if v['published_at'][:10]>data['end']: continue
        code=v['code']; name=data['names'].get(code,code)
        key=llm.cache_key(v,code)
        if key in candidates: continue
        events,exclusions=_extract_version(v,code,name)
        if not events and not exclusions:
            candidates[key]=(v,code,name)
            if key not in cached: groups[(code,v['published_at'][:7],v['source'])].append(key)
    print('fallback eligible:',len(candidates),'cached:',len(set(candidates)&cached),'uncached:',sum(map(len,groups.values())),flush=True)
    if not limit: return
    openai_debate.credential() # fail without printing credentials
    keys=[key for i in range(max(map(len,groups.values()),default=0)) for g in sorted(groups) for key in groups[g][i:i+1]]
    counts=Counter(); consecutive=0
    for key in keys[:limit]:
        v,code,name=candidates[key]
        try:
            raw=llm.request(v,code,name)
            events=llm.checked(raw,v,code,name)
            with closing(hs.db()) as c,c:
                c.execute('INSERT OR IGNORE INTO event_cache VALUES (?,?)',(key,store.encode(raw)))
            counts['event' if events else 'no_event']+=1; consecutive=0
        except Exception as exc:
            # Error category only: avoid printing server responses or secrets.
            counts[type(exc).__name__]+=1; consecutive+=1
        print('attempt',sum(counts.values()),dict(counts),flush=True)
        if consecutive>=3: break
    print('Finished',dict(counts),flush=True)


if __name__=='__main__':
    p=argparse.ArgumentParser(); p.add_argument('--dataset',default='b9ff75002542be27e8b605f799f02a44'); p.add_argument('--limit',type=int,default=0)
    a=p.parse_args()
    if a.limit<0: p.error('--limit must be nonnegative')
    prefill(a.dataset,a.limit)
