/* Frozen research presentation. No API or inference calls are needed. */
let researchDataPromise;
function researchData() {
  if (!researchDataPromise) researchDataPromise = fetch('/research-data.json').then(r => {
    if (!r.ok) throw new Error('暂时无法加载历史案例');
    return r.json();
  }).catch(error => { researchDataPromise = null; throw error; });
  return researchDataPromise;
}

const researchFmt = (x, n=4) => Number.isFinite(x) ? x.toFixed(n) : '—';
const researchPct = x => Number.isFinite(x) ? `${(x*100).toFixed(2)}%` : '—';
const researchSigned = (x,n=2) => Number.isFinite(x) ? `${x>0?'+':''}${x.toFixed(n)}` : '—';
const researchSource = x => ({cninfo_announcement:'巨潮资讯公告',eastmoney_news:'东方财富新闻',eastmoney_announcement:'东方财富公告'})[x]||x;
const hChoices = h => [1,3,5,20].map(x=>`<option value="${x}" ${Number(h)===x?'selected':''}>T+${x}</option>`).join('');

// Mirrors backend signals.aggregate/fuse, holding KiT market input fixed.
function researchRecalculate(events, calculation) {
  const total=events.reduce((a,e)=>a+e.effective_weight,0);
  const scored=events.filter(e=>e.sentiment!==null && Number.isFinite(e.sentiment));
  const weight=scored.reduce((a,e)=>a+e.effective_weight,0);
  const net=scored.reduce((a,e)=>a+e.effective_weight*e.sentiment,0);
  const absolute=scored.reduce((a,e)=>a+e.effective_weight*Math.abs(e.sentiment),0);
  const S=weight?net/weight:null,I=-Math.expm1(-total),D=absolute?1-Math.abs(net)/absolute:0;
  const z_ext=S===null?0:calculation.parameters.beta*S*I/(1+D);
  const sigmoid=x=>1/(1+Math.exp(-Math.max(-709,Math.min(709,x))));
  const p=sigmoid(calculation.gate*(calculation.z_in+z_ext));
  return {S,I,D,z_ext,p,p0:calculation.p0,news_pp:100*(p-calculation.p0)};
}

