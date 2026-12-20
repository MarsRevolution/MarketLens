import json, html, base64, pathlib, zipfile, os
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager
import numpy as np
ROOT=pathlib.Path(__file__).resolve().parents[2]
D=json.loads((ROOT/'frontend/research-data.json').read_text(encoding='utf-8'))
OUT=pathlib.Path(__file__).parent
font_manager.fontManager.addfont(r'C:\Windows\Fonts\msyh.ttc')
plt.rcParams.update({'font.family':font_manager.FontProperties(fname=r'C:\Windows\Fonts\msyh.ttc').get_name(),'axes.unicode_minus':False,'font.size':11})
C={'000001':('监管处罚与业绩增长并存','处罚事件在 T+5 的移除贡献为负，正向三季报消息受到时间衰减，整体只产生轻微下调。后续 T+5 上涨，说明弱情报信号没有纠正市场模型的偏低概率。','同一三季报被新闻与公告反复提及。应按主体、报告期和财务指标去重，避免旧业绩被多次计权。'),
'300750':('正向合作消息伴随长周期下跌','多模态融合抬高四个周期的上涨概率，但后续四个周期实际收益均为负；T+20 还从低于 50% 变为高于 50%。这是融合降低判断质量的典型反例。','汽车早参同篇报道的两个正向条目贡献相同，需要检查事实级去重；锂矿项目的审批阶段与产能变化应分开解析，不能简单由标题决定方向。'),
'600036':('财报量化事实与公司主体归属','T+5 的融合概率上升，实际也上涨，但仍低于 50%；T+3 的概率同样上升而实际下跌。说明单个方向一致的样本不足以证明融合有效。','缓存证据包含多组具有不同量级的净利润及营收数字，部分句子缺少明确主体。应核实是集团、分支或子公司、指标及报告期，再决定归属和权重。'),
'600519':('增收与利润下滑相冲突','正负财务证据相互抵消，四个周期的融合变化都较小。T+5 的实际收益为正但预测概率低于 50%，T+20 实际收益为负。','收入增长与利润下降并不矛盾；应分别建模盈利质量、预期差与事件新颖性。媒体复述财报中的同一数字不能作为独立证据。'),
'601318':('集团与子公司财务事实混淆风险','T+5 实际下跌，融合原本偏空的概率轻微下降；T+20 实际上涨，融合仍偏空。事件层面正负贡献相抵消。','正向贡献最大的缓存证据中出现“391.86亿元，同比增长2.2%”，与平安银行的同组数字一致，可能是子公司指标被当成集团信号；需主体限定及报告期核验，不能未经查证认定为集团数据。')}
SRC={'cninfo_announcement':'巨潮资讯公告','eastmoney_news':'东方财富新闻','eastmoney_announcement':'东方财富公告'}
def esc(x):return html.escape(str(x))
def pc(x):return f'{100*x:.2f}%'
def signed(x,n=2):return f'{x:+.{n}f}' if x is not None else '—'
def top(c, n=3):
    return sorted(c['events'],key=lambda e:abs(c['horizons']['5']['event_contributions'][e['ref']]),reverse=True)[:n]
