async function renderRisks(root){
  const {esc,api,riskText}=Desk;
  const q=new URLSearchParams(location.search);
  const states={OPEN:'触发',ONGOING:'持续',RESOLVED:'已解除',ARCHIVED:'已封存'};
  const scopes={history:'历史回放',fixed:'多策略计划',personal:'个人模拟'};
  function pick(name,title,opts){
    return `<label>${title}<select name="${name}"><option value="">全部</option>${Object.entries(opts).map(([k,v])=>`<option value="${k}">${v}</option>`).join('')}</select></label>`;
  }
  root.innerHTML=`<div class="v5 risk-page"><div class="vline page-tools"><h1>风险中心</h1><span class="tag">模拟环境</span>
    <span>标记已读后，交易限制仍按原规则执行。</span></div>
    <form class="panel vline risk-filter">${pick('scope','账户类型',scopes)}${pick('level','等级',{block:'阻断',warning:'警告'})}${pick('status','处理状态',{ACTIVE:'未解除',...states})}
      <label>股票<input name="symbol" placeholder="六位代码" size="8"></label>
      <label>账户<input name="account" placeholder="账户 ID" size="12"></label>
      <label>起始日<input name="start" type="date"></label><label>结束日<input name="end" type="date"></label>
      <label><input name="unread" type="checkbox" value="true"> 只看未读</label>
      <button class="primary-button">筛选</button><a class="inline-link" href="/risks">重置</a></form>
      <div class="vline risk-pages"><b id="count"></b><button id="all">本页全部标为已读</button><button id="back">上一页</button><button id="more">下一页</button></div>
      <div role="status" class="warn" id="error"></div>
      <div class="events"><div id="items"></div><section class="panel" id="info"></section></div></div>`;
  const host=root.firstChild,$=id=>host.querySelector('#'+id),form=host.querySelector('form');
  for(const k of ['scope','level','status','symbol','account','start','end'])form.elements[k].value=q.get(k)||'';
  if(!q.has('status'))form.elements.status.value='ACTIVE';
  form.elements.unread.checked=q.get('unread')==='true';
  let seq=0,offset=Math.max(0,Number.parseInt(q.get('cursor'),10)||0);
  function inspect(r){
    host.querySelectorAll('[data-event]').forEach(b=>b.classList.toggle('selected',b.dataset.event===r.id));
    const link=new URL(location.href);
    link.searchParams.set('event',r.id);
    link.searchParams.set('cursor',offset);
    history.replaceState({},'',link);
    const dest='/paper?account='+r.account+'&group='+r.segment[0];
    const effects={BLOCK_ENTRY:'限制开仓',BLOCK_PLAN:'计划锁定',HALVE_BUDGET:'预算减半',REJECT_BUY:'拒买',WAIT_SELL:'卖单顺延',BLOCK_SETTLEMENT:'等待结算',BLOCK_OPEN:'等待核对开盘',BLOCK_CLOSE:'等待结算',BLOCK_ARCHIVE:'等待归档'};
    $('info').innerHTML=`<div class="vline"><b>${scopes[r.scope]} · ${esc(r.symbol)} · ${r.scope==='history'?r.account.slice(0,8):esc(r.segment)}</b><span>${states[r.state]}</span></div>
      <h2>${riskText(r)}</h2>
      ${r.order_id?`<p>委托 ${esc(r.order_id)} · ${esc(r.details.signal_date)} → ${esc(r.day)}</p>`:''}
      <p>影响　${r.effects.map(x=>effects[x]||esc(x)).join(' · ')}</p>
      <p>解除条件　${esc(r.resolution)}</p>
      <p>首次 ${r.first_day}　最近 ${r.last_day}　共 ${r.count} 次</p>
      ${r.details.order_id?`<p>委托 ${esc(r.details.order_id)} · ${esc(r.details.status)}</p>`:''}
      ${r.code==='LOT_SHORT'?`<p>${r.details.lot} 股含费 ¥${Desk.num(r.threshold)} · 缺口 ¥${Desk.num(r.details.shortfall)}</p>`:''}
      ${r.code==='DD_HALF'?`<p>仓位上限 ${Desk.pct(r.details.cap)} → ${Desk.pct(r.details.reduced)} · 峰值 ¥${Desk.num(r.details.peak_cents/100)}</p>`:''}
      ${r.code==='DD_LOCK'&&r.details?.trigger?`<p>触发日 ${r.details.trigger.date} · 峰值 ¥${Desk.num(r.details.trigger.peak_cents/100)}</p>`:''}
      <div class="vline">${r.ack_at?'已读 · '+esc(r.actor)+' · '+esc(r.ack_at.slice(0,16)):'<button id="ack">标记已读</button>'}
      <a class="inline-link" href="${dest}&date=${r.date}">账户与委托 →</a></div>
      <details><summary>逐日记录与证据</summary>${r.occurrences.map(o=>`<p>${o.date} · ${riskText(o)} <button data-date="${o.date}">查看当日证据</button></p>`).join('')}</details>`;
    if($('ack'))$('ack').onclick=()=>ack([r]);
    $('info').querySelectorAll('[data-date]').forEach(b=>b.onclick=async()=>{
      try{
        const day=b.dataset.date;
        if(r.scope==='history'){
          const a=await api('/paper/accounts/'+r.account);
          location.assign('/strategy?run='+a.run_id+'&date='+day);
        }else location.assign(dest+'&date='+day);
      }catch(e){$('error').textContent=e.message;}
    });
  }
  async function ack(items){
    try{
      for(const r of items.filter(x=>!x.ack_at))await api('/risks/'+r.id+'/ack',{});
      await load(items[0]?.id);
    }catch(e){$('error').textContent=e.message;}
  }
  async function load(id){
    const params=new URLSearchParams(new FormData(form)),n=++seq;
    for(const [k,v] of [...params])if(!v&&k!=='status')params.delete(k);
    history.replaceState({},'',location.pathname+'?'+params);
    $('error').textContent='';
    try{
      const r=await api('/risks?'+params+'&cursor='+offset+'&limit=30');
      if(n!==seq||!host.isConnected)return;
      $('all').parentElement.hidden=!r.total;
      $('items').parentElement.classList.toggle('no-results',!r.items.length);
      $('count').textContent=`共 ${r.total} 条 · 本页未读阻断 ${r.items.filter(x=>x.level==='block'&&!x.ack_at).length} 条`;
      $('all').disabled=!r.items.some(x=>!x.ack_at);$('all').onclick=()=>ack(r.items);
      $('back').disabled=!offset;$('more').disabled=r.next_cursor==null;
      $('items').innerHTML=r.items.map(x=>`<button data-event="${x.id}"><span>${x.ack_at?'已读':'● 未读'} · ${x.last_day} · ${esc(x.symbol)} · ${states[x.state]}</span>${riskText(x)}</button>`).join('');
      $('items').querySelectorAll('button').forEach((b,i)=>b.onclick=()=>inspect(r.items[i]));
      if(r.items.length)inspect(r.items.find(x=>x.id===id)||r.items[0]);
      else {
        $('info').innerHTML=`<svg viewBox="0 0 48 48" aria-hidden="true"><path d="M24 4 40 10v12q0 14-16 22Q8 36 8 22V10Z"/><path d="m16 23 6 6 11-12"/></svg>
          <h2>当前条件下没有风险记录</h2>
          <p>可切换处理状态，查看已解除和已封存的记录。</p><button id="clearRisks">查看全部记录</button>`;
        $('clearRisks').onclick=()=>{form.reset();offset=0;load();};
      }
    }catch(e){$('error').textContent=e.message+' · 请重新筛选';}
  }
  form.onsubmit=e=>{e.preventDefault();offset=0;load();};
  $('back').onclick=()=>{offset-=30;load();};$('more').onclick=()=>{offset+=30;load();};
  await load(q.get('event'));
  if(q.has('event'))$('items').querySelector('.selected')?.focus();
}