function renderResearchExplanation(host, events, horizons, initialH=5) {
  let selected=new Set(events.map(e=>e.ref));
  host.innerHTML=`<div class="research-head"><div><h3>哪些消息影响了预测？</h3><p class="research-copy">取消勾选一条消息，查看上涨概率如何变化。试算不会修改原预测。</p></div><label>预测周期 <select data-explain-h>${hChoices(initialH)}</select></label></div><div data-explain-summary></div><div class="research-toolbar"><button type="button" data-select="all">全部消息</button><button type="button" data-select="none">仅看行情</button><button type="button" data-select="positive">仅利好</button><button type="button" data-select="negative">仅利空</button></div><div data-explain-rows></div><p class="research-copy">边际贡献 = 综合上涨概率 − 移除一条事件后的概率，单位为百分点；非线性影响不能直接相加。这是模型内部敏感性分析，不是新闻导致股价变动的因果证明。</p>`;
  const update=()=>{
    const h=host.querySelector('[data-explain-h]').value, base=horizons[h]?.calculation;
    if(!base){host.querySelector('[data-explain-summary]').textContent='该周期暂无预测';return;}
    const active=events.filter(e=>selected.has(e.ref)); const current=researchRecalculate(active,base);
    const all=researchRecalculate(events,base);
    if(Math.abs(all.p-base.p)>1e-6){host.querySelector('[data-explain-summary]').textContent='当前预测暂不支持消息试算。'; host.querySelector('[data-explain-rows]').replaceChildren();return;}
    host.querySelector('[data-explain-summary]').innerHTML=`<div class="research-kpis research-explain-kpis"><div><span>仅看行情</span><strong>${researchPct(current.p0)}</strong><small>未校准</small></div><div><span>综合上涨概率</span><strong>${researchPct(current.p)}</strong><small>未校准</small></div><div><span>消息影响</span><strong class="${current.news_pp>=0?'research-positive':'research-negative'}">${researchSigned(current.news_pp)} pp</strong><small>相对行情预测</small></div><div><span>已选消息</span><strong>${active.length}/${events.length}</strong><small>情绪 ${current.S===null?'未知':researchSigned(current.S*100,1)}</small></div></div>`;
    // Keep rows in a stable order when checkboxes change; ranking is by the full-set removal contribution.
    const ordered=events.map(e=>({e,full:100*(all.p-researchRecalculate(events.filter(x=>x.ref!==e.ref),base).p)})).sort((a,b)=>Math.abs(b.full)-Math.abs(a.full));
    const rows=ordered.map(({e})=>{const checked=selected.has(e.ref);const contribution=checked?100*(current.p-researchRecalculate(active.filter(x=>x.ref!==e.ref),base).p):0;return `<tr><td><input aria-label="纳入${escapeHTML(e.label)}事件" type="checkbox" data-scenario-ref="${escapeHTML(e.ref)}" ${checked?'checked':''}></td><td><strong>${escapeHTML(e.label||e.type)}</strong><small class="research-table-small">${escapeHTML(researchSource(e.source))} · ${escapeHTML(e.body_kind==='body'?'正文':'标题/摘要')}</small><div class="research-event-text">${escapeHTML(e.quote||'')}</div><details><summary>来源与详情</summary><p>${escapeHTML(e.title||'')}</p><p>消息时间 ${escapeHTML((e.available_at||'未知').replace('T',' ').slice(0,16))}</p><p>质量 ${researchFmt(e.quality,3)} · 强度 ${researchFmt(e.intensity,3)} · 衰减 ${researchFmt(e.decay,3)}</p>${e.url&&/^https?:\/\//i.test(e.url)?`<a href="${escapeHTML(e.url)}" target="_blank" rel="noopener noreferrer">原始来源</a>`:''}${e.reconstructed_available_at?'<p>正文为事后补录</p>':''}</details></td><td>${researchSigned(e.sentiment,2)}</td><td>${researchFmt(e.effective_weight,4)}</td><td class="${contribution>=0?'research-positive':'research-negative'}">${checked?researchSigned(contribution,3)+' pp':'—'}</td></tr>`}).join('');
    host.querySelector('[data-explain-rows]').innerHTML=rows?`<div class="research-table-wrap research-event-table"><table><thead><tr><th>纳入</th><th>事件 / 证据</th><th>情感</th><th>有效权重</th><th>消息贡献</th></tr></thead><tbody>${rows}</tbody></table></div>`:'<p class="research-copy">缺少可计分事件，综合上涨概率退回市场概率。</p>';
    host.querySelectorAll('[data-scenario-ref]').forEach(input=>input.onchange=()=>{if(input.checked) selected.add(input.dataset.scenarioRef);else selected.delete(input.dataset.scenarioRef); update();});
  };
  host.querySelector('[data-explain-h]').onchange=update;
  host.querySelectorAll('[data-select]').forEach(b=>b.onclick=()=>{const mode=b.dataset.select;selected=new Set(events.filter(e=>mode==='all'||mode==='positive'&&e.sentiment>0||mode==='negative'&&e.sentiment<0).map(e=>e.ref));update();}); update();
}

