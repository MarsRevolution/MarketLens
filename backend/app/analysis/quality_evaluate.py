"""V4.2: paired temporal ablations and conservative probability selection.

Uses the same cached targets and folds as V4.1. No test label is used by a
fitted model, calibrator or model selector. This is development evidence only.
"""
import argparse
from collections import defaultdict
import json
import math

import numpy as np

from . import experiments, replay, signals
from .align import timestamp
from .v41_evaluate import ROOT, rows_from_cache, logistic, sigmoid, logit, calibrate, text_features

DATASET = 'b9ff75002542be27e8b605f799f02a44'
BATCH = '1bd7e4cfdb2986b04f53d819ff0cd184'
TYPES = ('earnings','contract','dividend','buyback','reduction','regulation','cost','risk','business')


def temporal_features(events, anchor, horizon):
    """Use evidence age since availability, not publication, for the new route."""
    weighted=[]
    for e in events:
        age=max(0., (timestamp(anchor)-timestamp(e['available_at'])).total_seconds()/86400)
        base=e['quality']*e['intensity']
        # Fixed horizon-aware scales; no choices based on test labels.
        duration=e.get('duration_days') or e['half_life_hours']/24
        half=max(.5,min(14.,math.sqrt(max(.25,duration)*horizon)))
        w=base*2**(-age/half)
        weighted.append((e,age,w))
    def summary(items):
        net=sum(w*(e['sentiment'] or 0.) for e,_,w in items)
        absolute=sum(w*abs(e['sentiment'] or 0.) for e,_,w in items)
        return [net,absolute,math.log1p(len(items))]
    values=summary(weighted)
    for lo,hi in ((0,1),(1,3),(3,7),(7,15)):
        values+=summary([t for t in weighted if lo<=t[1]<hi])
    for typ in TYPES:
        values.append(sum(w*(e['sentiment'] or 0.) for e,_,w in weighted if e['type']==typ))
    return values


def augment(row, updated, bench, horizon):
    events=updated['events']; m=row['market']; day=row['anchor_ts'][:10]
    close=np.asarray([b['close'] for b in updated['bars']],float)
    benchmark=np.asarray([b['close'] for b in bench if b['trade_date']<=day],float)
    def regime(c):
        if len(c)<61: return [np.nan]*8
        r=np.diff(np.log(c))
        return [float(c[-1]/c[-n-1]-1) for n in (3,10,20,60)]+[
            float(np.std(r[-n:])) for n in (5,20,60)]+[float(c[-1]/max(c[-60:])-1)]
    extra=regime(close)+regime(benchmark)
    groups={
        'news': [e for e in events if not e['source'].endswith('_announcement')],
        'announcement': [e for e in events if e['source'].endswith('_announcement')],
        'body': [e for e in events if e['body_kind']=='body'],
        'title': [e for e in events if e['body_kind']=='title'],
    }
    quant=[]
    for typ in ('earnings','contract','buyback','reduction','dividend','cost'):
        relevant=[e for e in events if e['type']==typ and e.get('numeric_facts')]
        changes=[f['direction']*min(abs(f['value']),200)/100 for e in relevant for f in e['numeric_facts']
                 if f['unit']=='%' and f.get('comparison') and f.get('direction') is not None]
        quant.extend([math.log1p(len(relevant)),float(np.mean(changes)) if changes else 0.,float(bool(changes))])
    return {'regime':extra,'temporal':temporal_features(events,row['anchor_ts'],horizon),'quantified':quant,
            'llm_events':sum(e.get('extractor','').startswith(('history-extract','v43-llm')) for e in events),
            'groups':{k:text_features(v,m) for k,v in groups.items()}}


