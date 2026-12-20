"""Experimental V4.3 evidence-scoped rule extraction (not online default)."""
import re
from collections import defaultdict
from . import extract as old

VERSION='v43-scoped-1'
METRIC=re.compile(r'营业总收入|营业收入|营收|归属于上市公司股东的净利润|扣除非经常性损益后的净利润|扣非净利润|净利润|利润总额|经营活动产生的现金流量净额|现金流量净额|每股收益|回购金额|回购价格|回购股份数量|减持数量|现金分红|合同金额|成本')
NUMERIC=re.compile(r'(?<![\d.])[-+]?\d[\d,，]*(?:\.\d+)?\s*(?:个百分点|亿元|万元|千元|元/股|元|亿股|万股|股|%)')
BACKGROUND=re.compile(r'会计处理方法|会计政策|会计准则|回购专用账户|库存股|回购义务|回购条款|回购选择权|回购承诺|股份支付|历史沿革|风险提示|可能面临|如发生|假设|相关法律法规|不得减持|不得回购|减持限制|不存在减持|无减持计划')
PERIODIC=re.compile(r'(?:年度|半年度|第一季度|第三季度|季度)报告|年报|半年报|审计报告|财务报表|会计师事务所.*意见')
ROUTINE=re.compile(r'法律意见书|专项报告|专项说明|募集资金存放|审计报告|独立董事.*述职|内部控制.*报告|股东会.*决议|董事会.*决议|监事会.*决议')
TITLE_TYPES={'buyback':re.compile(r'回购.*(?:股份|股票)|股份回购|回购报告书'),
             'reduction':re.compile(r'减持.*(?:股份|股票|计划|进展)|减持公告'),
             'dividend':re.compile(r'利润分配|权益分派|现金分红|派息'),
             'earnings':re.compile(r'业绩预告|业绩快报|业绩.*预增|业绩.*预减'),
             'contract':re.compile(r'签订.*(?:合同|协议)|中标'),
             'capital':re.compile(r'增持.*(?:股份|股票)|增持计划')}
REF=re.compile(r'公告编号\s*[:：]?\s*(\d{4}[-－]\d{2,4})')
REPORT_FACT=re.compile(r'(?:营业总收入|营业收入|归属于上市公司股东的净利润|扣非净利润|净利润)\s*(?:为|达|实现)?\s*[-+]?\d[\d,，]*(?:\.\d+)?\s*(?:亿元|万元|元)[^。；;\n]{0,35}(?:同比|较上年同期)(?:增长|增加|上升|下降|减少|下滑|降低)\s*\d[\d,，]*(?:\.\d+)?\s*%')


def numbers(quote):
    """Literal values with units and nearby metric; no guessed missing values."""
    out=[]
    for hit in NUMERIC.finditer(quote):
        raw=hit.group(); ms=list(METRIC.finditer(quote[:hit.start()]))
        metric=ms[-1].group() if ms and hit.start()-ms[-1].end()<=45 else None
        parsed=re.fullmatch(r'([-+]?\d[\d,，]*(?:\.\d+)?)\s*(.+)',raw)
        comparison=re.search(r'(同比|较上年同期|环比)(?:增长|增加|上升|下降|减少|下滑|降低|变动)\s*$',quote[max(0,hit.start()-24):hit.start()])
        direction=None
        if comparison:
            direction=-1 if re.search(r'下降|减少|下滑|降低',comparison.group()) else 1 if re.search(r'增长|增加|上升',comparison.group()) else None
        out.append({'raw':raw,'value':float(parsed[1].replace(',','').replace('，','')),'unit':parsed[2],
                    'metric':metric,'comparison':comparison.group(1) if comparison else None,'direction':direction,'evidence':quote})
    return out


def _stage(title,kind,default):
    if kind not in ('buyback','reduction','capital','dividend'): return default
    if re.search(r'完成|实施完毕|实施结果|届满|终止',title): return 'completed'
    if re.search(r'进展|实施情况|实施公告',title): return 'announced'
    if re.search(r'方案|计划|预案|报告书',title): return 'proposed'
    return default


def _explicit_title_types(title):
    return {kind for kind,pat in TITLE_TYPES.items() if pat.search(title)}


def _quality(e):
    # Prefer a concrete numeric fact with a short, traceable quotation.
    return (bool(e['numeric_facts']), e['body_kind']=='body', len(e['numeric_facts']), -len(e['quote']))


