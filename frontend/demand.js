// Separate near-real-time analysis from the immutable close-time forecast.
async function demandJob(payload, host, update) {
  async function request(path, body) {
    const res=await fetch(API+'/demand/jobs'+path,body?{
      signal:Desk.signal,
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
    }:{cache:'no-store',signal:Desk.signal});
    const value=await res.json();
    if(!res.ok) throw Error(value.error?.message||'请核对股票代码和日期范围');
    return value;
  }
  const task=await request('',payload);
  while(host.isConnected){
    const j=await request('/'+task.id);
    update(j);
    if(j.status==='done') return {...j.result,job_id:j.id};
    if(j.status==='failed') throw Error(j.message);
    await new Promise(resolve=>setTimeout(resolve,1500));
  }
  throw Error('页面已关闭');
}

function demandPanel(container) {
  const node=document.createElement('section');
  node.className='panel v5 demand';
  container.prepend(node);
  return node;
}

async function mountDemandStock(container,code) {
  const node=demandPanel(container);
  const esc=escapeHTML, pct=n=>n==null?'—':(100*n).toFixed(2)+'%';
  node.innerHTML=`<div class="vline"><h2>五日综合研判</h2><span>收盘行情 × 14 天事件 · 公告回看 30 天</span>
    <a class="inline-link" href="/strategy?code=${code}&custom=1">自定义回测 →</a></div>
    <progress max="100" value="0"></progress><span role="status">正在提交分析…</span>
    <div data-live></div><div class="vline"><button type="button" data-enhance>AI 补充识别</button><span>发送未匹配的公开文本至已配置模型，每次最多 3 条，可能产生 API 费用。</span></div>`;
  const progress=node.querySelector('progress'), status=node.querySelector('[role=status]');
  const out=node.querySelector('[data-live]');
  const enhance=node.querySelector('[data-enhance]');
  let pending;
  enhance.onclick=()=>refresh(true);
  async function refresh(llm=false){
    clearTimeout(pending);
    enhance.disabled=true;
    progress.hidden=false;
    try{
      const r=await demandJob({code,llm},node,j=>{
        progress.value=j.progress;
        status.textContent=j.message+' · '+j.progress+'%';
      });
      if(!node.isConnected)return;
      node.querySelector('a').href='/strategy?'+new URLSearchParams({code,date:r.end,job_id:r.job_id});
      const docs=r.articles;
      const links=notice=>docs.filter(d=>d.source.endsWith('announcement')===notice)
        .slice(0,10).map(d=>`<p>${esc(d.published_at.slice(0,10))} · <a class="inline-link" target="_blank" rel="noopener noreferrer" href="${esc(d.url)}">${esc(d.title)}</a></p>`).join('')||'暂无可用记录';
      status.textContent=`${r.model} · ${r.source} · ${r.end} 收盘 ¥${r.close.toFixed(2)} · 资讯核对至 ${r.as_of.slice(0,16).replace('T',' ')}`;
      out.innerHTML=`<div class="vcards"><div>融合方向分数<strong>${pct(r.p)}</strong></div>
        <div>纯盘面分数<strong>${pct(r.p0)}</strong></div>
        <div>情绪 · ${r.events} 个事件<strong>${r.sentiment==null?'缺失':r.sentiment.toFixed(2)}</strong></div>
        <div>空仓模拟<strong>${{BUY:'买入',SELL:'卖出',HOLD:'观望',NONE:'暂无信号'}[r.signal]}</strong></div></div>
        <p>${esc(r.reason)} · ${r.p==null?'':r.sentiment==null?'未获取到有效情绪，仅展示行情分数。':'分数未经概率校准。'}${esc(r.notes.join(' · '))}</p>
        <p>${r.p==null?'':`文本对分数的影响 ${((r.p-r.p0)*100).toFixed(3)} 个百分点`}${llm||r.llm?.accepted?` · LLM 请求 ${r.llm?.requests||0} 次，采纳 ${r.llm?.accepted||0} 条`:''}</p>
        ${r.evidence?.length?`<details><summary>查看事件依据与来源</summary>${r.evidence.map(e=>`<p>${esc(e.published_at.slice(0,10))} · ${esc(e.label)} · ${esc(e.extractor||'规则')} · 情绪 ${e.sentiment??'未知'}<br><a class="inline-link" href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">${esc(e.quote.slice(0,180))}</a></p>`).join('')}</details>`:''}
        <details><summary>新闻和公告 · ${docs.length} 条</summary><h3>新闻</h3>${links(false)}<h3>公告</h3>${links(true)}</details>`;
    }catch(e){status.textContent=e.message+(out.childElementCount?' · 下方保留上次结果':'');}
    finally{
      progress.hidden=true;
      enhance.disabled=false;
      if(node.isConnected)pending=setTimeout(()=>{if(node.isConnected)refresh();},190000);
    }
  }
  await refresh();
}

