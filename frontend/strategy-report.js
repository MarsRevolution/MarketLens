function reasonLabel(code){
  return {ACTOR_MISMATCH:'回购主体不符',ACTOR_UNKNOWN:'回购主体待核',DUPLICATE:'重复事实',
    NOT_SEEN_AT_CUTOFF:'截止前未确认入库',TIME_UNAVAILABLE:'重建时点不合格'}[code]||code;
}

function manifestView(m,strategy){
  if(!m)return '<small>旧记录 · 事件角色未核验</small>';
  const {esc}=Desk;
  const roles={actor:'动作主体',lender:'贷款方',third_party:'第三方',unverified:'待复核'};
  const rejected=m.events.filter(e=>!e.accepted).length;
  return `<details ${rejected?'open':''}><summary>证据筛选 · 排除 ${rejected} / ${m.events.length} · ${{original:'原始限价',estimated:'推算限价',missing:'无价限'}[m.limits]}</summary>
    <p>截止 ${esc(m.cutoff_at)} · 原始 ${esc(m.raw_input_hash?.slice(0,12))} → 筛选后 ${esc(m.selected_hash.slice(0,12))}</p>
    ${m.events.map(e=>`<details><summary>${e.accepted?(strategy==='A'?'仅展示':'通过'):esc(e.reasons.map(reasonLabel).join('、'))} · ${esc(roles[e.role])} · ${esc(e.title)}</summary>
    <p>${esc(e.evidence_span)}</p><p>主体 ${esc(e.actor)} · 受益方 ${esc(e.beneficiary)} · 放贷方 ${esc(e.lender)} · 权重 ${esc(e.weight)} · 原评分 ${esc(e.original_sentiment)}</p>
    <p>发布 ${esc(e.published_at)} · 首次入库 ${esc(e.seen_at)} · 版本生效 ${esc(e.effective_at)} · ${e.strict_visible?'严格可见':'严格时点未通过'}</p>
    <p>${esc(e.source)} · ${esc(e.event_id)} · 版本 ${esc(e.version_id)} · 去重簇 ${esc(e.cluster_id.slice(0,12))} · 代表版本 ${esc(e.representative?.slice(0,12))}</p></details>`).join('')}</details>`;
}

