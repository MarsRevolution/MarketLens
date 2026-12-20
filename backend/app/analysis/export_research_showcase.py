"""Export a small, offline, reproducible presentation of existing replay evidence.

No network, model inference, API keys or full news documents are exported.
Case choice uses information coverage and available labels, never their values.
"""
from collections import defaultdict
from contextlib import closing
from copy import deepcopy
import json
from . import history_store as hs, replay, signals
from .extract_v43 import extract_version
from .v41_evaluate import ROOT

DATASET='b9ff75002542be27e8b605f799f02a44'
BATCH='1bd7e4cfdb2986b04f53d819ff0cd184'
H=(1,3,5,20)


def compact_metrics(name,path,models):
    raw=json.loads(path.read_text(encoding='utf-8'))
    return {'name':name,'report':path.name,'horizons':{h:{'n':v['n'],'folds':len(v['folds']),
        'metrics':{k:{m:v['metrics'][k].get(m) for m in ('brier','auc','balanced_accuracy','accuracy','ece_10_bins','f1')}
                   for k in models if k in v['metrics']},'paired_brier_ci':v.get('paired_brier_ci',{})} for h,v in raw['horizons'].items()}}


def export():
    dataset=hs.read(DATASET); original=hs.read(replay.status(BATCH)['config']['dataset_id'])
    if not dataset or not original or any(dataset[k]!=original[k] for k in ('bars','sessions','codes','start','end')):
        raise ValueError('Cached market data does not match')
    cache={}; best={}
    def cached(v,c,n):
        key=(v['version_id'],c,n)
        if key not in cache: cache[key]=extract_version(v,c,n)
        return deepcopy(cache[key])
    with closing(hs.db()) as conn:
        rows=conn.execute('SELECT i.id,i.payload,p.payload,o.payload FROM replay_inputs i JOIN replay_predictions p ON p.id=i.id JOIN replay_outcomes o ON o.id=i.id WHERE i.batch_id=?',(BATCH,))
        for sid,inp,pred,obs in rows:
            v,p,o=map(json.loads,(inp,pred,obs))
            if len(v['events'])<2 or not all('label' in o.get(str(h),{}) for h in H): continue
            u=replay.inputs(dataset,v['code'],v['anchor_ts'][:10],14,v['device'],False,True,event_mode='v43_rules',event_extractor=cached)
            if u['bars']!=v['bars']: raise ValueError('Cached bars differ')
            ev=u['events']; count=len(ev)
            if count<2: continue
            pos=sum((e['sentiment'] or 0)>0 for e in ev); neg=sum((e['sentiment'] or 0)<0 for e in ev)
            score=(bool(pos and neg),len({e['source'] for e in ev}),count<=15,len({e['type'] for e in ev}),min(sum(e['body_kind']=='body' for e in ev),15),-count,v['anchor_ts'])
            if v['code'] not in best or score>best[v['code']][0]: best[v['code']]=(score,sid,u,p,o)
    cases=[]
    for code,(_,sid,v,p,o) in sorted(best.items()):
        events=v['events']; series={}
        for h in H:
            hz=p['horizons'][str(h)]; kit=hz['kit']; calc=signals.fuse(kit,signals.aggregate(events),h)
            series[str(h)]={'kit':kit,'calculation':calc,'outcome':o[str(h)],
                'event_contributions':{e['ref']:100*(calc['p']-signals.fuse(kit,signals.aggregate([x for x in events if x['ref']!=e['ref']]),h)['p']) for e in events}}
        bars=v['bars']; day=v['anchor_ts'][:10]; bench=[r for r in dataset['bars'].get('benchmark',[]) if r['trade_date']<=day]
        stock_ret=100*(bars[-1]['close']/bars[-2]['close']-1)
        benchmark_ret=100*(bench[-1]['close']/bench[-2]['close']-1) if len(bench)>=2 and bench[-1]['trade_date']==day and bench[-2]['trade_date']==bars[-2]['trade_date'] else None
        avg=sum(r['volume'] for r in bars[-21:-1])/20
        event_fields=('ref','title','type','label','sentiment','stage','source','url','body_kind','published_at','available_at','seen_at','effective_weight','quality','intensity','decay','age_hours','half_life_hours','evidence_quality','reconstructed_available_at','confidence','relevance','numbers')
        compact=[]
        for e in events:
            row={k:e[k] for k in event_fields if k in e}; q=e['quote']; row['quote']=q[:150]+('…' if len(q)>150 else '')
            compact.append(row)
        cases.append({'code':code,'name':v['name'],'id':sid,'anchor_ts':v['anchor_ts'],'anchor_close':v['anchor_close'],'source':v['source'],
                      'market':{'return_pct':stock_ret,'benchmark_return_pct':benchmark_ret,'excess_pct':stock_ret-benchmark_ret if benchmark_ret is not None else None,
                                'volume_multiple':bars[-1]['volume']/avg if avg>0 else None},'events':compact,'horizons':series,
                      'paths':[[r[3] for r in path] for path in p['paths']], 'path_hash':p['path_hash'],'input_hash':v['input_hash'],'excluded_count':len(v['excluded'])})
    validation=ROOT/'docs'/'validation'
    versions=[compact_metrics('V4.1 · LightGBM',validation/f'v41-{DATASET}-lightgbm.json',
                     ['frequency','p0','p0_cal','logistic_market','logistic_fusion','lightgbm_market','lightgbm_fusion']),
              compact_metrics('V4.2 · 时效与校准',validation/f'v42-quality-{DATASET}.json',
                     ['constant','p0','lr_market_shrink50','lr_kit_only','lr_title_shrink50','lr_timed_shrink50','lgb_all_text_shrink50','adaptive_fusion']),
              compact_metrics('V4.3 · 情报降噪',validation/f'v43-quality-{DATASET}-v43_rules.json',
                     ['constant','p0','lr_market_shrink50','lr_kit_only','lr_title_shrink50','lr_timed_shrink50','lr_quantified_shrink50','lgb_all_text_shrink50','adaptive_fusion'])]
    texts=dataset['texts']; coverage={}
    for source in ('cninfo_announcement','eastmoney_news'):
        docs=[t for t in texts if t['source']==source]
        coverage[source]={'documents':len({(t['code'],t['url']) for t in docs}),'bodies':len({(t['code'],t['url']) for t in docs if t['body_kind']=='body'})}
    payload={'dataset':DATASET,'batch':BATCH,'start':dataset['start'],'end':dataset['end'],'stocks':len(dataset['codes']),
             'trading_days':sum(dataset['start']<=d<=dataset['end'] for d in dataset['sessions']),'samples':replay.status(BATCH)['completed'],
             'coverage':coverage,'cases':cases,'experiments':versions,
             'selection':'同一股票优先正负事件皆有、两类来源、2–15条事件、事件类型丰富；仅要求四个周期结果已知，不按收益或命中率筛选。',
             'qualification':'历史正文为回溯重建，非原时点完整档案。已查看过的样本仅供开发和演示，不是独立验证。案例使用V4.3规则重新融合缓存KiT，不是当前实时预测。'}
    dest=ROOT/'frontend'/'research-data.json'; dest.write_text(json.dumps(payload,ensure_ascii=False,separators=(',',':'),allow_nan=False),encoding='utf-8')
    print(dest,[(c['code'],c['anchor_ts'],len(c['events'])) for c in cases],dest.stat().st_size,flush=True)


if __name__=='__main__': export()
