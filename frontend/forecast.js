function renderForecastHome(target) {
  const code = new URLSearchParams(location.search).get('case');
  target.innerHTML = `<div class="forecast-intro"><div><h1>走势预测</h1>
    <p>搜索股票名称或代码，查看未来 1、3、5 和 20 个交易日的上涨概率，以及新闻和公告对预测的影响。</p></div>
    <button type="button" class="primary-button" data-forecast-search>选股预测</button></div>
    <div class="forecast-shortcuts" hidden></div>
    <section class="panel research-showcase" data-cases></section>`;
  const cases = target.querySelector('[data-cases]');
  showResearchView(cases,'demo',code);
  const shortcuts = target.querySelector('.forecast-shortcuts');
  const codes = [...new Set([...watchCodes(), ...recentCodes()])].filter(x=>/^\d{6}$/.test(x)).slice(0,6);
  if (codes.length) {
    shortcuts.hidden=false;
    shortcuts.innerHTML='<span>自选与最近浏览</span>'+codes.map(x=>`<a data-nav="/stock/${x}#stock-forecast" href="/stock/${x}#stock-forecast">${x}</a>`).join('');
    shortcuts.querySelectorAll('a').forEach((link,i)=>getJSON('/stocks/'+codes[i]).then(stock=>{
      if (stock?.name) link.textContent=stock.name+' '+codes[i];
    }).catch(()=>{}));
  }
}

function mountStockForecast(code) {
  const target = document.querySelector('#stock-forecast');
  const name = document.querySelector('.stock-name')?.textContent || code;
  target.innerHTML = `<div class="research-head"><div><h2 class="section-title">走势预测 · ${escapeHTML(name)}</h2>
    <p class="research-copy">结合近期行情、新闻与公告，估算未来 1 至 20 个交易日收盘价高于基准收盘价的概率。</p></div>
    <form class="forecast-actions"><button class="primary-button">生成预测</button>
    <a class="inline-link" href="/forecast?case=${code}" data-nav="/forecast?case=${code}">查看历史复盘</a></form></div>
    <p class="research-copy" role="status">正在查找最近一次预测…</p><div data-forecast-result></div>`;
  const form = target.querySelector('form');
  const submit = form.querySelector('button');
  const status = target.querySelector('[role=status]');
  const result = target.querySelector('[data-forecast-result]');
  const strategy = document.createElement('a');
  strategy.className = 'inline-link';
  strategy.textContent = '查看交易信号 →';
  strategy.href = '/strategy?code=' + encodeURIComponent(code);
  target.append(strategy);
  let active;
  const display = (value, signal) => {
    status.textContent = `${value.mode === 'reconstructed' ? '历史回放' : '预测时间'} · ${value.anchor_ts.replace('T',' ').slice(0,16)}（北京时间） · 基准收盘价 ${format(value.anchor_close)} 元`;
    submit.textContent='更新预测';
    renderForecast(result, value, signal);
    target.querySelector('[data-ticket]')?.remove();
    const ticket = document.createElement('div');
    ticket.dataset.ticket = '';
    strategy.before(ticket);
    forecastRequest('/strategy/forecasts/'+encodeURIComponent(value.id), undefined, signal).then(s=>{
      const label={BUY:'买入',HOLD:'观望',SELL:'卖出'}[s.signal];
      ticket.textContent=`${s.anchor_ts.slice(0,10)} · 5 日融合 · 空仓试算　${label} · ${s.reason}　目标仓位 ${(100*s.target_weight).toFixed(1)}%　方向分数 ${(100*s.p).toFixed(2)}%　情感 ${s.S==null?'缺失':s.S.toFixed(2)}　仅供模拟 · 未关联账户，未校验历史回撤锁`;
      ticket.insertAdjacentHTML('beforeend',manifestView(s.evidence,'B'));
    }).catch(()=>{ ticket.textContent='本次预测暂无交易信号。'; });
    strategy.textContent = '查看历史交易信号与回测 →';
    strategy.href = '/strategy?code=' + encodeURIComponent(code) + '&date=' + value.anchor_ts.slice(0,10)+'&forecast_id='+encodeURIComponent(value.id);
  };
  const initial = new AbortController();
  active = initial;
  forecastRequest(`/stocks/${code}/forecasts/latest`, undefined, initial.signal).then(value => {
    if (active !== initial || !target.isConnected || route().code !== code) return;
    if (value && value.mode !== 'reconstructed') display(value, initial.signal);
    else status.textContent='暂无最新预测，点击「生成预测」查看走势。';
  }).catch(error => {
    if (active === initial && target.isConnected) status.textContent = '暂时无法读取上次预测，可重新生成。';
  });
  form.onsubmit = async event => {
    event.preventDefault();
    active?.abort();
    const controller = new AbortController();
    active = controller;
    const live = () => target.isConnected && active === controller && route().code === code;
    const signal = controller.signal;
    const body = {anchor_ts:null, mode:'frozen'};
    submit.disabled = true;
    status.textContent = '正在整理行情与资讯…';
    result.replaceChildren();
    try {
      const created = await forecastRequest(`/stocks/${code}/forecasts`, body, signal);
      let job = created;
      for (let attempt = 0; !job.forecast_id && attempt < 240; attempt++) {
        if (!live()) return;
        await new Promise(resolve => setTimeout(resolve, 2500));
        if (!live()) return;
        job = await forecastRequest(`/analysis/jobs/${created.job_id}`, undefined, signal);
        if (job.status === 'failed') throw new Error(job.error);
        status.textContent = '正在估算未来走势，请稍候…';
      }
      if (!job.forecast_id) throw new Error('任务仍在进行，任务号 ' + created.job_id);
      const value = await forecastRequest(`/forecasts/${job.forecast_id}`, undefined, signal);
      if (!live() || value.code !== code) return;
      display(value, signal);
    } catch (error) {
      if (live()) status.textContent = error.message.startsWith('任务仍') ? '预测仍在生成，请稍后回来查看。' : '暂时无法生成预测，请稍后重试或查看历史复盘。';
    } finally {
      if (live()) submit.disabled=false;
    }
  };
}

