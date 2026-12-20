async function renderLiveForecastExperiments(panel) {
  panel.innerHTML = '<p role="status">读取到期样本</p>';
  const initialPanel = panel.firstElementChild;
  try {
    const value = await forecastRequest('/experiments/latest');
    if (!panel.isConnected || !initialPanel.isConnected) return;
    const names = {frequency: '频率基线', news: '仅新闻', kit: '仅 KiT', rule: '规则融合', learned: '学习融合'};
    panel.innerHTML = `<h2>${value.status === 'passed' ? '通过当前评估门槛' : '待验证'}</h2>
      <p>日线 20 步 · 到期样本 ${value.sample_count} · 有效折数 ${value.folds.length} · 待核验或到期 ${value.excluded.length}</p>
      <p>${escapeHTML(value.codes.join('、'))} ${escapeHTML(value.days[0] || '')} ${escapeHTML(value.days.at(-1) || '')}</p>
      ${value.folds.map(fold => `<h3>${escapeHTML(fold.test_days.join(' 至 '))}</h3>
        <table><thead><tr><th>模型</th><th>Brier</th><th>准确率</th><th>F1</th><th>AUC</th></tr></thead>
        <tbody>${Object.entries(fold.models).map(([key, m]) => `<tr><th>${names[key]}</th><td>${format(m.brier, 4)}</td>
        <td>${format(m.accuracy * 100)}%</td><td>${format(m.f1)}</td><td>${format(m.auc)}</td></tr>`).join('')}</tbody></table>`).join('')}
      <a class="inline-link" href="${escapeHTML(API + '/experiments/' + value.id)}" download="marketlens-experiment.json">查看实验 JSON</a>`;
  } catch (error) { if (panel.isConnected && initialPanel.isConnected) panel.textContent = error.message; }
}

function kitDeviceLabel(model) {
  if (!model?.device) return '推理设备未记录';
  return [model.device === 'cuda' ? 'CUDA (GPU)' : model.device.toUpperCase(), model.gpu_name, model.precision,
    Number.isFinite(model.elapsed_seconds) ? `${format(model.elapsed_seconds)} 秒` : '',
    Number.isFinite(model.peak_gpu_mib) ? `峰值显存 ${format(model.peak_gpu_mib)} MiB` : ''].filter(Boolean).join(' · ');
}