def conservative_select(candidates, y, days):
    """Fixed candidates and a one-standard-error rule on validation dates only.

    Prefer the least complex/smallest deviation from 0.5 among near-ties.
    """
    y=np.asarray(y); names=list(candidates)
    losses={k:(np.asarray(candidates[k])-y)**2 for k in names}
    best=min(names,key=lambda k:float(losses[k].mean()))
    # Daily groups handle within-day cross-stock dependence; use block means
    # for temporal correlation. This is a selection heuristic, not a CI.
    grouped=np.array([losses[best][np.asarray(days)==d].mean() for d in sorted(set(days))])
    blocks=np.array([grouped[i:i+5].mean() for i in range(0,len(grouped),5)])
    se=float(blocks.std(ddof=1)/math.sqrt(len(blocks))) if len(blocks)>1 else 0.
    threshold=float(losses[best].mean())+se
    chosen=next(k for k in names if float(losses[k].mean())<=threshold+1e-12)
    return chosen, {'best':best,'threshold':threshold,'validation_brier':float(losses[chosen].mean())}


def evaluate(rows,h,lgb):
    days=sorted({r['anchor_ts'][:10] for r in rows}); pooled=[]; predictions=defaultdict(list); folds=[]
    for offset in range(0,len(days)-124,10):
        tr=set(days[:offset+80]); ca=set(days[offset+80:offset+115]); te=set(days[offset+115:offset+125])
        train=[r for r in rows if r['anchor_ts'][:10] in tr and r['target_ts'][:10]<min(ca)]
        cal=[r for r in rows if r['anchor_ts'][:10] in ca and r['target_ts'][:10]<min(te)]
        test=[r for r in rows if r['anchor_ts'][:10] in te]
        if any(len({r['label'] for r in part})<2 for part in (train,cal,test)): continue
        future=cal+test; y=np.array([r['label'] for r in train]); yc=np.array([r['label'] for r in cal]); nc=len(cal)
        probs={'constant':np.full(len(future),.5),'frequency':np.full(len(future),y.mean()),
               'recent_frequency':np.full(len(future),np.mean([r['label'] for r in train if r['anchor_ts'][:10] in set(sorted({q['anchor_ts'][:10] for q in train})[-35:])]))}
        for k in ('p0','raw_kit','new_rule'): probs[k]=np.array([r[k] for r in future])
        # All ablations use the same market features, folds, estimator and targets.
        base=lambda r:r['market']+r['regime']
        no_kit=lambda r:r['market'][3:]+r['regime']
        maps={'market':base,'no_kit':no_kit,'kit_only':lambda r:r['market'][:3],
              'all_text':lambda r:base(r)+r['text'],
              'timed':lambda r:base(r)+r['temporal'],
              'timed_no_kit':lambda r:no_kit(r)+r['temporal']}
        if 'quantified' in rows[0]:
            maps['quantified']=lambda r:base(r)+r['temporal']+r['quantified']
        for g in ('news','announcement','body','title'):
            maps[g]=lambda r,g=g:base(r)+r['groups'][g]
        for group,fn in maps.items():
            x=[fn(r) for r in train]; xt=[fn(r) for r in future]
            probs['lr_'+group]=logistic(x,y,xt)
            if group in ('market','all_text','timed'):
                model=lgb.train(dict(objective='binary',metric='binary_logloss',learning_rate=.025,num_leaves=5,
                    max_depth=3,min_data_in_leaf=30,lambda_l2=10.,verbosity=-1,num_threads=2,
                    seed=91000,deterministic=True,force_col_wise=True),lgb.Dataset(np.array(x),label=y),num_boost_round=40)
                probs['lgb_'+group]=model.predict(np.asarray(xt))
        out={k:p[nc:] for k,p in probs.items()}
        for k in ('p0','lr_market','lr_no_kit','lr_kit_only','lr_all_text','lr_timed','lr_timed_no_kit','lr_title','lgb_market','lgb_all_text','lgb_timed','lr_quantified'):
            if k not in probs: continue
            p=probs[k]
            out[k+'_offset']=sigmoid(logit(p[nc:])+calibrate(p[:nc],yc))
            # Fixed shrinkage guards against calibration error and overconfidence.
            out[k+'_shrink50']=.5+.5*(p[nc:]-.5)
        # Candidate selection is scored on untouched calibration predictions;
        # calibrators fitted on this set never participate in the selection.
        sets={'adaptive_market':['frequency','recent_frequency','p0','lr_market','lr_no_kit','lgb_market'],
              'adaptive_fusion':['frequency','recent_frequency','p0','lr_market','lr_no_kit','lgb_market','new_rule',
                                 'lr_all_text','lr_timed','lr_timed_no_kit','lgb_all_text','lgb_timed']}
        selections={}
        for key,ks in sets.items():
            candidates={'constant':probs['constant']}
            for shrink in (.25,.5,1.):
                for k in ks: candidates[f'{k}@{shrink}']=.5+shrink*(probs[k]-.5)
            chosen,info=conservative_select({k:p[:nc] for k,p in candidates.items()},yc,[r['anchor_ts'][:10] for r in cal])
            out[key]=candidates[chosen][nc:]; selections[key]={'selected':chosen,**info}
        folds.append({'test':[min(te),max(te)],'train':len(train),'validation':len(cal),'test_n':len(test),'selected':selections})
        pooled+=test
        for k,p in out.items(): predictions[k].extend(map(float,p))
    metrics={k:experiments.metrics(pooled,p) for k,p in predictions.items()}
    comparisons={}
    for a,b in [('lr_'+g,'lr_market') for g in ('all_text','timed','news','announcement','body','title')]+[
        ('lr_no_kit','lr_market'),('lr_timed_no_kit','lr_no_kit'),
        ('lr_timed_shrink50','lr_market_shrink50'),('lr_timed_shrink50','constant'),
        ('lr_timed_no_kit_shrink50','constant'),('lr_title_shrink50','constant'),
        ('lr_quantified_shrink50','lr_timed_shrink50'),('lr_quantified_shrink50','constant'),
        ('lgb_all_text','lgb_market'),('lgb_timed','lgb_market'),('adaptive_fusion','adaptive_market'),('adaptive_fusion','constant')]:
        if not pooled or a not in predictions or b not in predictions or len(predictions[a])!=len(pooled) or len(predictions[b])!=len(pooled): continue
        diffs=defaultdict(list)
        for r,p,q in zip(pooled,predictions[a],predictions[b]): diffs[r['anchor_ts'][:10]].append((p-r['label'])**2-(q-r['label'])**2)
        comparisons[a+'_minus_'+b]=experiments._paired_ci(diffs,max(5,h))
    return {'n':len(pooled),'folds':folds,'metrics':metrics,'paired_brier_ci':comparisons,
            'llm_event_samples':sum(r.get('llm_events',0)>0 for r in pooled),
            'predictions':[{k:r[k] for k in ('id','code','anchor_ts','label')}|{k:p[i] for k,p in predictions.items()} for i,r in enumerate(pooled)]}