async function forecastRequest(path, body, signal) {
  const options = body === undefined ? {signal} : {signal, method: 'POST',
    headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
  const response = await fetch(API + path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data?.error?.message || '预测服务暂时不可用');
  return data;
}

function forecastChart(canvas, value) {
  const ctx = canvas.getContext('2d');
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const all = value.paths.map(path => [value.anchor_close, ...path.map(row => row[3])]);
  const real = value.actual_closes || [];
  const flat = [...all.flat(), ...real];
  const min = Math.min(...flat), max = Math.max(...flat);
  const x = step => 54 + step / value.horizon * 610;
  const y = price => 220 - (price - min) / (max - min || 1) * 190;
  const line = (prices, color, width) => {
    ctx.beginPath();
    prices.forEach((price, i) => i ? ctx.lineTo(x(i), y(price)) : ctx.moveTo(x(i), y(price)));
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
  };
  const upper = [value.anchor_close, ...value.kit.bands.q95];
  const lower = [value.anchor_close, ...value.kit.bands.q05];
  ctx.beginPath();
  upper.forEach((price, i) => i ? ctx.lineTo(x(i), y(price)) : ctx.moveTo(x(i), y(price)));
  for (let i = lower.length - 1; i >= 0; i--) ctx.lineTo(x(i), y(lower[i]));
  ctx.closePath();
  ctx.fillStyle = '#5799e933';
  ctx.fill();
  all.forEach(path => line(path, '#80bdff55', 1));
  line([value.anchor_close, ...value.kit.bands.q25], '#699ccd', 1);
  line([value.anchor_close, ...value.kit.bands.q75], '#699ccd', 1);
  line([value.anchor_close, ...value.kit.bands.q50], '#e9c37d', 2);
  if (real.length) line(real, '#35d1a0', 2);
  ctx.fillStyle = '#a8afbb';
  ctx.font = '12px sans-serif';
  ctx.fillText(format(max), 0, y(max));
  ctx.fillText(format(min), 0, y(min));
  for (const i of (value.horizon <= 5 ? Array.from({length:value.horizon+1},(_,i)=>i) : [0,5,10,15,20])) ctx.fillText(String(i), x(i), 246);
}

function renderForecast(target, value, signal) {
  const url = `/forecasts/${value.id}`;
  const quadrants = {no_news: '无有效新闻', neutral: '方向中性', market_up_news_up: '同向偏多',
    market_up_news_down: '盘面偏强、新闻偏空', market_down_news_up: '盘面偏弱、新闻偏多',
    market_down_news_down: '同向偏空'};
  const estimate = value.horizons?.['5']?.calculation || value.calculation;
  const days = value.horizons?.['5'] ? 5 : value.horizon;
  target.innerHTML = `<div class="forecast-lead"><div><span>未来 ${days} 个交易日上涨概率</span>
    <strong>${format(estimate.p*100)}%</strong></div>
    <p>仅看行情为 ${format(estimate.p0*100)}%，加入 ${value.events.length} 条消息后${estimate.news_pp>0?'上调':estimate.news_pp<0?'下调':'变化'} ${format(Math.abs(estimate.news_pp))} 个百分点。<br>pp 表示百分点。概率尚未校准，仅供参考。</p></div>
    ${value.horizons ? `<div class="research-table-wrap outlook-periods"><table><thead><tr><th>周期</th><th>仅行情</th><th>综合概率</th><th>消息影响</th></tr></thead><tbody>${Object.entries(value.horizons).map(([h,v])=>`<tr><th>T+${h}</th><td>${format(v.calculation.p0*100)}%</td><td>${format(v.calculation.p*100)}%</td><td>${signed(v.calculation.news_pp)} pp</td></tr>`).join('')}</tbody></table></div>` : ''}
    <h3>未来 ${value.horizon} 个交易日的模拟走势</h3>
    <canvas class="forecast-canvas" width="700" height="255" aria-label="模拟价格路径和中位走势"></canvas>
    <p class="research-copy">浅蓝线为可能的价格路径，金线为中位走势，蓝色区域为模拟价格的第 5 至第 95 百分位。</p>
    <div class="research-section" data-live-explanation></div>
    <details><summary>查看消息来源与多空分布（${value.horizon} 个交易日）</summary>
    <fieldset><legend>新闻影响试算</legend>${value.events.length ? value.events.map(event =>
      `<div><label><input type="checkbox" value="${escapeHTML(event.ref)}" checked> ${escapeHTML(event.quote)} · 强度 ${format(event.intensity)} · 半衰期 ${event.half_life_hours} 小时</label>
      <button type="button" class="inline-link" data-ref="${escapeHTML(event.ref)}">查阅证据</button></div>`).join('') : '<p>该时段暂无可用消息</p>'}</fieldset>
    <p class="research-copy" data-impact role="status"></p>
    <svg class="forecast-quadrant" viewBox="0 0 300 182" role="img" aria-label="横轴为新闻情绪，纵轴为盘面信号">
      <path d="M40 82H260 M150 12V152" stroke="currentColor" opacity=".45" fill="none"/>
      <text x="150" y="173" text-anchor="middle">新闻情绪 S</text><text x="155" y="21">盘面 Z</text>
      <circle data-quadrant-point cx="150" cy="82" r="0" fill="#80bdff"/>
    </svg><div data-evidence></div>
    <details><summary>事件图谱</summary><div data-forecast-graph></div></details>
    </details><button class="inline-link" type="button" data-debate>生成 AI 多空分析（需 API，可能产生费用）</button><div data-roles></div>`;
  if(value.horizons && value.events) renderResearchExplanation(target.querySelector('[data-live-explanation]'),value.events,value.horizons,5);
  forecastChart(target.querySelector('canvas'), value);
  const impact = target.querySelector('[data-impact]');
  const point = target.querySelector('[data-quadrant-point]');
  const show = (c, delta) => {
    impact.textContent = `${quadrants[c.quadrant]} · 纯盘面 ${format(c.p0 * 100)}% · 融合 ${format(c.p * 100)}% · 新闻 ${signed(c.news_pp)} 个百分点 · 较原报告 ${signed(delta)} 个百分点`;
    point.setAttribute('cx', 150 + 100 * (c.S ?? 0));
    point.setAttribute('cy', 82 - 59 * Math.tanh(c.z_in));
    point.setAttribute('r', c.S == null ? 0 : 4 + 12 * Math.sqrt(c.I));
    point.ownerSVGElement.setAttribute('aria-label', c.S == null ? '无有效新闻，四象限未定位'
      : `新闻情绪 ${format(c.S)}，盘面信号 ${format(c.z_in)}，新闻强度 ${format(c.I)}`);
  };
  show(value.calculation, 0);
  let change = 0;
  target.querySelector('fieldset').onchange = async () => {
    const current = ++change;
    const event_ids = [...target.querySelectorAll('fieldset input:checked')].map(input => input.value);
    try {
      const simulated = await forecastRequest(url + '/simulate', {event_ids}, signal);
      if (current === change) show(simulated.calculation, simulated.delta_pp);
    } catch (error) { if (current === change) impact.textContent = error.message; }
  };
  let evidenceRequest = 0;
  const graph = target.querySelector('[data-forecast-graph]');
  graph.parentElement.ontoggle = async () => {
    if (!graph.parentElement.open || graph.childNodes.length) return;
    graph.textContent = '读取图谱';
    try {
      const data = await forecastRequest(url + '/graph', undefined, signal);
      const list = document.createElement('ol');
      const market = document.createElement('li');
      market.textContent = '历史行情 → 走势模拟 → 综合预测';
      list.append(market);
      const names = new Map(data.nodes.map(node => [node.id, node.title]));
      for (const edge of data.edges.filter(item => item.relation === '加权输入')) {
        const entry = document.createElement('li');
        entry.textContent = `${names.get('source-' + edge.from)} → ${names.get(edge.from)} → 融合估计 · 有效权重 ${format(edge.weight, 4)}`;
        list.append(entry);
      }
      graph.replaceChildren(list);
    } catch (error) { graph.textContent = error.message; }
  };
  target.querySelectorAll('[data-ref]').forEach(button => {
    button.onclick = async () => {
      const number = ++evidenceRequest;
      const container = target.querySelector('[data-evidence]');
      try {
        const {version} = await forecastRequest(url + '/evidence/' + button.dataset.ref, undefined, signal);
        if (number === evidenceRequest) container.textContent = `${version.title} · ${version.source} · ${version.clean_content}`;
      } catch (error) { if (number === evidenceRequest) container.textContent = error.message; }
    };
  });
  target.querySelector('[data-debate]').onclick = async event => {
    const button = event.currentTarget;
    const roles = target.querySelector('[data-roles]');
    button.disabled = true;
    roles.textContent = '正在整理多空观点';
    try {
      const data = await forecastRequest(url + '/debate', {}, signal);
      const labels = {bull: '多头', bear: '空头', judge: '裁判'};
      roles.innerHTML = Object.entries(data.roles).map(([key, role]) =>
        `<article><h3>${labels[key]}</h3><p>${escapeHTML(role.claim)}</p><p>${escapeHTML(role.challenge)}</p>
         <p>${escapeHTML(role.falsifiable_condition)}</p><small>${escapeHTML(role.evidence_ids.join('、'))}</small>
         ${data.replies?.[key] ? `<p>交叉质疑 · ${escapeHTML(data.replies[key].challenge)}</p>
           <small>${escapeHTML(data.replies[key].evidence_ids.join('、'))}</small>` : ''}</article>`).join('');
    } catch (error) { roles.textContent = 'AI 分析暂不可用。已收录正向 ' + value.events.filter(e => e.sentiment > 0).length + ' 条；负向 ' + value.events.filter(e => e.sentiment < 0).length + ' 条；模拟中位收益 ' + format(value.kit.terminal_returns.q50 * 100) + '%。不生成 AI 裁判结论。'; }
    finally { button.disabled = false; }
  };
}

