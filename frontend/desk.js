const Desk=(()=>{
  let controller=new AbortController();
  const esc=v=>escapeHTML(v??'—'), pct=n=>n==null?'—':(100*n).toFixed(2)+'%';
  const num=n=>n==null?'—':n.toLocaleString('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
  const action={BUY:'买入',SELL:'卖出',HOLD:'观望'};
  const state={RUNNING:'运行中',LOCKED:'版本锁定',PAUSED:'已暂停',ARCHIVED:'已封存',REVIEW:'待复核'};
  const reset=()=>{controller.abort();controller=new AbortController();};
  async function api(path,body){
    const options=body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'};
    let res;
    try{res=await fetch(API+path,{...options,signal:controller.signal});}
    catch(e){throw Error('无法连接服务，请检查后端后重试');}
    const r=await res.json();
    if(!res.ok){
      const details=r.error?.details;
      const fields=Array.isArray(details)?details.map(d=>d.loc?.at(-1)).join('、'):'';
      throw Error((r.error?.message||'请求失败')+(fields?' · '+fields:''));
    }
    return r;
  }
  function confirmBox(title,content,button,ask=false){
    const dlg=document.createElement('dialog');
    dlg.className='v5 desk-dialog';
    dlg.innerHTML=`<form method="dialog"><h2>${title}</h2>${content}
      ${ask?'<label>方案名称<input required name="planName" maxlength="64" value="我的每日模拟"></label>':''}
      <div class="vline"><button value="cancel" formnovalidate>取消</button><button class="primary-button" value="ok">${button}</button></div></form>`;
    document.body.append(dlg);dlg.showModal();
    return new Promise(resolve=>{
      const cancel=()=>dlg.close();
      const signal=controller.signal;
      signal.addEventListener('abort',cancel,{once:true});
      dlg.onclose=()=>{signal.removeEventListener('abort',cancel);dlg.remove();resolve(dlg.returnValue==='ok'?(ask?dlg.querySelector('input').value:true):false);};
    });
  }
  async function register(path,draft){
    const slot='marketlens:pending:'+path;
    const prior=JSON.parse(sessionStorage.getItem(slot)||'null');
    const body=JSON.stringify(draft);
    const key=prior?.body===body?prior.key:crypto.randomUUID();
    sessionStorage.setItem(slot,JSON.stringify({body,key}));
    const result=await api(path,{...draft,request_key:key});
    if(JSON.parse(sessionStorage.getItem(slot)||'null')?.key===key)sessionStorage.removeItem(slot);
    return result;
  }
  function fieldName(k){
    return ({code:'股票',batch:'数据来源',start:'开始日期',end:'结束日期',strategy:'策略',capital:'初始资金',strict_limits:'仅原始限价',commission:'佣金',minimum:'最低佣金',transfer:'过户费',slip:'滑点',tax:'印花税',entry:'方向入场',exit:'方向退出',stop:'止损',take:'止盈',sentiment:'情感下限',cap:'仓位上限',visibility_mode:'文本时点',role_policy:'事件归属',data_hash:'行情与资讯',calendar:'交易日历',model_version:'预测模型',engine_version:'回测引擎',rules:'交易规则',version:'版本',path_hash:'预测路径',input_hash:'输入数据',anchor:'预测时间',model:'模型'})[k]||k;
  }
  function diffText(k,a,b,html=true){
    const fmt=x=>{
      if(x==null)return '未记录';
      if(['entry','exit','stop','take','cap','commission','transfer','tax'].includes(k))return +(x*100).toPrecision(10)+'%';
      if(k==='slip')return +(x*10000).toPrecision(10)+' bp';
      return ({true:'开启',false:'关闭',strict:'严格入库',reconstructed:'历史重建',archived:'原归档',verified_actor_v1:'校验主体并去重'})[x]??x;
    };
    const text=fieldName(k)+'　'+fmt(a)+' → '+fmt(b);
    return html?esc(text):text;
  }
  async function newPlan(run){
    const source={source_run_id:run.run_id,config_hash:run.config_hash};
    const r=await api('/paper/plans/preflight',source);
    if(!r.available)throw Error('暂时无法创建模拟账户 · '+r.errors.join('、'));
    const c=r.config;
    const name=await confirmBox('确认每日模拟',`<p>${esc(c.code)} · ${c.strategy} · ¥${num(c.capital)} · 仓位上限 ${pct(c.cap)}</p>
      <p>个人自动调度${r.scheduler_enabled?'已开启':'未启用'}</p>
      ${Object.entries(r.effective_diff||{}).map(([k,[a,b]])=>`<p>${diffText(k,a,b)}</p>`).join('')}
      <details><summary>查看配置编号</summary><p>回测 ${esc(r.source_config_hash?.slice(0,12))} · 模拟 ${esc(r.effective_config_hash?.slice(0,12))}</p></details>
      <p>${esc(r.start_rule)}</p><p>${r.strict_change?'原回测允许推算限价，每日仅用原始限价。':''}历史持仓和待单不转入。须启用后端个人调度。</p>`,'确认并建立',true);
    if(!name)return;
    const result=await register('/paper/plans',{...source,name,preview_hash:r.preview_hash,accept_strict:true});
    location.assign('/paper?account='+result.id);
  }
  function riskText(r){
    const value=r.actual==null?'':r.unit==='ratio'?pct(r.actual):r.unit==='score'?num(r.actual):r.unit==='CNY'?'¥'+num(r.actual):esc(r.actual);
    return `<strong class="${r.level==='block'?'danger':'warn'}">${r.level==='block'?'阻断':r.level==='warning'?'警告':'历史'} · ${esc(r.message)}</strong> ${value}`;
  }
  return {esc,pct,num,action,state,fieldName,diffText,api,register,reset,newPlan,riskText,confirmBox,get signal(){return controller.signal;}};
})();