function showReport(host,data,locked,day,api) {
  const {pct,num,action,esc}=Desk, $=id=>host.querySelector('#'+id);
  const batch=data.config.batch;
    const ds=data.days, last=ds.at(-1), m=data.metrics, cfg=data.config;
    const paired=locked && ['engine_version','model_version','rules','data_hash'].every(k=>data[k]!=null&&JSON.stringify(locked[k])===JSON.stringify(data[k])) && ['code','start','end','batch','capital','commission','minimum','transfer','tax','slip','strict_limits'].every(k=>locked.config[k]===cfg[k]);
    const quality=data.qualification, cost=data.costs;
    const valid=data.benchmarks?.hold?.available, stats=data.trade_stats, a=data.coverage;
    const cards=[['策略净收益',m.net,'#49d8b1'],['买入持有',valid?last.hold-1:null,'#64aaff'],['沪深 300',last.index-1,'#edb767'],['最大回撤',m.drawdown,'#f78289']];
    if(paired) cards.push(['锁定结果',locked.metrics.net,'#c1a0ff']);
    $('report').innerHTML=`<div class="vline result-heading"><h2>${esc(ds[0].snapshot.name)} <span>${cfg.code} · 策略 ${cfg.strategy}</span></h2><span>${cfg.start} — ${cfg.end}</span>
      <a class="inline-link" href="${API}/strategy/runs/${data.run_id}/export">导出完整账本</a><button id="csvDays">导出日账 CSV</button></div>
      <div class="run-note">本金 ¥${num(cfg.capital)}　入场 ${pct(cfg.entry)}　仓位上限 ${pct(cfg.cap)}　${cfg.strict_limits?'仅原始限价':'允许推算限价'}　${quality?`严格时点可见 ${quality.strict_visible} / ${quality.total} 次`:'历史记录 · 事件角色未核验'}${data.model_version==='unverified'?'　模型版本未核验':''}</div>
      ${locked&&!paired?'<div class="warn">对照需股票、日历、数据版本、资金与成本口径一致</div>':''}
      <div class="vcards">${cards.map(([k,v,c])=>`<div>${k}<strong style="color:${c}">${pct(v)}</strong></div>`).join('')}<div>胜率 · ${m.closed} 笔平仓<strong>${pct(m.win_rate)}</strong></div></div>
      ${!valid?`<div class="warn">${esc(data.benchmarks?.hold.reason||'旧账缺少基准状态')} · 买入持有不可比，暂不计算相对收益</div>`:`<div>相对持有 ${num(m.excess_hold*100)} 个百分点 · 相对指数 ${num(m.excess_index*100)} 个百分点</div>`}
      <div id="comparison" role="status"></div>
      <div class="chart-grid">
      <section class="panel chart-ledger"><div class="vline"><h2>累计收益与回撤</h2><span>${ds.length} 个交易日 · 选择日期查看信号</span></div>
      <div class="vline" id="legend"></div><svg id="curve" role="img" aria-label="收益与回撤曲线"></svg>
      <input id="cursor" aria-label="交易日" type="range" min="0" max="${ds.length-1}">
      </section><section class="panel" id="ticket"></section></div>
      <details class="panel report-details"><summary>回测口径与数据来源</summary>
      <p>引擎 ${esc(data.version)} · ${esc(data.model||'旧报告')} · 模型版本 ${esc(data.model_version)} · 运行编号 ${esc(data.run_id)}</p>
      <p>有预测 ${a.forecasts}/${a.sessions} 日 · 有情感评分 ${a.sentiment} 日 · 原始限价 ${a.sessions-a.missing_limits} 日 · 权益 ${a.resolved?.length??0} 次</p>
      </details>
      ${quality?`<section class="panel"><b>历史重建 · ${cfg.visibility_mode==='strict'?'严格入库时点':'重建时点'} · ${cfg.role_policy==='archived'?'原归档':'回购主体校验'}</b>
      <p>事件通过 ${quality.accepted} / ${quality.total} 次，严格时点可见 ${quality.strict_visible} 次 · 推算限价 ${quality.limits.estimated||0} 日，缺失 ${quality.limits.missing||0} 日</p>
      ${Object.entries(quality.exclusions).map(([k,n])=>esc(reasonLabel(k))+' '+n+' 次').join(' · ')}
      ${quality.changed_days.length?`<button data-jump="${ds.findIndex(d=>d.date===quality.changed_days[0])}">查看首次筛除日</button>`:''}
      <p>已实现 ¥${num(cost.realized)} · 未实现 ¥${num(cost.unrealized)} · 佣金 ¥${num(cost.commission)} · 税 ¥${num(cost.tax)} · 过户 ¥${num(cost.transfer)} · 价内滑点 ¥${num(cost.slip)}</p>
      <small>输入清单 ${esc(data.manifest_hash.slice(0,16))}</small>
      ${'AB'.includes(cfg.strategy)&&data.model!=='price2025'?'<button id="study">对比信号来源与收益差异</button><div role="status" id="studyResult"></div>':''}</section>`:''}
      <div id="evidence" class="panel"></div>
      ${a.resolved?.length?`<details class="panel"><summary>区间权益及到账</summary>${a.resolved.map(v=>`<p>登记 ${esc(v.record)} · 除权 ${esc(v.ex)} · 到账 ${esc(v.pay)} · 每股派 ¥${v.cash} · 送股 ${v.bonus} · 转增 ${v.transfer} · ${esc(v.source)}</p>`).join('')}</details>`:''}
      ${stats?`<div class="vline">${[['买入信号','buy_signals'],['买入成交','buys'],['拒绝','rejected'],['顺延尝试','deferred'],['期末待单','pending']].map(([label,k])=>`<button data-filter="${k}">${label} ${stats[k]}</button>`).join('')}<button data-filter="">全部</button>
      ${!stats.buy_signals?'本段没有符合条件的买入信号。查看逐项筛选结果。':!stats.buys&&stats.pending?'期末待买，尚未到下一开盘。':!stats.buys?'买单全部被拒，请核对限价和一手预算。':!m.closed?'尚未平仓，胜率不可计算。':''}</div>`:''}
      <section class="panel"><h2>成交与拒单</h2><div class="table-scroll"><table class="quote-table"><thead><tr>
      ${['信号日','执行日','操作','状态','股数','成交价','税费 ¥','滑点 ¥','净损益 ¥','原因'].map(k=>`<th>${k}</th>`).join('')}</tr></thead>
      <tbody>${ds.map((d,i)=>{const t=d.execution;return t?`<tr data-trade="${i}"><td><button data-jump="${ds.findIndex(x=>x.date===t.signal_date)}">${t.signal_date}</button></td><td><button data-jump="${i}">${d.date}</button></td><td>${action[t.side]}</td><td>${t.status}</td><td>${t.quantity}</td><td>${t.quantity?t.price.toFixed(5):'—'}</td><td>${num(t.fee)}</td><td>${num(t.slip)}</td><td>${num(t.pnl)}</td><td>${esc(t.error||t.reason)}${budget(t)}</td></tr>`:''}).join('')||'<tr><td colspan="10">区间内没有执行记录</td></tr>'}</tbody></table></div>
      <p>期末资产 ¥${num(last.assets)}　持仓 ${last.shares} 股　平仓 ${m.closed} 笔　胜率 ${pct(m.win_rate)}　盈亏比 ${num(m.payoff)}　平均仓位 ${pct(m.avg_weight)}　换手 ${pct(m.turnover)}</p>
      <p>等仓位持有 ${pct(data.benchmarks?.equal.net)}　零摩擦 ${pct(data.scenarios.free)}　双倍滑点 ${pct(data.scenarios.double)}　成本占本金 ${pct(m.cost_ratio)}</p>
      <p>峰值 ${m.peak}　谷底 <button data-jump="${ds.findIndex(x=>x.date===m.trough)}">${m.trough}</button>　修复 ${m.recovery==null?'未完成':m.recovery+' 个交易日'}</p>
      <span>历史样本已用于调参，新闻可能事后修订。指数按收盘价归一化，不计费用。短期表现及少量成交无法验证稳定性。运行 ${data.run_id.slice(0,12)}</span></section>
      <details class="panel"><summary>逐日日账与风险</summary>${ds.map((d,i)=>`<p><button data-jump="${i}">${d.date}</button>　${action[d.signal.signal]} · ¥${num(d.assets)} · ${d.shares} 股 · ${esc(d.alerts.join(' · '))}</p>`).join('')}</details>
      <section id="scoreAudit" class="panel" ${cfg.strategy==='B'?'':'hidden'}>正在计算五日校准误差…</section>
      <section class="panel"><div class="vline"><h2>滚动验证</h2><button id="walk">对照五种策略</button></div>
        <p>按完整批次划分 80 日训练、35 日验证、10 日测试。固定使用默认费用与候选阈值，剔除跨期标签，跨已核实权益日连续记账，未核实事件阻断回测。</p>
        <div id="folds"></div></section>`;
    $('csvDays').onclick=()=>{
      const rows=[['运行','日期','信号','理由','目标仓位','委托号','状态','成交股数','成交价','费用','现金','持股','应收','资产','净收益率','回撤','持有收益率','等上限持有收益率','沪深300收益率','限价来源','证据摘要']];
      for(const d of ds){
        const t=d.execution||{},e=d.snapshot.evidence_manifest;
        rows.push([data.run_id,d.date,d.signal.signal,d.signal.reason,d.signal.target_weight,t.order_id,t.status,t.quantity,t.price,t.fee,d.cash,d.shares,d.equity?.due,d.assets,d.nav-1,d.dd,d.hold==null?null:d.hold-1,d.equal==null?null:d.equal-1,d.index-1,e?.limits,e?.selected_hash]);
      }
      const quote=x=>'"'+String(x??'').replaceAll('"','""')+'"';
      const a=document.createElement('a');
      a.download='MarketLens-'+data.run_id.slice(0,12)+'.csv';
      a.href=URL.createObjectURL(new Blob(['\ufeff'+rows.map(r=>r.map(quote).join(',')).join('\r\n')],{type:'text/csv;charset=utf-8'}));
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
    };
    if(!data.evidence_schema)$('scoreAudit').textContent='旧版本缺少完整证据，保留归档数值。';
    else if(cfg.strategy==='B'){
      const auditBox=$('scoreAudit');
      const path='/strategy/runs/'+data.run_id+'/diagnostics';
      api(path).then(v=>{
        if(!auditBox.isConnected)return;
        const c=v.counts, err=n=>n==null?'—':n.toFixed(4);
        const titles={original:'原融合规则',calibrated:'校准后融合',relative:'相对强度'};
        auditBox.innerHTML=`<div class="vline"><h2>信号与校准诊断</h2>
          <a class="inline-link" href="${API+path}" target="_blank" rel="noopener">逐日分数与成交明细 ↗</a></div>
          <p>${v.days} 天中，${c.low||0} 天低于入场阈值，${c.missing||0} 天缺少情绪，${c.weak||0} 天情绪未达标。通过两项筛选 ${c.eligible||0} 天，持仓和风控仍会影响成交。</p>
          <span>原分数 P10 / 中位 / P90　${v.distribution.map(pct).join(' / ')}</span>
          ${v.start?`<p>五日 Brier 误差（越低越好） · ${v.tested} 个可核验结果</p>
          <div class="vcards"><div>原分数<strong>${err(v.brier.raw)}</strong></div><div>逐日校准<strong>${err(v.brier.calibrated)}</strong></div><div>历史上涨频率<strong>${err(v.brier.baseline)}</strong></div></div>
          <p>${v.start} 至 ${v.end} · 三组从同一天空仓起算，独立于上方全区间账本</p>
          <div class="table-scroll"><table class="quote-table"><thead><tr><th>策略</th><th>收益</th><th>最大回撤</th><th>平仓</th><th>成本占比</th></tr></thead><tbody>
          ${Object.entries(v.comparisons).map(([k,m])=>`<tr><td>${titles[k]}</td><td>${pct(m.net)}</td><td>${pct(m.drawdown)}</td><td>${m.closed}</td><td>${pct(m.cost_ratio)}</td></tr>`).join('')}</tbody></table></div>
          <details><summary>查看对照方法</summary><p>以已结算的未来五日涨跌作为标签，剔除跨权益日样本。累计 40 个标签后，逐日用最近至多 120 个标签做逻辑校准。五日窗口存在重叠。</p>
          <p>相对强度组比较过去至多 60 日的融合分数。排名达到前 20%、收盘价高于 20 日前且无负面情绪才考虑入场。排名落至后 40% 或出现强负面信号则退出。沿用当前交易成本及止损止盈。三组仅作历史研究。</p></details>`:'<p>已结算标签尚不足以进行对照，请扩大日期范围。</p>'}`;
      }).catch(err=>{auditBox.textContent=err.message;});
    }
    if(data.model && data.model!=='kit') $('walk').closest('section').hidden=true;
    $('walk').onclick=async e=>{
      const target=$('folds');
      e.target.disabled=true;
      target.textContent='正在按时间窗口计算各策略表现…';
      try{
        const w=await api('/strategy/walk/'+cfg.code+'?'+new URLSearchParams({batch,visibility_mode:cfg.visibility_mode||'reconstructed',role_policy:cfg.role_policy||'archived'}));
        if(!w.groups?.A){target.textContent=w.reason_code==='MISSING_FORECAST'?w.status:w.reason_code==='UNRESOLVED_ACTION'?'权益未核实，无有效连续测试折':`完整批次 ${w.actual_sessions??a.sessions} 日，首折需 125 日，还差 ${Math.max(0,125-(w.actual_sessions??a.sessions))} 日`;return;}
        const names={A:'纯盘面',B:'融合规则',C:'群体决策',D:'证据复核',E:'信誉反馈'};
        target.innerHTML=`<p>${w.groups.A.start} — ${w.groups.A.end} · ${w.status}</p>
          <div class="table-scroll"><table class="quote-table"><thead><tr><th>策略</th><th>收益</th><th>回撤</th><th>持有超额</th><th>指数超额</th><th>平仓</th><th>平均仓位</th><th>成本占比</th></tr></thead>
          <tbody>${Object.entries(w.groups).map(([k,v])=>`<tr><td>${k} · ${names[k]}</td><td>${pct(v.net)}</td><td>${pct(v.drawdown)}</td><td>${pct(v.excess_hold)}</td><td>${pct(v.excess_index)}</td><td>${v.closed}</td><td>${pct(v.avg_weight)}</td><td>${pct(v.cost_ratio)}</td></tr>`).join('')}</tbody></table></div>
          <p>日收益差的 95% 区间 · 5 日分块重采样</p>
          ${Object.entries(w.intervals).map(([k,v])=>`<div>${k}　${v.daily_mean_95.map(pct).join(' 至 ')}　${v.insufficient?'证据不足':''}</div>`).join('')}
          <details><summary>查看各折阈值与测试收益</summary>${w.folds.map(x=>`<p>${x.test.join(' 至 ')} · 入场 ${pct(x.entry)} · ${Object.entries(x.returns).map(([k,v])=>k+' '+pct(v)).join('　')||'未纳入连续区间'}</p>`).join('')}</details>`;
      }catch(err){target.textContent=err.message;e.target.disabled=false;}
    };
    const svg=$('curve'), slider=$('cursor');
    function budget(t){
      return t?.one_lot?`<br>预算 ¥${num(t.budget)} · ${t.lot} 股含费 ¥${num(t.one_lot)} · 差 ¥${num(t.shortfall)} · 最低本金 ¥${num(t.minimum_cash)}`:'';
    }
    let pos=0;
    const series=[['nav',0],['hold',1],['index',2],['pin',4]].filter(([k])=>k==='pin'?paired:k!=='hold'||valid).map(([k,i])=>({
      k,c:cards[i][2],title:cards[i][0],points:(k==='pin'?locked.days:ds).map(d=>d[k==='pin'?'nav':k]==null?null:d[k==='pin'?'nav':k]-1),visible:true
    }));
    function legend(){
      $('legend').innerHTML=series.map((s,i)=>`<button style="color:${s.c}" aria-pressed="${s.visible}" data-line="${i}"><i class="line-key ${s.k}"></i>${s.title}</button>`).join('');
    }
    legend();
    $('legend').onclick=e=>{
      const s=series[e.target.dataset.line];
      if(!s||s.visible&&series.filter(x=>x.visible).length===1)return;
      s.visible=!s.visible;legend();draw();
    };
    function draw(){
      const w=Math.max(260,svg.clientWidth), x=i=>48+(w-62)*i/Math.max(1,ds.length-1);
      const shown=series.filter(s=>s.visible), values=shown.flatMap(s=>s.points);
      const hi=Math.max(.01,...values),lo=Math.min(-.01,...values);
      const y=v=>15+180*(hi-v)/(hi-lo);
      const line=(a,fn,c,dash='')=>`<polyline stroke-dasharray="${dash}" points="${a.map((v,i)=>v==null?'':x(i)+','+fn(v)).join(' ')}" stroke="${c}" stroke-width="2" stroke-linejoin="round" fill="none"/>`;
      svg.setAttribute('viewBox',`0 0 ${w} 290`);
      svg.innerHTML=[hi,0,lo].map(v=>`<text x="0" y="${y(v)+3}">${(100*v).toFixed(1)}%</text><path d="M48 ${y(v)}H${w}" stroke="#2b394b"/>`).join('')+
        (series[0].visible?`<defs><linearGradient id="returnFill" x2="0" y2="1"><stop stop-color="#44d8b1" stop-opacity=".22"/><stop offset="1" stop-color="#44d8b1" stop-opacity=".01"/></linearGradient></defs><path fill="url(#returnFill)" d="M48 195 ${ds.map((d,i)=>'L'+x(i)+' '+y(d.nav-1)).join(' ')} L${x(ds.length-1)} 195Z"/>`:'')+
        shown.map(s=>line(s.points,y,s.c,s.k==='index'?'3 4':s.k==='hold'?'10 5':'')).join('')+
        (series[0].visible?ds.map((d,i)=>d.execution||d.pending?`<text x="${x(i)-5}" y="${y(d.nav-1)-4}" style="fill:#fff">${d.execution?(d.execution.quantity?(d.execution.side==='BUY'?'▲':'▼'):'×'):'○'}</text>`:'').join(''):'')+
        line(ds.map(d=>d.dd),v=>215+42*v/(m.drawdown||1),cards[3][2])+
        `<text x="0" y="230">回撤</text><path d="M${x(pos)} 6V262" stroke="#ddd" stroke-dasharray="3 4"/><circle cx="${x(pos)}" cy="${y(shown[0].points[pos]??0)}" r="4" fill="#49d8b1"/>`+
        Array.from({length:Math.min(ds.length,w<520?3:6)},(_,i)=>{const j=Math.round(i*(ds.length-1)/Math.max(1,Math.min(ds.length,w<520?3:6)-1));return `<text x="${x(j)-16}" y="282">${ds[j].date.slice(5)}</text>`}).join('');
    }
    function inspect(i){
      pos=Math.max(0,Math.min(i,ds.length-1));slider.value=pos;
      const d=ds[pos],s=d.signal,v=s.swarm,t=d.execution;
      slider.setAttribute('aria-valuetext',d.date);
      $('ticket').innerHTML=`<div class="date-step"><button id="prev" aria-label="上一交易日" ${pos===0?'disabled':''}>‹</button><b>${d.date}</b><button id="next" aria-label="下一交易日" ${pos===ds.length-1?'disabled':''}>›</button></div>
      <div class="day-action"><strong class="${s.signal==='BUY'?'up':s.signal==='SELL'?'down':''}">${action[s.signal]}</strong>${esc(s.reason)}</div>
      <div class="day-metrics">${[['目标仓位',pct(s.target_weight)],['当前仓位',pct(d.weight)],['方向分数',pct(s.p)],['情感评分',num(s.S)],['现金','¥'+num(d.cash)],['持仓',d.shares+' 股']].map(([label,value])=>`<div><span>${label}</span><b>${value}</b></div>`).join('')}</div>
      <p>开盘 · ${t?esc(t.status)+' '+action[t.side]+' '+esc(t.error||t.quantity+' 股'):'无执行'}${budget(t)}</p>
      <p>收盘 · ${action[s.signal]} ${s.estimate?' · 预估'+budget(s.estimate):''}</p>
      <p>待单 · ${d.pending?esc(d.pending.signal_date)+' '+action[d.pending.side]:'无'}</p>
      <details><summary>价格与账户明细</summary><p>限价 ${d.snapshot.bar.upper?'原始记录':d.snapshot.bar.estimated_limits?'规则推算':'缺失'} · ${num((d.snapshot.bar.estimated_limits||d.snapshot.bar).lower)} — ${num((d.snapshot.bar.estimated_limits||d.snapshot.bar).upper)}
      ${d.snapshot.bar.action?` · 除权日每股派 ${d.snapshot.bar.action.cash} 元，送转 ${d.snapshot.bar.action.bonus+d.snapshot.bar.action.transfer} 股`:''} · 股息到账 ¥${num(d.equity?.paid)} · 应收 ¥${num(d.equity?.due)}</p>
      ${d.snapshot.forecast?.neighbors?`<details><summary>相似行情 · 查看已结算样本日期</summary>${esc(d.snapshot.forecast.neighbors.join(' · '))}</details>`:''}
      <p>净值 ${d.nav.toFixed(4)}　回撤 ${pct(d.dd)}</p></details>
      ${(d.risk_events||[]).map(r=>`<p>${Desk.riskText(r)} · ${esc(r.resolution)}</p>`).join('')}
      ${!d.risk_events?esc(d.alerts.join(' · ')):''}
      <details><summary>逐项条件</summary>${(s.checks||[]).map(c=>`<p>${esc(c.field)}　${num(c.actual)} ${esc(c.op)} ${num(c.threshold)}　${c.passed?'满足':'未满足'}</p>`).join('')}</details>`;
      $('evidence').innerHTML=`
      ${v?`<p>有效 ${v.valid}/36 票 · 买 ${pct(v.buy)}　观望 ${pct(v.hold)}　卖 ${pct(v.sell)}　净共识 ${num(v.mu)}　极化 ${num(v.polar)}　熵 ${num(v.entropy)}</p>
      <details><summary>逐票查看规则依据</summary>
      <p>群体仓位上限 ${pct(v.cap)} · 按角色组重采样的敏感区间 ${v.cap_interval?.map(pct).join(' — ')||'未记录'}。同组共享数据。</p>
      ${v.votes.map(x=>`<div>${esc(x.id)} · ${x.vote!=null?['卖','观望','买'][x.vote+1]:'弃权'}　${esc(x.basis)} ${num(x.score)}　阈值 ±${x.threshold.toFixed(4)}　置信度 ${pct(x.confidence)} ${esc(x.refs.join(' '))}</div>`).join('')}</details>`:''}
      <details><summary>${s.review?esc(s.review.reason)+' · ':''}事件与样本依据（${d.snapshot.events.length}）</summary>
      ${s.review?`<p>混合检索 · ${esc(s.review.retrieval?.model)} + BM25</p>${s.review.retrieval?.hits?.map(h=>`<p>${esc(h.kind)} · ${esc(h.id)} · 余弦 ${num(h.cosine)} · BM25 ${num(h.bm25)} · 综合 ${num(h.score)}<br>${esc(h.document.title||h.document.description||h.document.reason)}</p>`).join('')}`:''}
      ${Object.entries(Object.groupBy(d.snapshot.events,e=>e.title)).map(([title,events])=>`<details><summary>${esc(title)} · ${events.length} 条</summary>${events.map(e=>`<p>${data.evidence_schema?(cfg.strategy==='A'?'仅展示':'入模'):'旧版记录'} · ${esc(e.id)} / ${esc(e.version_id)} · 权重 ${esc(e.effective_weight)} · 情感 ${esc(e.sentiment)} · ${esc(e.source)} · ${esc(e.published_at)} · ${esc(e.title)}<br>${esc(e.quote||'')} ${s.review?.refs?.includes(e.id)?' · 已引用':''} ${/^https?:\/\//i.test(e.url)?`<a class="inline-link" target="_blank" rel="noopener noreferrer" href="${esc(e.url)}">查看来源</a>`:''}</p>`).join('')}</details>`).join('')}
      ${d.snapshot.recalculation?Object.entries(d.snapshot.recalculation).map(([k,x])=>`${k} 复算 ${esc(x.value)} · 误差 ${esc(x.delta)}`).join(' / '):''}
      样本 ${esc(d.snapshot.sample_id||'缺失')} · ${s.anchor_ts}</details>
      ${manifestView(d.snapshot.evidence_manifest,cfg.strategy)}`;
      $('prev').onclick=()=>inspect(pos-1);$('next').onclick=()=>inspect(pos+1);draw();
    }
    svg.onclick=e=>inspect(Math.round((e.clientX-svg.getBoundingClientRect().left-48)/(svg.clientWidth-62)*(ds.length-1)));
    slider.oninput=()=>inspect(+slider.value);
    host.querySelectorAll('[data-jump]').forEach(b=>b.onclick=()=>{inspect(+b.dataset.jump);svg.scrollIntoView({block:'center'});});
    host.querySelectorAll('tr[data-trade]').forEach(tr=>[...tr.cells].forEach((td,i)=>td.dataset.label=tr.closest('table').tHead.rows[0].cells[i].textContent));
    const focus=ds.findIndex(d=>d.date===day);
    inspect(focus<0?ds.length-1:focus);
    if(locked && locked.run_id!==data.run_id){
      const box=$('comparison');
      box.textContent='正在核对两份运行…';
      api('/strategy/compare',{left_run_id:locked.run_id,right_run_id:data.run_id}).then(r=>{
        if(!box.isConnected)return;
        if(!r.comparable){
          box.textContent='无法配对，请统一条件后按相同区间从空仓重新回测。差异项 '+r.blocked_by.map(Desk.fieldName).join('、')+'，重叠 '+r.overlap.length+' 日';
          return;
        }
        const ticket=t=>[action[t.signal],pct(t.target),t.status,t.quantity?t.quantity+' 股 × ¥'+num(t.price):'',t.error||t.reason].filter(Boolean).join(' · ');
        box.innerHTML=`<details class="panel" open><summary>对照 → 当前 · ${r.changes.length} 个变化日 · 净收益变化 ${num(r.delta.net*100)} 个百分点</summary>
          ${Object.entries(r.differences).map(([k,[a,b]])=>Desk.diffText(k,a,b)).join('，')}
          ${r.changes.map(x=>`<p><button data-pair="${x.date}">${x.date}</button> ${esc(x.kind)} · ${esc(ticket(x.left))} → ${esc(ticket(x.right))}</p>`).join('')}</details>`;
        box.querySelectorAll('[data-pair]').forEach(b=>b.onclick=()=>{inspect(ds.findIndex(x=>x.date===b.dataset.pair));svg.scrollIntoView({block:'center'});});
      }).catch(e=>box.textContent=e.message);
    }
    if($('study'))$('study').onclick=async e=>{
      const button=e.currentTarget,box=$('studyResult');
      button.disabled=true;box.textContent='按冻结输入重新撮合…';
      try{
        const r=await api('/strategy/research',{run_ids:[data.run_id]});
        const names={A:'纯盘面',B:'主体校验 B',archived:'原归属 B',direction:'仅融合方向',sentiment:'仅情感过滤',drop_top:'删除最高权重事件',delay:'文本延迟一日'};
        box.innerHTML=`<p>${esc(r.protocol.classification.replace('开发集重建','历史调参样本'))}</p>
        ${Object.entries(r.samples[0].groups).map(([k,v])=>`<div>${names[k]}　净收益 ${pct(v.net)} · 回撤 ${pct(v.drawdown)} · 平仓 ${v.closed} 笔 · 平均仓位 ${pct(v.avg_weight)}</div>`).join('')}
        <p>日收益差的 95% 区间 · 同步分块重采样 ${r.protocol.resamples} 次</p>
        ${Object.entries(r.pairs).map(([k,v])=>`<p>B − ${k==='A'?'A':'等上限持有'} · ${v.comparable?v.n+' 日，均值 '+pct(v.mean):'不可比'}<br>
          ${Object.entries(v.intervals).map(([n,[l,h]])=>n+' 日块 '+pct(l)+' 至 '+pct(h)+(l<=0&&h>=0?'（方向未确定）':'')).join(' · ')||'样本不足'}</p>`).join('')}`;
      }catch(err){box.textContent=err.message;}
      finally{button.disabled=false;}
    };
    host.querySelectorAll('[data-filter]').forEach(b=>b.onclick=()=>{
      const key=b.dataset.filter;
      const match=d=>({buys:d.execution?.side==='BUY'&&d.execution.quantity,buy_signals:d.signal.signal==='BUY',pending:d===last&&d.pending,rejected:d.execution?.status==='拒绝',deferred:d.execution?.status==='顺延'})[key];
      const i=ds.findIndex(match);
      if(i>=0)inspect(i);
      host.querySelectorAll('[data-trade]').forEach(tr=>{
        const d=ds[+tr.dataset.trade];
        tr.hidden=key==='buy_signals'?d.execution.side!=='BUY':!!key&&!match(d);
      });
    });
    const observer=new ResizeObserver(()=>svg.isConnected?draw():observer.disconnect());observer.observe(svg);Desk.signal.addEventListener('abort',()=>observer.disconnect(),{once:true});return ()=>observer.disconnect();
  }