function renderResearchDemo(host,data,code) {
  const first=data.cases.find(c=>c.code===code)||data.cases.find(c=>c.code==='600036')||data.cases[0];
  if(!first){host.textContent='没有可用的历史演示案例';return;}
  host.innerHTML=`<div class="research-head"><div><h2>历史演示案例</h2><p class="research-copy">用历史行情和补录的消息还原预测，再对照之后的实际走势。</p></div><label>个股案例 <select data-demo-stock>${data.cases.map(c=>`<option value="${escapeHTML(c.code)}" ${c===first?'selected':''}>${escapeHTML(c.name)} · ${escapeHTML(c.code)}</option>`).join('')}</select></label></div>${code&&first.code!==code?`<p data-case-notice class="research-copy">${escapeHTML(code)} 暂无历史演示，以下为其他股票的案例。</p>`:''}<div data-demo-body></div>`;
  const load=()=>{
    const c=data.cases.find(v=>v.code===host.querySelector('[data-demo-stock]').value); const target=host.querySelector('[data-demo-body]');
    const m=c.market; const rows=Object.entries(c.horizons);
    target.innerHTML=`<div class="research-case-title"><div><h3>${escapeHTML(c.name)} <small>${escapeHTML(c.code)}</small></h3><a class="case-return" href="/stock/${c.code}#stock-forecast" data-nav="/stock/${c.code}#stock-forecast">查看该股最新预测 →</a><p>预测时间 ${escapeHTML(c.anchor_ts.replace('T',' ').slice(0,16))}</p></div><strong>${researchFmt(c.anchor_close,2)} <small>CNY</small></strong></div>
      <div class="research-kpis"><div><span>当日涨跌</span><strong>${researchSigned(m.return_pct)}%</strong></div><div><span>相对沪深300</span><strong>${researchSigned(m.excess_pct)} pp</strong></div><div><span>成交量倍数</span><strong>${researchFmt(m.volume_multiple,2)}×</strong></div><div><span>计入事件</span><strong>${c.events.length}</strong><small>正向 ${c.events.filter(e=>e.sentiment>0).length} · 负向 ${c.events.filter(e=>e.sentiment<0).length}</small></div></div>
      <div class="research-section"><div class="research-head"><h3>预测与实际走势</h3><label>图表周期 <select data-chart-h>${hChoices(20)}</select></label></div><canvas class="forecast-canvas" width="700" height="255" aria-label="模拟价格路径与后来观察到的实际股价"></canvas><div class="research-legend"><span><i class="legend-path"></i>预测路径</span><span><i class="legend-median"></i>中位路径</span><span><i class="legend-real"></i>实际收盘价</span></div><div class="research-table-wrap"><table><thead><tr><th>周期</th><th>仅看行情</th><th>综合上涨概率</th><th>消息影响</th><th>实际涨跌幅</th><th>目标交易日</th></tr></thead><tbody>${rows.map(([h,v])=>`<tr><th>T+${h}</th><td>${researchPct(v.calculation.p0)}</td><td>${researchPct(v.calculation.p)}</td><td>${researchSigned(v.calculation.news_pp)} pp</td><td>${researchSigned(v.outcome.actual_return*100)}%</td><td>${escapeHTML(v.outcome.target_ts.slice(0,10))}</td></tr>`).join('')}</tbody></table></div><p class="research-copy">T+5 指预测日之后的第 5 个交易日。上涨概率未经校准，实际涨跌幅以预测日收盘价为基准。</p></div>
      <div class="research-section" data-demo-explain></div>`;
    const draw=()=>{const h=Number(target.querySelector('[data-chart-h]').value),v=c.horizons[h];forecastChart(target.querySelector('canvas'),{anchor_close:c.anchor_close,horizon:h,paths:c.paths.map(p=>p.slice(0,h).map(price=>[0,0,0,price])),kit:v.kit,actual_closes:v.outcome.actual_closes});};
    target.querySelector('[data-chart-h]').onchange=draw; draw();
    renderResearchExplanation(target.querySelector('[data-demo-explain]'),c.events,c.horizons);
  };
  host.querySelector('[data-demo-stock]').onchange=event=>{
    if (location.protocol!== "file:") history.replaceState(history.state,'','/forecast?case='+event.target.value);
    host.querySelector('[data-case-notice]')?.remove();
    load();
  }; load();
}

async function showResearchView(host,mode='demo',code) {
  host.textContent='正在加载历史案例…';
  const marker=document.createElement('span'); host.append(marker);
  try {const data=await researchData();if(!host.isConnected||!marker.isConnected)return; renderResearchDemo(host,data,code);}
  catch(error){if(marker.isConnected)host.textContent='历史案例暂不可用：'+error.message;}
}