def trunc(s,n): return s if len(s)<=n else s[:n-1]+'…'
def fig_case(c):
    code=c['code']; m=c['market']; h=c['horizons']; a=c['anchor_close']; q=h['20']['kit']['bands']; actual=h['20']['outcome']['actual_closes']; x=np.arange(21)
    bg='#101c2b'; fg='#eff5fa'; muted='#aabed1'; teal='#52d6b1'; coral='#ff9b87'; blue='#7cb9ff'
    fig=plt.figure(figsize=(15,9),dpi=150,facecolor=bg)
    fig.text(.046,.945,f'MarketLens  |  {c["name"]}  {code}',color=fg,fontsize=24,weight='bold')
    fig.text(.046,.902,f'{C[code][0]}  ·  {c["anchor_ts"][:16].replace("T"," ")} 历史重建',color=muted,fontsize=13)
    v=h['5']['calculation']
    metrics=[('锚点收盘价',f'{a:.2f} 元'),('当日涨跌 / 相对沪深300',f'{signed(m["return_pct"])}% / {signed(m["excess_pct"])} pp'),('成交量倍数 / 情报',f'{m["volume_multiple"]:.2f}× / {len(c["events"])} 条'),('T+5 情报概率变化',f'{signed(v["news_pp"])} pp')]
    for i,(lbl,val) in enumerate(metrics):
        xx=.046+i*.24
        fig.text(xx,.848,lbl,color=muted,fontsize=10)
        fig.text(xx,.81,val,color=(teal if v['news_pp']>=0 else coral) if i==3 else fg,fontsize=17,weight='bold')
    ax=fig.add_axes([.065,.35,.54,.40],facecolor=bg)
    for p in c['paths']:ax.plot(x,[a]+p,color=blue,alpha=.10,lw=.9)
    ax.fill_between(x,[a]+q['q05'],[a]+q['q95'],color=blue,alpha=.16,label='5%–95% 路径分位带')
    ax.plot(x,[a]+q['q50'],color=blue,lw=2.3,label='KiT 中位路径')
    ax.plot(x,actual,color=teal,lw=2.6,marker='o',ms=3,label='事后实际收盘价')
    ax.axhline(a,color=muted,ls='--',alpha=.35); ax.set_title('未来 20 个交易日：预测路径与真实走势',loc='left',color=fg,fontsize=15,pad=13)
    ax.set_xlabel('距预测锚点的交易日',color=muted); ax.set_ylabel('收盘价（元）',color=muted); ax.set_xticks([0,1,3,5,10,15,20]); ax.tick_params(colors=muted); ax.grid(alpha=.13)
    for sp in ax.spines.values():sp.set_color('#344b60')
    ax.legend(loc='best',facecolor=bg,edgecolor='#344b60',labelcolor=fg,fontsize=9)
    t=fig.add_axes([.64,.45,.32,.30]); t.axis('off')
    t.text(0,1.06,'上涨概率与实际收益',color=fg,fontsize=15,weight='bold')
    labels=['周期','盘面','融合','变动(pp)','实际收益']
    rows=[[f'T+{k}',pc(h[k]['calculation']['p0']),pc(h[k]['calculation']['p']),signed(h[k]['calculation']['news_pp']),signed(100*h[k]['outcome']['actual_return'])+'%'] for k in ['1','3','5','20']]
    tb=t.table(cellText=rows,colLabels=labels,cellLoc='center',bbox=[0,0,1,.91]); tb.auto_set_font_size(False);tb.set_fontsize(10)
    for (ri,ci),cell in tb.get_celld().items():
        cell.set_edgecolor('#314355');cell.set_facecolor('#26394c' if ri==0 else '#152538')
        cell.set_text_props(color=fg if ri==0 or ci not in (3,4) else (teal if rows[ri-1][ci].startswith('+') else coral))
    fig.text(.64,.405,'未校准概率；实际值为事后对照。',color=muted,fontsize=10)
    fig.text(.046,.269,'T+5 关键情报：移除单条事件后的概率差',color=fg,fontsize=15,weight='bold')
    for i,e in enumerate(top(c)):
        val=h['5']['event_contributions'][e['ref']]; y=.214-i*.058
        fig.text(.046,y,f'{signed(val,3)} pp',color=teal if val>=0 else coral,fontsize=13,weight='bold')
        fig.text(.156,y,trunc(e['title'],48),color=fg,fontsize=11)
        fig.text(.75,y,trunc(SRC.get(e['source'],e['source'])+' / '+e['label'],21),color=muted,fontsize=10)
    fig.text(.046,.024,'真实缓存数据静态绘图 · 不是网页实拍；历史正文回溯重建 · 贡献不代表因果 · 非独立测试',color=muted,fontsize=10)
    file=OUT/f'Case_{code}.png';fig.savefig(file,facecolor=bg);plt.close(fig);return file
def make_table(c):
    return '<table><thead><tr><th>周期</th><th>目标日</th><th>纯盘面上涨概率</th><th>融合上涨概率</th><th>情报变动</th><th>实际收益</th></tr></thead><tbody>'+''.join(f'<tr><td>T+{k}</td><td>{v["outcome"]["target_ts"][:10]}</td><td>{pc(v["calculation"]["p0"])}</td><td>{pc(v["calculation"]["p"])}</td><td>{signed(v["calculation"]["news_pp"])} pp</td><td>{signed(v["outcome"]["actual_return"]*100)}%</td></tr>' for k,v in c['horizons'].items())+'</tbody></table>'
