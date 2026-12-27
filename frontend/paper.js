async function renderPaper(root){
  const {api,esc,pct,num,action,state,confirmBox}=Desk;
  const q=new URLSearchParams(location.search);
  root.innerHTML=`<div class="v5 portfolio"><div class="vline page-tools"><h1>模拟交易</h1><span class="tag">非实盘</span>
    <select id="owner" aria-label="选择模拟账户"></select><button id="refresh">刷新</button><a class="inline-link" href="/strategy">从回测创建账户 ↗</a></div>
    <div id="feedback" role="status"></div><div class="v5" id="account"></div></div>`;
  const host=root.firstChild,$=id=>host.querySelector('#'+id),box=$('account'),select=$('owner');
  let revision=0;
  let key=q.get('account'),timer,busy=false,active,group=/^[A-E]$/.test(q.get('group'))?q.get('group'):'B',run,paper,playing=false;
  const go=id=>location.assign('/paper?account='+encodeURIComponent(id));
  select.onchange=()=>go(select.value);
  $('refresh').onclick=refresh;
  const stamp=v=>v?esc(v.slice(0,19).replace('T',' ')):'未记录';
  const badge=p=>p.state==='RUNNING'&&!p.scheduler_enabled?'调度未启用':state[p.state];
  function error(e){
    $('feedback').textContent=e.message+' · 请刷新后重试。下方保留上次有效状态。';
    box.querySelectorAll('button').forEach(b=>b.disabled=true);
  }
  async function refresh(){
    const request=++revision;
    clearTimeout(timer);playing=false;
    $('refresh').disabled=true;
    $('feedback').textContent='正在同步账户…';
    try{
      const [fixed,plans,history]=await Promise.all(['/paper/forward','/paper/plans','/paper/accounts'].map(path=>api(path)));
      if(!host.isConnected||request!==revision)return;
      active=fixed.active_id;
      const options=[...(fixed.id?fixed.plans.map(id=>[id,id===active?'多策略计划 · 当前':'历史计划 · '+id.slice(0,8)]):[['fixed','多策略计划 · 未登记']]),
        ...plans.map(p=>[p.id,'每日 · '+p.config.code+' · '+p.name+' · '+p.id.slice(0,6)]),
        ...history.map(a=>[a.id,'历史回放 · '+a.id.slice(0,8)])];
      key=key||active||options[0][0];
      select.innerHTML=options.map(([k,label])=>`<option value="${esc(k)}">${esc(label)}</option>`).join('');
      select.value=key;
      if(!select.value)throw Error('账户不存在');
      if(history.some(x=>x.id===key)){
        paper=await api('/paper/accounts/'+key);
        run=await api('/strategy/runs/'+paper.run_id);
        replay();
      }else if(plans.some(p=>p.id===key))personal(await api('/paper/plans/'+key));
      else {
        const p=active===key||!active?fixed:await api('/paper/forward?key='+key);
        const date=q.get('date');
        if(date&&p.id&&p.state!=='LOCKED'){
          p.selected=await api('/paper/forward/'+p.id+'/days/'+encodeURIComponent(date)).catch(()=>null);
        }
        verification(p);
      }
      $('feedback').innerHTML=`<a class="inline-link" href="/risks?account=${key}">查看本账户风险 →</a>`;
    }catch(e){error(e);}
    finally{if(request===revision)$('refresh').disabled=false;}
  }
  function toolbar(p){
    const path=p.personal?'/paper/plans/':'/paper/forward/';
    return `<div class="vline plan-actions">${p.state==='ARCHIVED'?'':`${['LOCKED','REVIEW'].includes(p.state)?'':p.paused||p.state==='PAUSED'?'<button data-op="resume">恢复</button>':'<button data-op="pause">暂停</button>'}<button data-op="archive">封存</button>`}
      <a class="inline-link" href="${API+path+p.id}/export">导出账本</a></div>`;
  }
  function controls(p){
    box.querySelectorAll('[data-op]').forEach(b=>b.onclick=async()=>{
      const op=b.dataset.op;
      if(!await confirmBox(b.textContent+'计划',op==='archive'?'封存后只能查看与导出。':op==='pause'?'暂停后在途委托和持仓不再自动处理，错过阶段不能补单。':'恢复前核对缺口，错过的开盘不补成交。','确认'+b.textContent))return;
      try{
        await api(p.personal?'/paper/plans/'+p.id+'/actions':'/paper/forward/'+p.id+'/'+op,
          {expected_revision:p.revision,...p.personal&&{action:op}});
        await refresh();
      }catch(e){error(e);}
    });
  }
  const securities={'000001':'平安银行','300750':'宁德时代','600036':'招商银行','600519':'贵州茅台','601318':'中国平安'};
  const arms={A:'纯盘面',B:'融合策略',C:'群体决策',D:'证据复核',E:'动态反馈'};
  const phases=[['open','开盘执行','09:31'],['observe','资讯观察','14:35'],['archive','行情归档','15:01'],['close','收盘结算','15:30']];
  const phaseNames=Object.fromEntries(phases.map(([k,v])=>[k,v]));
  function schedule(p,accounts){
    const list=Object.values(accounts);
    const calendars=[...new Set(list.map(a=>a.calendar_state).filter(Boolean))];
    const offline=p.scheduler_enabled&&(!p.heartbeat_at||p.heartbeat_age_s>240);
    const ready=p.state==='RUNNING'&&p.scheduler_enabled&&!offline;
    const status=offline&&p.state==='RUNNING'?'心跳异常':badge(p);
    const market=calendars.join(' / ')||'日历待核实';
    const clock=stamp(p.heartbeat_at);
    const nextDue=p.next_due==='登记后首个确认交易日生效'?'下个交易日生效':p.next_due;
    return `<section class="panel schedule">
      <div class="vline plan-title"><h2>${p.personal?esc(p.name):'多策略计划'}</h2><span class="health ${ready?'live':''}">${esc(status)}</span>
        <span class="pulse" title="最后一次后台心跳"><svg aria-hidden="true" viewBox="0 0 20 16"><path d="M0 8h5l3-6 4 12 3-6h5"/></svg>后台心跳　${clock}</span>
      </div>
      <div class="monitor-grid">
        <div><span>市场状态</span><strong>${esc(market)}</strong></div>
        <div><span>自动调度</span><strong>${p.scheduler_enabled?'已开启':'未开启'}</strong></div>
        <div><span>最近结算</span><strong>${p.last_success?stamp(p.last_success):'暂无记录'}</strong></div>
        <div><span>下一步</span><strong>${esc(nextDue||'暂无安排')}</strong></div>
      </div>
      <div class="phase-strip" aria-label="交易日时间表，均为北京时间">
        ${phases.filter(([k])=>k!=='observe'||p.config?.strategy!=='A').map(([k,title,time])=>{
          const done=list.filter(a=>a.stages?.[k]==='DONE').length;
          const next=list.some(a=>a.next_phase===k);
          return `<div class="phase ${done===list.length&&done?'complete':next?'upcoming':''}"><i></i><time>${time}</time>${title}
            ${done?`<small>${done}/${list.length} 完成</small>`:next?'<small>下一阶段</small>':''}</div>`;
        }).join('')}
      </div>
      <details class="plan-details"><summary>计划详情与版本</summary>
        <p>登记时间 ${stamp(p.registered)} · 生效 ${esc(p.effective_day||'下一个确认交易日')} · 时间均为北京时间</p>
        <p>账户 ${esc(p.id)} · 引擎 ${esc(p.settings?.code_hash?.slice(0,12))}</p>
        ${p.personal?'':`<p>各标的独立记账。每组需连续 ${p.settings.sessions} 个合格交易日且至少平仓 ${p.settings.min_closed} 笔。达到样本量不代表持续盈利。</p>`}
      </details>
    </section>`;
  }
  function verification(p){

    const delta=p.diff?.map(d=>esc(d.label)).join('、');
    box.innerHTML=`${p.id?schedule(p,p.accounts):''}
      <section class="panel holdings">
        <div class="vline holding-head"><h2>标的表现</h2>
        ${p.id?`<span>${Object.keys(p.accounts).length} 只股票 · 独立核算</span>
        <select id="group" aria-label="切换策略">${Object.entries(arms).map(([k,v])=>`<option value="${k}">${k} · ${v}</option>`).join('')}</select>`:''}
        ${key===active||!active?'<button id="review">检查版本</button>':''}</div>
        ${delta?`<p class="warn">计划已锁定，请检查版本差异。${esc(delta)}</p>`:''}
        ${p.id?`<div class="table-scroll"><table class="quote-table holdings-table"><thead><tr>
          ${['股票','净收益','持仓 / 股','平仓 / 笔','收盘信号','在途委托','结算进度','当前阶段'].map(k=>`<th>${k}</th>`).join('')}</tr></thead><tbody>
          ${Object.entries(p.accounts).map(([code,a])=>{
            const book=a.books[group]?.book,m=a.metrics[group],name=securities[code]||code;
            const days=p.settings.sessions, closed=p.settings.min_closed;
            const gap=a.gaps.length||a.excluded?.[group]?.length||a.books[group]?.eligible===false;
            const phase=a.next_phase?phaseNames[a.next_phase]:a.calendar_state==='休市'&&p.state==='RUNNING'&&p.scheduler_enabled&&!gap?'休市':a.next_due;
            const signal=a.signals[group];
            return `<tr>
              <td><a class="holding-symbol" href="/stock/${code}">${stockLogo({name,code})}<b>${esc(name)}<small>${code}</small></b></a></td>
              <td data-label="净收益" class="${m?.net>0?'up':m?.net<0?'down':''}">${pct(m?.net)}</td>
              <td data-label="持仓 / 股">${book?.shares??'—'}</td><td data-label="平仓 / 笔">${m?.closed??'—'}</td>
              <td data-label="收盘信号">${action[signal]||'—'}</td><td data-label="在途委托">${action[book?.pending?.side]||'—'}</td>
              <td data-label="结算进度"><div class="progress-line"><progress max="${days}" value="${a.days}"></progress>${a.days} / ${days} 日</div>
              ${gap?'<small class="warn">存在缺口</small>':a.sufficient[group]?'<small>样本达标</small>':''}</td>
              <td data-label="当前阶段"><details><summary>${esc(phase||'等待更新')}</summary>
                <small>最近估值 ${esc(a.last||'暂无')} · 还差 ${Math.max(0,closed-(m?.closed||0))} 笔平仓</small>
                <small>${esc(a.health?.message||a.calendar_state)} · ${esc(a.next_due)}</small>
                ${a.phases.map(x=>`<small>${x.day} ${esc(phaseNames[x.phase]||x.phase)} ${esc(x.status==='DONE'?'已完成':x.status)}</small>`).join('')}
              </details></td>
            </tr>`;
          }).join('')}</tbody></table></div>${toolbar(p)}`:'<p>检查版本后可创建独立的模拟交易计划。</p>'}</section>`;
    if(p.selected){
      for(const [code,records] of Object.entries(p.selected)){
        const d=records.close?.results[group],row=records.close?.row;
        box.insertAdjacentHTML('beforeend',`<section class="panel"><h2>${esc(code)} · ${esc(q.get('date'))}</h2>
          <p>开盘 ${fill(records.open?.results[group]?.execution)} · 收盘 ${esc(d?.signal?.reason)} · 待单 ${pending(d?.book?.pending)}</p>
          ${row?.events.map(e=>`<p>${esc(e.title)} · ${esc(e.published_at)}</p>`).join('')||'无入模事件'}</section>`);
      }
      box.querySelectorAll('[data-day]').forEach(b=>b.onclick=()=>location.assign('/paper?account='+key+'&date='+b.dataset.day+'&group='+group));
    }
    if(p.id){
      $('group').value=group;$('group').onchange=e=>{group=e.target.value;verification(p);$('group').focus({preventScroll:true});};controls(p);
    }
    if($('review'))$('review').onclick=async e=>{
      const button=e.currentTarget;button.disabled=true;
      try{
        const r=await api('/paper/forward/preflight',{});
        if(r.compatibility==='unknown')throw Error('推理环境无法核验');
        const text=r.diff.map(d=>`<p>${esc(d.label)} · ${esc(JSON.stringify(d.before)?.slice(0,120))} → ${esc(JSON.stringify(d.after)?.slice(0,120))}</p>`).join('');
        if(!await confirmBox('确认登记版本',`${text||'<p>当前协议可用</p>'}<p>新计划从下一交易日空仓开始，旧计划的持仓、委托和验证进度不会转入。原账本可继续查看。</p>
        ${r.positions.map(x=>`<p>${x.day} · ${x.code} ${x.group} · ${x.shares} 股 · ${action[x.pending?.side]||'无待单'}</p>`).join('')}`,p.id?'保留旧账并新建':'登记验证计划'))return;
        const result=await Desk.register('/paper/forward',{expected_active_id:r.expected_active_id,preview_hash:r.preview_hash});
        go(result.id);
      }catch(e){error(e);}finally{button.disabled=false;}
    };
  }
  function balance(d,days,at){
    const nav=days.map(x=>x.nav),lo=Math.min(...nav,1),hi=Math.max(...nav,1);
    const x=i=>10+680*i/Math.max(1,nav.length-1);
    return `<div class="vcards">${[['总资产 ¥',num(d.assets)],['现金 ¥',num(d.cash)],['持仓市值 ¥',num(d.market_value)],['回撤',pct(d.dd)]].map(([k,v])=>`<div>${k}<strong>${v}</strong></div>`).join('')}</div>
      <section class="panel"><div class="vline"><h2>账户净值 · ${d.nav.toFixed(4)}</h2><span>${days[0].date} — ${days.at(-1).date}</span></div>
      <svg class="navchart" viewBox="0 0 700 155" aria-label="历史账户净值曲线"><polyline fill="none" stroke="#58dfca" stroke-width="2" points="${nav.map((v,i)=>x(i)+','+(135-115*(v-lo)/(hi-lo||1))).join(' ')}"/><path d="M${x(at)} 8v135" stroke="#85b8ff" stroke-dasharray="4 4"/></svg>
      <p>${d.date} · 持有 ${d.shares} 股 · 应收 ¥${num(d.equity?.due)}</p>
      <p>开盘执行　${fill(d.execution)}</p><p>收盘决定　${action[d.signal.signal]} · ${esc(d.signal.reason)}</p>
      <p>在途委托　${pending(d.pending)}</p>
      ${d.risk_events?d.risk_events.map(r=>`<p>${Desk.riskText(r)} · ${esc(r.resolution)}</p>`).join(''):esc(d.alerts.join(' · '))+' · 历史记录缺少结构化数值'}</section>`;
  }
  function fill(t){return t?`${action[t.side]} · ${esc(t.error||t.quantity+' 股')} · ${t.status} · <button data-day="${t.signal_date}">原信号 ${t.signal_date}</button>`:'无成交';}
  function pending(t){return t?action[t.side]+' · '+esc(t.order_id||t.signal_date):'无';}
  function personal(p){
    const d=p.valuation,days=p.history.map(x=>x.results[p.config.strategy]);
    const pos=days.findIndex(v=>v.date===q.get('date'));
    const at=pos<0?days.length-1:pos;
    box.innerHTML=`${schedule(p,{[p.config.code]:p})}<section class="panel"><div class="vline"><h2>${esc(securities[p.config.code]||p.config.code)} · ${esc(arms[p.config.strategy])}</h2></div>
      <p>仓位上限 ${pct(p.config.cap)} · 仅使用原始限价</p>
      <p>${p.scheduler_enabled?'':'请在后端开启个人调度 · '}${esc(p.health?.message||p.start_rule)} · 最后估值 ${p.last||'未结算'} · ${esc(p.diff.map(x=>x.label).join('、'))}</p>
      ${toolbar(p)}<p><a class="inline-link" href="/strategy?run=${p.source_run_id}">复制来源方案并调整参数 →</a></p>
      ${p.current&&!p.current.signal?`<p>最新开盘　${fill(p.current.execution)} · ${p.current.book.shares} 股 · 现金 ¥${num(p.current.book.cash)} · 待单 ${pending(p.current.book.pending)}</p>`:''}</section>
      ${d?balance(days[at],days,at):`<p>初始现金 ¥${num(p.initial_cash)} · 等待首次收盘估值</p>`}
      <section class="panel"><h2>阶段凭据与待单核对</h2>
      ${(p.receipts||[]).slice().reverse().map(r=>{
        const match=r.reconciliation?.[p.config.strategy];
        return `<details><summary>${r.day} · 心跳 ${r.heartbeat?.ticks||0} 次 · ${r.missing.length?'缺少 '+esc(r.missing.join('、')):'阶段已记录'} · ${({matched:'委托号一致',no_order:'无待单',missing:'缺开盘',mismatch:'委托号不符'})[match?.status]||'无前日账本'}</summary>
        <p>前日待单 ${esc(match?.expected)} · 开盘执行 ${esc(match?.actual)}</p>
        <p>${Object.entries(r.sources||{}).map(([name,src])=>esc(name)+' · '+esc(({OK:'已获取',EMPTY:'无新增',FAILED:'获取失败'})[src.state]||src.state)).join('　')||'暂无分源记录'}</p><p>不合格原因 ${esc(r.excluded[p.config.strategy]?.join('、')||'—')}</p></details>`;
      }).join('')||'暂无交易日凭据'}</section>
      <section class="panel"><h2>调度记录</h2>${p.attempts.slice().reverse().map(x=>`<details><summary>${x.day} · ${esc(phaseNames[x.phase]||x.phase)} · ${esc(({DONE:'已完成',FAILED:'失败',RUNNING:'运行中'})[x.status]||x.status)} · 第 ${x.lease} 次</summary>${esc(JSON.stringify(x.detail))}</details>`).join('')||'暂无阶段记录'}</section>`;
    if(at>=0){
      const snap=p.history[at].row;
      box.insertAdjacentHTML('beforeend',`<section class="panel"><h2>冻结证据 · ${snap.date}</h2>
        <p>方向 ${pct(days[at].signal.p)} · 情感 ${num(days[at].signal.S)} · 样本 ${esc(snap.sample_id)}</p>
        ${snap.events.map(e=>`<p>${esc(e.title)} · ${esc(e.published_at)} · ${esc(e.id)}</p>`).join('')||'无入模事件'}</section>`);
    }
    controls(p);
    box.querySelectorAll('[data-day]').forEach(b=>b.onclick=()=>{q.set('date',b.dataset.day);personal(p);});
  }
  async function step(op,target){
    if(busy||!host.isConnected)return;
    busy=true;clearTimeout(timer);
    try{
      paper=await api('/paper/accounts/'+key+'/step',{cursor:paper.cursor,action:op,target});
      replay();
      if(playing&&!paper.finished&&!paper.paused)timer=setTimeout(()=>step('step'),1000);
    }catch(e){error(e);}
    finally{busy=false;}
  }
  function replay(){
    const d=paper.day,c=paper.config;
    box.innerHTML=`<div class="vline"><h2>历史回放 · ${c.code} / ${c.strategy}</h2><span>${esc(paper.version)} · ${d.date} · ${paper.cursor+1}/${paper.total} 日</span>
      <a class="inline-link" href="/strategy?run=${paper.run_id}&date=${d.date}">同版回测 →</a>
      <a class="inline-link" href="${API}/strategy/runs/${paper.run_id}/export">原账导出</a></div>
      <div class="vline">${paper.paused?'<button data-step="resume">恢复</button>':`<button data-step="previous" ${paper.cursor?'':'disabled'}>上日</button>
      <button data-step="step" ${paper.finished?'disabled':''}>下日</button><button data-step="auto" ${paper.finished?'disabled':''}>自动回放</button><button data-step="pause">暂停</button>`}
      <span>后续日期仅供复盘，关页停止播放</span></div>
      ${balance(d,run.days,paper.cursor)}
      <div class="vline">定位执行日 ${run.days.filter(d=>d.execution).map(d=>`<button data-day="${d.date}">${d.date} · ${d.execution.status}</button>`).join('')||'无'}</div>`;
    box.querySelectorAll('[data-step]').forEach(b=>b.onclick=()=>{playing=b.dataset.step==='auto';step(playing?'step':b.dataset.step);});
    box.querySelectorAll('[data-day]').forEach(b=>{b.disabled=paper.paused;b.onclick=()=>{playing=false;step('seek',run.days.findIndex(d=>d.date===b.dataset.day));};});
  }
  Desk.signal.addEventListener('abort',()=>clearTimeout(timer),{once:true});
  await refresh();
}