def extract_version(version,code,name):
    title=version['title']; body=version['clean_content']
    candidates,exclusions=old._extract_version(version,code,name)
    scoped=_explicit_title_types(title); periodic=bool(PERIODIC.search(title)); routine=bool(ROUTINE.search(title))
    issuer=version['source'].endswith('_announcement')
    if issuer and periodic and version['body_kind']=='body':
        # Recover precise reported financial changes omitted by the generic
        # action dictionary. Restrict to early summary and a literal metric +
        # amount + period comparison. Do not parse unlabelled PDF table cells.
        for hit in REPORT_FACT.finditer(body[:24000]):
            q=hit.group(); context=body[max(0,hit.start()-35):hit.start()]
            if not (re.search(r'公司|本集团|报告期内|本报告期',context) or q.startswith('归属于上市公司股东的净利润')): continue
            facts=numbers(q); dirs={f['direction'] for f in facts if f['direction'] is not None}
            if len(dirs)!=1: continue
            direction=dirs.pop()
            candidates.append({**old._source(version),'quote':q,'type':'earnings','stage':'announced','label':old.LABELS['earnings'],
                'sentiment':direction,'impact_strength':1.,'subject':name or code,'target_company':name or code,'action':'reported_change',
                'object':q,'duration_days':None,'numbers':tuple(f['raw'] for f in facts),'weight':old.SOURCE_WEIGHT[version['source']],
                '_key':old._canonical(q,name,code),'_title':old._canonical(title,name,code),'_notice':'','_url':old._identity(version['url'])})
    # Only explicit cross-document plan references from a disclosure's text
    # may associate an update with an earlier plan. Never infer by issuer alone.
    own=next(iter(REF.findall(body[:1500])),None)
    linked=None
    if len(scoped)==1 and re.search(r'进展|完成|实施情况|实施结果|届满|终止',title):
        refs={m.group(1).replace('－','-') for m in REF.finditer(body)
              if m.group(1)!=own and re.search(r'详见|参见|披露|发布',body[max(0,m.start()-180):m.start()])}
        if len(refs)==1: linked=next(iter(refs))
    kept=defaultdict(list)
    for raw in candidates:
        e=dict(raw); kinds=e['type']; q=e['quote']; facts=numbers(q)
        if BACKGROUND.search(q): exclusions.append('background_or_conditional'); continue
        if periodic and kinds not in ('earnings','dividend'):
            exclusions.append('periodic_report_background'); continue
        if routine and not periodic and kinds not in scoped:
            exclusions.append('routine_document_background'); continue
        if scoped and issuer and not periodic and kinds not in scoped:
            exclusions.append('outside_document_event_scope'); continue
        if kinds=='earnings' and (not METRIC.search(q) or not facts):
            # A generic performance forecast without direction/metric is not a positive or negative fact.
            exclusions.append('earnings_without_measured_fact'); continue
        if kinds=='earnings':
            directions={f['direction'] for f in facts if f['direction'] is not None and f['unit']=='%'}
            if len(directions)==1:
                e['sentiment']=directions.pop(); e['impact_strength']=1.
            elif len(directions)>1 or re.search(r'业绩预告',q) and not re.search(r'扭亏|预增|预减|亏损扩大|亏损收窄',q):
                e['sentiment']=None; e['impact_strength']=None
        if kinds=='dividend' and not facts:
            exclusions.append('dividend_without_measured_fact'); continue
        if not issuer and e['body_kind']!='title' and kinds not in scoped and not (code in q or name in q):
            exclusions.append('news_body_subject_not_explicit'); continue
        if re.search(r'终止|取消',title) and kinds in scoped:
            e['sentiment']=None; e['impact_strength']=None
        e['stage']=_stage(title,kinds,e['stage']); e['numeric_facts']=facts
        if e['stage']=='proposed' and e['sentiment'] is not None:
            e['sentiment']=max(-.5,min(.5,e['sentiment'])); e['impact_strength']=abs(e['sentiment'])
        e['extractor']=VERSION
        e['confidence']=.85 if facts else .65
        e['relevance']=1. if issuer else .8
        # Financial reports retain separate metrics; dedicated transaction
        # reports contribute one fact per transaction type/stage, not per clause.
        metric=next((f['metric'] for f in facts if f['metric']),None)
        if kinds=='earnings': key=(kinds,e['stage'],metric or 'other',e['sentiment'])
        elif kinds in scoped and issuer and not periodic: key=(kinds,e['stage'])
        else: key=(kinds,e['stage'],e['sentiment'],e['_key'])
        plan=linked or (own.replace('－','-') if own and 'proposed'==e['stage'] and kinds in scoped else None)
        if plan and kinds in scoped and len(scoped)==1:
            e['lifecycle_id']=f'{code}:{kinds}:{plan}'
            e['lifecycle_status']='cancelled' if '终止' in title else 'linked_update' if linked else 'plan'
        kept[key].append(e)
    result=[]
    for items in kept.values():
        best=max(items,key=_quality)
        best['supporting_evidence']=list(dict.fromkeys(e['quote'] for e in items))[:8]
        best['numeric_facts']=[f for e in items for f in e['numeric_facts']][:30]
        best['numbers']=tuple(dict.fromkeys(f['raw'] for f in best['numeric_facts']))
        best['suppressed_mentions']=len(items)-1
        result.append(best)
    return result,sorted(set(exclusions))