sections=[]
for c in D['cases']:
    file=fig_case(c); code=c['code']; title,analysis,fix=C[code]; h=c['horizons']['5']; img=base64.b64encode(file.read_bytes()).decode()
    events=[]
    for e in top(c,5):
        val=h['event_contributions'][e['ref']]
        url=e['url']; link=f'<a href="{esc(url)}">原始来源</a>' if url and url.startswith(('http://','https://')) else ''
        events.append(f'<tr><td><b>{esc(e["title"])}</b><br><small>{esc(SRC.get(e["source"],e["source"]))} · {esc(e["label"])} · 发布 {esc(e["published_at"][:10])} · 可用 {esc(e["available_at"][:16])} · {link}</small><p>{esc(trunc(e["quote"],150))}</p></td><td>{signed(e["sentiment"],1)}</td><td>{e["effective_weight"]:.5f}</td><td class="{"pos" if val>=0 else "neg"}">{signed(val,3)} pp</td></tr>')
    sections.append(f'<section class="case"><h2>{esc(c["name"])} <span>{code}</span></h2><h3>{title}</h3><img src="data:image/png;base64,{img}" alt="{esc(c["name"])}的历史案例数据图"><p class="caption">图：基于已缓存的历史预测和实际价格生成的静态案例图，可直接用于汇报。</p>{make_table(c)}<h3>情报证据与模型贡献（T+5，按绝对贡献排序前五）</h3><table><thead><tr><th>事件及缓存证据</th><th>情感</th><th>有效权重</th><th>移除贡献</th></tr></thead><tbody>{"".join(events)}</tbody></table><div class="grid"><div><h3>结果分析</h3><p>{analysis}</p></div><div><h3>优化建议</h3><p>{fix}</p></div></div><details><summary>复现标识</summary><p>样本 {esc(c["id"])}<br>输入哈希 {esc(c["input_hash"])}<br>路径哈希 {esc(c["path_hash"])}</p></details></section>')
exp_rows=[]
keys=[('constant','50%固定基线'),('lr_market_shrink50','Logistic 市场收缩'),('lr_kit_only','Logistic KiT独立'),('lr_title_shrink50','Logistic 标题事件'),('lr_timed_shrink50','Logistic 时效融合'),('lr_quantified_shrink50','Logistic 量化事实'),('lightgbm_market','LightGBM 纯盘面'),('lightgbm_fusion','LightGBM 多模态'),('lgb_all_text_shrink50','LightGBM 全文本收缩')]
for k,label in keys:
    vals=[]
    for ex in D['experiments']:
        m=ex['horizons']['5']['metrics'].get(k);vals.append('—' if m is None else f'{m["brier"]:.4f}')
    exp_rows.append('<tr><td>'+label+'</td>'+''.join(f'<td>{v}</td>' for v in vals)+'</tr>')