async function renderHistoricalBacktests(panel) {
  panel.innerHTML = `<h2>历史回测 · 按公开版本重建</h2>
    <p class="research-copy">不同于实时冻结。仅使用可核验原始版本；无可靠除权信息的结果不计入评分。</p>
    <form data-collect class="forecast-controls"><label>股票池（逗号分隔）<input name="codes" required value="600519,300750,000001,601318,600036"></label>
      <label>起始日<input type="date" name="start" required></label><label>结束日<input type="date" name="end" required></label>
      <button class="primary-button">采集真实数据</button></form>
    <label>导入历史数据集 JSON <input type="file" accept=".json" data-import></label>
    <p data-data-status role="status"></p>
    <form data-batch class="forecast-controls"><label>数据集<select name="dataset_id" required></select></label>
      <label>锚点间隔<input name="stride" type="number" min="1" max="250" value="5"></label>
      <label>每股锚点上限<input name="limit" type="number" min="1" max="1000" value="3"></label>
      <label>设备<select name="device"><option selected value="cuda">CUDA (GPU)</option><option value="cpu">CPU</option><option value="auto">Auto</option></select></label>
      <label><input name="use_llm" type="checkbox">启用 LLM 事件抽取（消耗 API 额度）</label>
      <button class="primary-button">提交回测</button></form>
    <details><summary>数据覆盖与缺失</summary><pre data-coverage></pre></details>
    <h3>历史任务</h3><div data-jobs></div><div data-result></div>`;
  const root = panel.querySelector('[data-collect]');
  const alive = () => root.isConnected;
  const dataStatus = panel.querySelector('[data-data-status]');
  const select = panel.querySelector('[name=dataset_id]');
  let datasets = [], active = '', sequence = 0;
  const reload = async () => {
    datasets = await forecastRequest('/backtests/datasets');
    if (!alive()) return;
    const previous = select.value;
    select.innerHTML = datasets.map(d => `<option value="${escapeHTML(d.id)}">${escapeHTML(d.codes.join('、'))} · ${escapeHTML(d.start)} – ${escapeHTML(d.end)}</option>`).join('');
    if (datasets.some(d => d.id === previous)) select.value = previous;
    select.onchange();
  };
  select.onchange = () => {
    const value = datasets.find(d => d.id === select.value);
    panel.querySelector('[data-coverage]').textContent = value ? JSON.stringify(value.coverage, null, 2) : '尚无数据集';
  };
  root.onsubmit = async e => {
    e.preventDefault();
    const button = root.querySelector('button'); button.disabled = true;
    dataStatus.textContent = '正在采集真实行情与公告，可能需要数分钟…';
    try {
      const f = root.elements;
      const result = await forecastRequest('/backtests/datasets/collect', {codes:f.codes.value.split(/[,，\s]+/).filter(Boolean),start:f.start.value,end:f.end.value});
      if (!alive()) return;
      dataStatus.textContent = '采集结束 · 缺失或来源错误 ' + result.errors.length + ' 项。请核查覆盖。';
      await reload();
    } catch (e) { if (alive()) dataStatus.textContent = e.message; }
    finally {button.disabled = false;}
  };
  panel.querySelector('[data-import]').onchange = async e => {
    try {
      const file=e.target.files[0]; if (!file) return;
      await forecastRequest('/backtests/datasets',JSON.parse(await file.text()));
      if (alive()) { dataStatus.textContent='数据已导入'; await reload(); }
    } catch (e) { if (alive()) dataStatus.textContent=e.message; }
  };
  const batch = panel.querySelector('[data-batch]');
  batch.onsubmit = async e => {
    e.preventDefault();
    const f=batch.elements;
    try {
      const job=await forecastRequest('/backtests',{dataset_id:f.dataset_id.value,stride:Number(f.stride.value),limit_per_stock:Number(f.limit.value),device:f.device.value,use_llm:f.use_llm.checked});
      if (alive()) {active=job.id; await refresh();}
    } catch (e) { if(alive()) dataStatus.textContent=e.message; }
  };
  const resultPanel=panel.querySelector('[data-result]');
  const metricsTable=(models) => `<table><thead><tr><th>模型</th><th>样本</th><th>Accuracy</th><th>F1</th><th>AUC</th><th>Brier</th><th>ECE</th></tr></thead><tbody>${Object.entries(models).map(([k,m])=>`<tr><th>${escapeHTML(({frequency:'频率基线',kit:'仅 KiT',rule:'规则融合',news:'仅新闻',learned:'学习融合',shuffled_news:'同日错配'})[k] || k)}</th><td>${m.n}</td><td>${format(m.accuracy,3)}</td><td>${format(m.f1,3)}</td><td>${format(m.auc,3)}</td><td>${format(m.brier,4)}</td><td>${format(m.ece_10_bins,3)}</td></tr>`).join('')}</tbody></table>`;
  async function show(key) {
    const n=++sequence;
    active=key;
    resultPanel.textContent='读取实验结果…';
    try {
      const [report,samples]=await Promise.all([forecastRequest('/backtests/'+key+'/metrics'),forecastRequest('/backtests/'+key+'/samples')]);
      if(!alive()||n!==sequence) return;
      resultPanel.innerHTML=`<h3>历史实验 · ${report.sample_count} 个已预测锚点</h3>
        <p>${['json','csv','html'].map(f=>`<a class="inline-link" href="${escapeHTML(API+'/backtests/'+key+'/export?format='+f)}">${f.toUpperCase()} 导出</a>`).join(' · ')}</p>
        ${Object.entries(report.horizons).map(([h,r])=>`<section><h3>T+${h} · ${r.sample_count} 个可评分样本</h3><p>${r.folds.length ? '滚动验证' : '待验证 · 样本不足，仅探索'} · 剔除 ${escapeHTML(JSON.stringify(r.excluded))}</p>
        ${r.sample_count?metricsTable({kit:r.descriptive_exploratory.kit,rule:r.descriptive_exploratory.rule}):''}
        ${r.folds.map(f=>`<h4>${escapeHTML(f.test_days.join(' 至 '))}</h4>${metricsTable(f.models)}${f.matched_count?'<p>同日可置换子集</p>'+metricsTable(f.matched_six_models):'<p>无同日错配子集</p>'}`).join('')}</section>`).join('')}
        <h3>案例回查</h3><select data-case><option value="">选择案例</option>${samples.map(s=>`<option value="${escapeHTML(s.id)}">${escapeHTML(s.code)} · ${escapeHTML(s.anchor_ts)} · ${s.events} 条事件</option>`).join('')}</select><div data-detail></div>`;
      resultPanel.querySelector('[data-case]').onchange=async e=>{
        const id=e.target.value, detail=resultPanel.querySelector('[data-detail]');
        if(!id){detail.textContent='';return;}
        try {
          const v=await forecastRequest('/backtests/'+key+'/samples/'+id);
          if(!alive()||!detail.isConnected||e.target.value!==id)return;
          detail.innerHTML=`<p>${escapeHTML(v.input.code)} · ${escapeHTML(v.input.anchor_ts)} · 历史重建预测</p><p>${escapeHTML(kitDeviceLabel(v.prediction.model))}</p><canvas class="forecast-canvas" width="700" height="255"></canvas>
          <label>预测期限 <select data-horizon><option value="1">T+1</option><option value="3">T+3</option><option value="5">T+5</option><option value="20">T+20</option></select></label><p data-outcome></p><p>16 条预测路径、分位带（非真实覆盖率）；绿色为可核验的真实收盘走势</p><fieldset><legend>新闻试算</legend>${v.input.events.map(ev=>`<label><input type="checkbox" value="${escapeHTML(ev.ref)}" checked> ${escapeHTML(ev.quote)} · ${format(ev.sentiment)} · ${escapeHTML(ev.source)}</label><br>`).join('')||'无有效新闻'}</fieldset>
          <p data-simulate></p><details><summary>真实结果、原文版本与输入哈希</summary><pre>${escapeHTML(JSON.stringify({outcomes:v.outcome,versions:v.input.versions,excluded:v.input.excluded,input_hash:v.input.input_hash,path_hash:v.prediction.path_hash},null,2))}</pre></details>`;
          const horizonSelect=detail.querySelector('[data-horizon]');
          const p=detail.querySelector('[data-simulate]');
          const showImpact=c=>p.textContent=`纯盘面 ${format(c.p0*100)}% · 融合 ${format(c.p*100)}% · 新闻贡献 ${signed(c.news_pp)} pp（未校准）`;
          let simulation=0;
          const recalculate=async()=>{const rev=++simulation; const h=Number(horizonSelect.value); try {const r=await forecastRequest('/backtests/'+key+'/samples/'+id+'/simulate',{event_ids:[...detail.querySelectorAll('input:checked')].map(x=>x.value),horizon:h});if(rev===simulation&&p.isConnected)showImpact(r.calculation);}catch(e){if(p.isConnected&&rev===simulation)p.textContent=e.message;}};
          const draw=()=>{
            const h=Number(horizonSelect.value), o=v.outcome[String(h)]||{}, pred=v.prediction.horizons[String(h)];
            forecastChart(detail.querySelector('canvas'),{...v.input,...v.prediction,horizon:h,paths:v.prediction.paths.map(path=>path.slice(0,h)),kit:pred.kit,actual_closes:o.actual_closes||[]});
            detail.querySelector('[data-outcome]').textContent = o.label==null ? '真实结果待核验 · '+(o.reason||'pending') : '实际收益 '+signed(o.actual_return*100)+'% · 标签 '+o.label+' · '+o.target_ts;
            showImpact(pred.calculation);
            recalculate();
          };
          horizonSelect.onchange=draw;
          detail.querySelector('fieldset').onchange=recalculate;
          draw();
        } catch(e){if(detail.isConnected)detail.textContent=e.message;}
      };
    } catch(e){if(alive()&&n===sequence)resultPanel.textContent=e.message;}
  }
  async function refresh(){
    if(!alive())return;
    try{
      const jobs=await forecastRequest('/backtests');
      if(!alive())return;
      const host=panel.querySelector('[data-jobs]');
      host.innerHTML=jobs.map(j=>`<p><button data-open="${escapeHTML(j.id)}">${escapeHTML(j.id.slice(0,8))}</button> ${escapeHTML(j.status)} · ${j.completed}/${j.total} · 失败 ${j.failures.length}
        ${['running','queued'].includes(j.status)?`<button data-action="pause" data-id="${escapeHTML(j.id)}">暂停</button>`:['paused','interrupted','completed_with_errors'].includes(j.status)?`<button data-action="resume" data-id="${escapeHTML(j.id)}">继续/重试</button>`:''}
        ${j.failures.length?`<details><summary>失败原因</summary><pre>${escapeHTML(JSON.stringify(j.failures,null,2))}</pre></details>`:''}</p>`).join('')||'尚无任务';
      host.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>show(b.dataset.open));
      host.querySelectorAll('[data-action]').forEach(b=>b.onclick=async()=>{try{await forecastRequest('/backtests/'+b.dataset.id+'/'+b.dataset.action,{});await refresh();}catch(e){dataStatus.textContent=e.message;}});
    }catch(e){if(alive())dataStatus.textContent=e.message;}
  }
  try{await reload();await refresh();}catch(e){if(alive())dataStatus.textContent=e.message;}
  const timer=setInterval(()=>{if(alive())refresh();else clearInterval(timer);},5000);
}
