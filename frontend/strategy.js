async function renderStrategy(root){
  const {esc,api}=Desk, q=new URLSearchParams(location.search);
  const original='1bd7e4cfdb2986b04f53d819ff0cd184';
  root.innerHTML='<div class="v5"><div class="loading-shell">正在加载回测数据…</div></div>';
  const host=root.firstChild, $=id=>host.querySelector('#'+id);
  let data,locked,sequence=0,running=false,disconnect,sourceResult;
  const fields=[['entry','入场 %',55,100],['exit','退出 %',45,100],['sentiment','情感下限',.2,1],
    ['cap','仓位上限 %',60,100],['stop','止损跌幅 %',4,-100],['take','止盈 %',8,100],['capital','初始资金 ¥',100000,1],
    ['slip','滑点 bp',10,10000],['commission','佣金 %',.025,100],['minimum','最低佣金 ¥',0,1],
    ['transfer','过户 %',.001,100],['tax','卖出税 %',.05,100]];
  let batch=q.get('batch')||original,pool={},directory,versions=[],problem='';
  try{
    if(q.get('run')){
      data=await api('/strategy/runs/'+encodeURIComponent(q.get('run')));
      if(q.has('code')&&q.get('code')!==data.config.code){data=null;throw Error('指定运行与股票不一致，请重新选择');}
      batch=data.config.batch;
    }
    directory=await api('/strategy/batches?batch='+encodeURIComponent(batch));
    versions=await api('/strategy/runs');
    if(q.get('code')&&q.get('date')&&!data){
      sourceResult=await api('/strategy/resolve',{code:q.get('code'),date:q.get('date'),batch,
        forecast_id:q.get('forecast_id'),job_id:q.get('job_id')});
      if(sourceResult.match)batch=sourceResult.match.batch;
    }
    pool=await api('/strategy/catalog?batch='+encodeURIComponent(batch));
  }catch(e){problem=e.message;}
  if(!host.isConnected)return;
  const list=directory?.batches||[], mode=list.find(x=>x.id===batch)?.mode;
  const code=data?.config.code??q.get('code')??(pool['600036']?'600036':Object.keys(pool)[0]||'');
  const requestedDay=q.get('date'), stock=pool[code];
  const missing=!stock||requestedDay&&!stock.dates.includes(requestedDay);
  const candidates=sourceResult?.candidates||[];
  const sourceLink=c=>'/strategy?'+new URLSearchParams({code,date:requestedDay,batch:c.batch,research:1});
  const choices=[[original,'KiT · 基础行情与资讯'],...list.map(b=>[b.id,(b.mode==='kit'?'KiT 扩展':b.mode==='analog'?'相似行情':'纯盘面')+' · '+b.start+' 至 '+b.end])];
  if(!choices.some(([id])=>id===batch))choices.push([batch,'指定批次 · '+batch.slice(0,12)]);
  host.innerHTML=`<div class="vline page-tools"><h1>策略回测</h1><span class="tag">历史模拟</span>
    <button id="prepare">补充历史数据</button>
    <select id="versions" aria-label="历史运行"><option value="">历史回测记录</option>${versions.map(v=>`<option value="${v.id}">${esc(v.version)} · ${v.config.code} · ${v.config.strategy} · ${v.config.start} · ${v.id.slice(0,8)}</option>`).join('')}</select></div>
    <dialog id="prep" class="desk-dialog"><button id="closePrep">关闭</button></dialog>
    <div id="source" class="notice" ${!problem&&!q.has('code')?'hidden':''}>
    ${esc(problem)} ${q.has('code')?esc(code)+' '+esc(requestedDay||''):''}
    ${missing?'当前批次没有该标的在指定日期的预测，请手动选择批次或补充历史数据。':sourceResult?.match?'来源输入一致':q.has('forecast_id')||q.has('job_id')?'没有完全匹配的原始记录，将按所选数据重新回测。':'请核对回测区间和数据来源'}
    ${sourceResult?.origin?.model?`<p>原报告 ${esc(sourceResult.origin.model)} · ${esc(sourceResult.origin.anchor)} · ${esc(sourceResult.origin.input_hash?.slice(0,12))}</p>`:''}
    ${candidates.map(c=>`<p><a class="inline-link" href="${sourceLink(c)}">选择 ${esc(c.model)} · ${c.start} 至 ${c.end}</a>　输入 ${esc(c.input_hash.slice(0,12))} · ${c.exact?'一致':'重建 · 差异或缺失 '+esc(c.mismatch_fields?.map(Desk.fieldName).join('、'))}</p>`).join('')}
    ${/^\d{6}$/.test(code)?`<a href="/stock/${code}" class="inline-link">返回研判</a>`:''}</div>
    <form class="panel" id="params"><div class="config-row">
      <label>数据来源<select name="batch">${choices.map(([k,v])=>`<option value="${esc(k)}">${esc(v)}</option>`).join('')}</select></label>
      <label>标的<select name="code">${!stock?`<option value="${esc(code)}">${esc(code)} · 缺样本</option>`:''}${Object.entries(pool).map(([k,v])=>`<option value="${k}">${esc(v.name)} · ${k}</option>`).join('')}</select></label>
      <label>策略<select name="strategy">${['B 融合规则','A 纯盘面','C 群体决策','D 证据复核'].filter(x=>mode==='price2025'?x[0]==='A':mode!=='analog'||'AB'.includes(x[0])).map(s=>`<option value="${s[0]}">${s}</option>`).join('')}</select></label>
      <label>起始日<select name="start" required></select></label><label>结束日<select name="end" required></select></label>
      </div><details id="advanced"><summary>交易参数与成本</summary><div class="vline">
      ${fields.map(([k,title,v])=>`<label>${title}<input name="${k}" type="number" required step="any" value="${v}"></label>`).join('')}
      <label>文本时点<select name="visibility_mode"><option value="reconstructed">历史重建</option><option value="strict">严格入库时点</option></select></label>
      <label>事件归属<select name="role_policy"><option value="verified_actor_v1">校验回购主体并去重</option><option value="archived">原归档对照</option></select></label>
      <label><input name="strict_limits" type="checkbox"> 仅用原始限价</label><button type="button" id="defaults">恢复默认</button><button type="button" id="done">收起参数</button></div></details>
      <div class="vline tools"><button class="primary-button" id="run">运行回测</button><button type="button" id="undo" hidden>撤销修改</button>
      <button type="button" id="lock">锁定对照</button><button type="button" id="save">历史回放</button><button type="button" id="daily">每日模拟</button></div>
      <div id="draft" class="warn"></div></form>
    <div id="message" role="status"></div><div id="report"></div>`;
  const form=$('params'), f=form.elements;
  $('prepare').onclick=()=>{
    if(!$('prep').querySelector('.demand'))mountDemandForm($('prep'),new URLSearchParams({code:f.code.value}));
    $('prep').querySelector('[name=symbol]').value=f.code.value;
    $('prep').showModal();
  };
  $('closePrep').onclick=()=>$('prep').close();
  $('versions').onchange=e=>{if(e.target.value)location.assign('/strategy?run='+e.target.value);};
  f.batch.value=batch;f.code.value=code;
  function dates(day){
    const p=pool[f.code.value],days=p?.dates||[];
    f.start.innerHTML=f.end.innerHTML=days.map(d=>`<option>${d}</option>`).join('');
    f.start.value=day&&!days.includes(day)?'':batch===original&&f.code.value==='600036'&&(!day||day>='2026-07-13')?'2026-07-13':days.find(d=>d>(p.coverage.actions.at(-1)||''))||days[0];
    f.end.value=days.at(-1);
    if(day&&days.includes(day)&&!p.coverage.actions.includes(day)){
      if(f.start.value>day)f.start.value=day;
      const nextAction=p.coverage.actions.find(d=>d>day);
      if(nextAction)f.end.value=days[days.indexOf(nextAction)-1];
    }
    if(day&&!days.includes(day))f.start.insertAdjacentHTML('afterbegin',`<option selected disabled value="">${esc(day)} 缺样本</option>`);
  }
  dates(requestedDay);
  function restore(cfg){
    f.code.value=cfg.code;dates();
    for(const k of ['start','end','strategy'])f[k].value=cfg[k];
    f.strict_limits.checked=cfg.strict_limits;
    f.visibility_mode.value=cfg.visibility_mode||'reconstructed';
    f.role_policy.value=cfg.role_policy||'archived';
    for(const [k,,,scale] of fields)f[k].value=+(cfg[k]*scale).toPrecision(14);
  }
  function draft(){
    const cfg={batch,visibility_mode:f.visibility_mode.value,role_policy:f.role_policy.value,strict_limits:f.strict_limits.checked};
    for(const k of ['code','start','end','strategy'])cfg[k]=f[k].value;
    for(const [k,,,scale] of fields)cfg[k]=f[k].value===''?null:+f[k].value/scale;
    return cfg;
  }
  function sync(){
    const c=draft();
    f.sentiment.disabled=c.strategy==='A';
    if(c.strategy==='A'&&!f.sentiment.value)f.sentiment.value=.2;
    const originalConfig={visibility_mode:'reconstructed',role_policy:'archived',...data?.config};
    const dirty=data?Object.keys(c).filter(k=>c[k]!==originalConfig[k]&&!(typeof c[k]==='number'&&Math.abs(c[k]-originalConfig[k])<1e-14)):[];
    $('draft').textContent=dirty.length?dirty.map(k=>{
      const field=fields.find(x=>x[0]===k);
      if(!field)return Desk.diffText(k,originalConfig[k],c[k],false);
      const [,title,,scale]=field;
      const value=v=>typeof v==='number'?+(v*scale).toPrecision(12):'未填写';
      return title+' '+value(originalConfig[k])+' → '+value(c[k]);
    }).join('，')+'。下方保留上次回测结果。':'';
    $('undo').hidden=!dirty.length;
    $('save').disabled=running||!data?.config_hash||!!dirty.length;
    $('daily').disabled=$('save').disabled||!'AB'.includes(c.strategy)||data?.model!=='kit';
    $('daily').title=data?.model&&data.model!=='kit'?'每日服务仅支持 KiT，不会自动替换模型':'仅限已运行的单股 A/B 方案';
    $('lock').disabled=!data||!!dirty.length||running;
    $('run').disabled=running||!pool[c.code]||!c.start||!c.end;
  }
  function show(){
    disconnect?.();
    disconnect=showReport(host,data,locked,requestedDay,api);
    sync();
  }
  form.oninput=()=>{sequence++;if(running)$('message').textContent='请求已过期，完成后仅保留在运行记录中';running=false;sync();};
  form.onchange=sync;
  f.batch.onchange=()=>location.assign('/strategy?'+new URLSearchParams({batch:f.batch.value,code:f.code.value,...requestedDay&&{date:requestedDay}}));
  f.code.onchange=()=>{dates();$('source').hidden=true;sync();};
  $('undo').onclick=()=>{restore(data.config);sync();};
  $('defaults').onclick=()=>{for(const [k,,v] of fields)f[k].value=v;f.strict_limits.checked=false;f.visibility_mode.value='reconstructed';f.role_policy.value='verified_actor_v1';form.oninput();};
  const closeParams=()=>{$('advanced').open=false;$('advanced').querySelector('summary').focus();};
  $('done').onclick=closeParams;
  form.onkeydown=e=>{if(e.key==='Escape'&&$('advanced').open)closeParams();};
  $('lock').onclick=()=>{locked=locked?null:data;$('lock').textContent=locked?'解除对照':'锁定对照';show();};
  async function execute(){
    if(running)return;
    const cfg=draft(),id=++sequence;
    if(cfg.entry<=cfg.exit||cfg.start>cfg.end){$('message').textContent='请检查日期，退出必须低于入场';return;}
    if($('advanced').open&&matchMedia('(max-width:767px)').matches)closeParams();
    running=true;sync();$('message').textContent='逐日核对中…';
    try{
      const result=await api('/strategy/runs',cfg);
      const next=await api('/strategy/runs/'+result.run_id);
      if(id!==sequence||!host.isConnected)return;
      data=next;
      if(![...$('versions').options].some(o=>o.value===data.run_id))$('versions').add(new Option(cfg.code+' · '+cfg.strategy+' · '+data.run_id.slice(0,8),data.run_id),1);
      show();$('message').textContent='';
    }catch(e){if(id===sequence)$('message').textContent=e.message+(data?' · 保留上次结果':'');}
    finally{if(id===sequence){running=false;sync();}}
  }
  form.onsubmit=e=>{e.preventDefault();execute();};
  for(const id of ['save','daily'])$(id).onclick=async()=>{
    const run=data;
    running=true;sync();$('params').inert=true;$('message').textContent='正在核验方案…';
    try{
      if(id==='daily')await Desk.newPlan(run);
      else{
        const a=await api('/paper/accounts',{run_id:run.run_id,config_hash:run.config_hash});
        location.assign('/paper?account='+a.id);
      }
      $('message').textContent='';
    }catch(e){$('message').textContent=e.message;}
    finally{running=false;$('params').inert=false;sync();}
  };
  sync();
  if(data){restore(data.config);show();}
  else if(!problem&&!missing&&(!q.has('code')&&!q.has('date')||sourceResult?.match))await execute();
  if(q.has('custom'))$('prepare').click();
}