summary_rows=''.join(f'<tr><td>{c["name"]}</td><td>{c["anchor_ts"][:10]}</td><td>{len(c["events"])}</td><td>{pc(c["horizons"]["5"]["calculation"]["p0"])} → {pc(c["horizons"]["5"]["calculation"]["p"])}</td><td>{signed(c["horizons"]["5"]["outcome"]["actual_return"]*100)}%</td><td>{C[c["code"]][0]}</td></tr>' for c in D['cases'])
html_doc='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>MarketLens 历史案例与分析</title><style>
*{box-sizing:border-box}body{margin:0;background:#eef2f6;color:#172b3e;font:16px/1.75 "Microsoft YaHei",sans-serif}main{max-width:1160px;margin:auto;padding:40px 30px}header{background:#101c2b;color:#f1f7fb;padding:35px 40px;border-radius:14px}h1{font-size:34px;margin:4px 0 12px}h2{font-size:26px;margin:0 0 12px}h2 span{font-size:16px;color:#62778b}h3{font-size:18px;margin:19px 0 7px}section{background:white;border:1px solid #dbe3ec;border-radius:12px;padding:28px;margin:24px 0}img{width:100%;display:block;border-radius:9px}p{margin:7px 0 13px}table{width:100%;border-collapse:collapse;font-size:14px;margin:14px 0}th{background:#e7edf4;text-align:left}td,th{padding:10px;border-bottom:1px solid #dbe3ec;vertical-align:top}td p{margin:6px 0}small,.caption{font-size:12px;color:#64788c}.grid{display:grid;grid-template-columns:1fr 1fr;gap:20px}.grid>div{background:#f1f5f8;border-left:3px solid #277d91;padding:12px 18px}.pos{color:#087d61}.neg{color:#b93831}a{color:#1767a7}details{font-size:12px;overflow-wrap:anywhere}nav{margin:15px 0}nav a{margin:0 8px} @media(max-width:740px){main{padding:12px}section{padding:14px}.grid{grid-template-columns:1fr}table{font-size:11px}td,th{padding:5px}}@media print{body{background:white}main{max-width:none;padding:0}section{break-before:page;border:0;margin:0;padding:12px}img,table,.grid{break-inside:avoid}header{border-radius:0}details{display:none}}
</style><main><header><div>MarketLens · 多模态机器学习课程项目</div><h1>历史预测案例与情报融合分析</h1><p>历史新闻与公告 → 时间对齐 → 情感与事件量化 → KiT 盘面预测 → 概率融合 → 事后验证</p></header>'''
html_doc+=f'<section><h2>样本及方法</h2><p>历史数据范围 {D["start"]} 至 {D["end"]}，共 {D["stocks"]} 只股票、{D["trading_days"]} 个交易日与 {D["samples"]} 个候选预测锚点。巨潮正文 {D["coverage"]["cninfo_announcement"]["bodies"]} 篇，东方财富新闻正文 {D["coverage"]["eastmoney_news"]["bodies"]} 篇（回溯补全）。</p><p>{esc(D["selection"])} {esc(D["qualification"])}</p><p>每条事件按情感、强度、质量和时间衰减计权；在 KiT 市场输入保持不变时，观察情报引起的上涨概率变化。事件移除贡献是完整融合概率减去移除该事件后的概率，不可直接相加，也不证明股价因果关联。案例采用未经校准的 V4.3 规则融合，区别于正式对照实验中的学习模型。</p><h3>案例概览</h3><table><thead><tr><th>股票</th><th>锚点日期</th><th>事件数</th><th>T+5 概率变化</th><th>T+5 实际收益</th><th>案例特征</th></tr></thead><tbody>{summary_rows}</tbody></table></section>'
html_doc+=''.join(sections)
html_doc+=f'<section><h2>正式开发实验：T+5 对照结果</h2><p>426 个测试样本、9 个滚动窗口。Brier Score 越低越好；固定预测 50% 时为 0.2500。以下是已保存的开发实验，不是新的独立测试，也不等同于前面 5 个案例的规则概率。</p><table><thead><tr><th>模型</th><th>V4.1</th><th>V4.2</th><th>V4.3</th></tr></thead><tbody>{"".join(exp_rows)}</tbody></table><p>V4.2 标题事件 Brier 0.2381，小于固定基线和同版市场收缩模型 0.2456；V4.3 标题事件为 0.2426，时效融合为 0.2451，量化事实为 0.2479。V4.1 LightGBM 多模态仅比纯盘面低 0.0002，尚不能据此判断存在稳定增益。正文信息提取更丰富，并不自动转化为更好的预测质量。</p><h3>下一步优先级</h3><ol><li>事件主体、报告期和指标口径校验，尤其母子公司数字。</li><li>事实级跨来源去重与事件阶段识别（拟议、签署、实施、完成）。</li><li>引入新闻新颖性、预期差、历史反应及跨板块相对收益特征。</li><li>冻结新的未见时间窗口，做纯盘面/标题/正文/降噪/学习融合的同样本消融；同时检查 Brier、ECE、AUC 和配对区块 Bootstrap。</li></ol><p>LLM API 当前不可用，未将新的 LLM 抽取结果冒充已完成数据。当前案例的文本事件为已有规则抽取缓存；报告为真实数据静态绘图，不是浏览器页面实拍。</p><details><summary>数据与来源</summary><p>数据集：{esc(D["dataset"])}<br>回放批次：{esc(D["batch"])}<br>来源文件：frontend/research-data.json</p></details></section></main></html>'
report=OUT/'MarketLens_历史案例与分析.html';report.write_text(html_doc,encoding='utf-8')
bundle=OUT/'MarketLens_案例截图及分析.zip'
with zipfile.ZipFile(bundle,'w',zipfile.ZIP_DEFLATED) as z:
    z.write(report,report.name)
    for c in D['cases']:
        f=OUT/f'Case_{c["code"]}.png';z.write(f,f.name)
    z.write(ROOT/'frontend/research-data.json','research-data.json')
print('OK',report.name, report.stat().st_size,bundle.name,bundle.stat().st_size)