def main():
    p=argparse.ArgumentParser(); p.add_argument('--dataset',default=DATASET); p.add_argument('--batch',default=BATCH); p.add_argument('--cached-llm',action='store_true'); p.add_argument('--event-mode',choices=['v43_rules','v43_cached']); a=p.parse_args()
    import lightgbm as lgb
    print('Preparing aligned feature ablations',flush=True)
    rows=rows_from_cache(a.batch,a.dataset,augment=augment,use_llm='cached' if a.cached_llm else False,event_mode=a.event_mode)
    result={'dataset':a.dataset,'batch':a.batch,'qualification':'Retrospective development on previously inspected dates. Reconstructed text; selection uses validation labels only.','text_mode':a.event_mode or ('rule_plus_cached_llm_fallback' if a.cached_llm else 'rules_only'),'horizons':{}}
    for h in replay.HORIZONS:
        r=evaluate(rows[h],h,lgb); result['horizons'][str(h)]=r
        print(h,{k:round(v['brier'],6) for k,v in r['metrics'].items()},flush=True)
    prefix='v43-quality' if a.event_mode else 'v42-quality'
    suffix='-'+a.event_mode if a.event_mode else '-cached-llm' if a.cached_llm else ''
    path=ROOT/'docs'/'validation'/f"{prefix}-{a.dataset}{suffix}.json"
    path.write_text(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8'); print(path,flush=True)


if __name__=='__main__': main()
