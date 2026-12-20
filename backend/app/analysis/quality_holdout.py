"""Frozen V4.2 candidate check on a later, separate historical replay batch.

Primary candidate: T+5 horizon-aware logistic, 50% shrink toward 0.5.
Secondary: title-evidence logistic, same shrink. No fitting on holdout labels.
"""
import argparse
import json
from collections import defaultdict
from . import experiments, history_store as hs, replay
from .quality_evaluate import DATASET, BATCH, augment
from .v41_evaluate import ROOT, rows_from_cache, logistic
import numpy as np

DEVELOPMENT_END='2026-11-10'


def main():
    p=argparse.ArgumentParser(); p.add_argument('dataset'); p.add_argument('batch'); a=p.parse_args()
    data=hs.read(a.dataset); state=replay.status(a.batch)
    if data is None or state is None or data['start']<=DEVELOPMENT_END:
        p.error('Holdout must be a separate replay starting after '+DEVELOPMENT_END)
    if state['status']!='completed': p.error('Holdout batch must be completed')
    if any(day<=DEVELOPMENT_END for _,day in state['config']['tasks']): p.error('Overlapping anchors')
    train=rows_from_cache(BATCH,DATASET,augment=augment)
    holdout=rows_from_cache(a.batch,a.dataset,augment=augment)
    result={'development_dataset':DATASET,'development_batch':BATCH,'holdout_dataset':a.dataset,
            'holdout_batch':a.batch,'qualification':'Frozen development candidates; later dates; reconstructed news sensitivity, not certified original versions.',
            'primary':'T+5 lr_timed_shrink50 vs lr_market_shrink50 and constant','horizons':{}}
    for h,test in holdout.items():
        if not test: continue
        first=min(r['anchor_ts'][:10] for r in test)
        tr=[r for r in train[h] if r['target_ts'][:10]<=DEVELOPMENT_END and r['target_ts'][:10]<first]
        y=[r['label'] for r in tr]
        if len(set(y))<2: continue
        base=lambda r:r['market']+r['regime']
        probs={'constant':np.full(len(test),.5),'frequency':np.full(len(test),np.mean(y)),
               'p0':np.asarray([r['p0'] for r in test])}
        for k,fn in [('market',base),('timed',lambda r:base(r)+r['temporal']),('title',lambda r:base(r)+r['groups']['title']),('kit_only',lambda r:r['market'][:3])]:
            pred=logistic([fn(r) for r in tr],y,[fn(r) for r in test])
            probs['lr_'+k+'_shrink50']=.5+.5*(pred-.5)
            if k=='kit_only': probs['lr_kit_only']=pred
        metrics={k:experiments.metrics(test,v) for k,v in probs.items()}
        ci={}
        for k in ('constant','lr_market_shrink50'):
            diffs=defaultdict(list)
            for r,a1,b1 in zip(test,probs['lr_timed_shrink50'],probs[k]):
                diffs[r['anchor_ts'][:10]].append((a1-r['label'])**2-(b1-r['label'])**2)
            ci[k]=experiments._paired_ci(diffs,max(5,h))
        enough=len({r['anchor_ts'][:10] for r in test})>=max(30,2*h)
        result['horizons'][str(h)]={'n':len(test),'train':len(tr),'test_days':len({r['anchor_ts'][:10] for r in test}),
            'minimum_days_met':enough,'metrics':metrics,'timed_minus_baseline_ci':ci,
            'primary_gate_passed':bool(h==5 and enough and all(v is not None and v[1]<0 for v in ci.values()) and (metrics['lr_timed_shrink50']['auc'] or 0)>.5)}
    path=ROOT/'docs'/'validation'/f'v42-holdout-{a.dataset}-{a.batch}.json'
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8'); print(path)


if __name__=='__main__': main()