function mountDemandForm(root,q){
  const node=demandPanel(root), esc=escapeHTML;
  const today=new Date(Date.now()+8*3600000).toISOString().slice(0,10);
  const start=new Date(Date.now()-180*86400000+8*3600000).toISOString().slice(0,10);
  const code=/^[0-9]{6}$/.test(q.get('code'))?q.get('code'):'';
  node.innerHTML=`<div class="vline"><h2>自定义回测</h2><span>沪深北 A 股 · 按需补齐历史行情</span></div>
    <form><div class="vline">
    <label>证券代码<input name="symbol" required pattern="[0-9]{6}" inputmode="numeric" maxlength="6" value="${code}"></label>
    <label>开始日期<input name="from" type="date" required max="${today}" value="${start}"></label>
    <label>结束日期<input name="to" type="date" required max="${today}" value="${today}"></label>
    <label>预测方法<select name="model"><option value="auto">优先完整 KiT 缓存</option><option value="analog">相似行情</option><option value="kit">KiT 逐日补算（耗时较长）</option></select></label>
    <button class="primary-button">准备历史数据</button></div>
    <div class="vline"><label><input type="checkbox" name="offline"> 仅用本地归档</label>
    <label><input type="checkbox" name="pool"> 固定六股对照</label>
    <label><input type="checkbox" name="llm"> AI 补充识别（最多 6 次公开文本 API 请求，可能计费）</label>
    <span>自动模式缺少完整 KiT 时，全区间使用相似行情。历史资讯可能不完整。</span></div></form>
    <progress hidden max="100"></progress><span role="status"></span><div data-pool></div>`;
  const form=node.querySelector('form'), f=form.elements, btn=form.querySelector('button');
  const bar=node.querySelector('progress'), status=node.querySelector('[role=status]'), out=node.querySelector('[data-pool]');
  const checkLLM=()=>{
    f.llm.disabled=f.pool.checked||f.offline.checked;
    if(f.llm.disabled) f.llm.checked=false;
  };
  f.offline.onchange=checkLLM;
  f.pool.onchange=()=>{
    checkLLM();
    f.symbol.disabled=f.pool.checked;
    btn.textContent=f.pool.checked?'比较六股':'准备历史数据';
    if(f.pool.checked) f.model.value='analog';
    f.model.disabled=f.pool.checked;
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if(f.from.value>=f.to.value){status.textContent='请选择早于结束日期的开始日期';return;}
    const codes=f.pool.checked?['000001','300308','300750','600036','600519','601318']:[f.symbol.value];
    const params={start:f.from.value,end:f.to.value,mode:f.model.value,llm:f.llm.checked,offline:f.offline.checked};
    const pct=n=>(n*100).toFixed(2)+'%';
    const results=[];
    out.replaceChildren();
    bar.hidden=false;bar.value=0;btn.disabled=true;
    status.textContent='正在提交任务…';
    if(codes.length>1)out.innerHTML=`<div class="table-scroll"><table class="quote-table"><thead><tr><th>股票</th><th>情绪覆盖</th><th>盘面收益</th><th>融合收益</th><th>融合回撤</th><th>闭合交易</th><th>核验</th></tr></thead><tbody></tbody></table></div>`;
    try{
      for(const [i,symbol] of codes.entries()){
        if(!node.isConnected)return;
        try{
          const r=await demandJob({...params,code:symbol},node,j=>{
            bar.value=(100*i+j.progress)/codes.length;
            status.textContent=`${symbol} · ${j.message} · ${Math.floor(bar.value)}%`;
          });
          const href='/strategy?'+new URLSearchParams({batch:r.batch,code:symbol,date:r.end,job_id:r.job_id});
          if(codes.length===1){ location.assign(href);return; }
          results.push(r);
          out.querySelector('tbody').insertAdjacentHTML('beforeend',`<tr><td><a class="inline-link" href="${href}">${esc(r.name)} ↗</a></td><td>${r.text_days}/${r.days}</td><td>${pct(r.groups.A.net)}</td><td>${pct(r.groups.B.net)}</td><td>${pct(r.groups.B.drawdown)}</td><td>${r.groups.B.closed}</td><td>${r.groups.B.closed>=30?'数量达标':'不足 30 笔'}</td></tr>`);
        }catch(error){
          if(codes.length===1){status.textContent=error.message;return;}
          out.querySelector('tbody').insertAdjacentHTML('beforeend',`<tr><td>${symbol}</td><td colspan="6">${esc(error.message)}</td></tr>`);
        }
      }
      const aligned=new Set(results.map(r=>r.start+r.end+r.days)).size===1;
      status.textContent=`完成 ${results.length}/6 · ${aligned&&results.length===6?'共同区间 '+results[0].start+' 至 '+results[0].end:'覆盖不一致，不能合并比较'} · 独立资金回放，不计入前瞻验证。`;
    }finally{bar.hidden=true;btn.disabled=false;}
  };
}
