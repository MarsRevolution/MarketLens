/* MarketLens browser client. Set window.MARKETLENS_API_BASE before this file for a hosted API. */
const API = window.MARKETLENS_API_BASE || `${location.protocol}//${location.hostname}:8000/api`;
const app = document.querySelector('#app');
const dialog = document.querySelector('#search-dialog');
const input = document.querySelector('#search-input');
const searchResults = document.querySelector('#search-results');
const searchEmpty = document.querySelector('#search-empty');
const toast = document.querySelector('#toast');
const RANGE_LABEL = { '1M': '1 个月', '3M': '3 个月', '1Y': '1 年' };
const CACHE_MS = 20_000;
const cache = new Map();
let currentRange = '1M';
let marketRange = '1D';
let chartMode = 'candle';
let chartCursor = -1;
let chartData = [];
let chartReference;
let searchData = [];
let searchActive = 0;
let searchTimer;
let searchAbort;
let composing = false;
let toastTimer;
let sortKey = 'change_percent';
let sortDirection = -1;
let chartRequestId = 0;
let sessionWatch = [];
let sessionRecent = [];
let rankingMode = 'turnover';
let sectorSort = 'change_percent';
let marketSectors = [];
let showAllRanked = false;
let heatmapPeriod = 'change_percent';
let marketEditorial = {};
let marketStocks = new Map();
let breadthHistory = [];
let breadthPeriod = 20;
let ideasMode = 'popular';
let ideaCode = '';
let rankingExchange = '';
let rankingQuery = '';
let rankingMaxPE = '';
let replayTimer;

const RANKING_MODES = { turnover: '成交额', gainers: '涨幅榜', losers: '跌幅榜', relative: '放量', amplitude: '振幅', volume: '成交量', performance: '近 20 日', cap: '大市值', valuation: '高市盈率' };
const RANK_FIELDS = { turnover: 'estimated_turnover', volume: 'volume', performance: 'return_20d', relative: 'relative_volume', amplitude: 'amplitude_percent', cap: 'market_cap', valuation: 'pe_ttm' };
const SECTOR_SORTS = { change_percent: '当日涨跌', return_5d: '近 5 日', return_20d: '近 20 日', return_60d: '近 60 日', return_120d: '近 120 日', advance_ratio: '上涨占比', estimated_turnover: '估算成交额' };
const MARKET_PERIODS = { change_percent: '当日', return_5d: '5 日', return_20d: '20 日', return_60d: '60 日', return_120d: '120 日' };
const SAMPLE_REPORTS = [
  { code: '600519', name: '贵州茅台', date: '2026-04-17', url: 'https://static.cninfo.com.cn/finalpage/2026-04-17/1225114741.PDF' },
  { code: '002594', name: '比亚迪', date: '2026-03-28', url: 'https://static.cninfo.com.cn/finalpage/2026-03-28/1225045351.PDF' },
  { code: '300750', name: '宁德时代', date: '2026-03-09', url: 'https://static.cninfo.com.cn/finalpage/2026-03-09/1225002666.PDF' },
];
const DISCLOSURE_SEARCH = 'https://www.cninfo.com.cn/new/commonUrl?url=disclosure%2Flist%2Fsearch';

function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}
function format(value, digits = 2) {
  return value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function tone(value) { return value > 0 ? 'up' : value < 0 ? 'down' : 'flat'; }
function signed(value, suffix = '') { return `${Number(value) > 0 ? '+' : ''}${format(value)}${suffix}`; }
function inBillions(value) { return value == null ? '—' : `${format(value / 100_000_000)} 亿`; }
function stockLogo(stock) {
  const code = String(stock.code ?? '');
  const label = escapeHTML((stock.name ?? code).slice(0, 1));
  return `<span class="stock-logo" aria-hidden="true"><span>${label}</span>${/^\d{6}$/.test(code) ? `<img src="/assets/logos/${code}.png" alt="" width="32" height="32" loading="lazy">` : ''}</span>`;
}
function stockLink(stock) {
  const code = escapeHTML(stock.code);
  return `<a class="stock-link symbol-link" href="/stock/${code}" data-nav="/stock/${code}">${stockLogo(stock)}<span>${escapeHTML(stock.name)}</span></a>`;
}
function stockLabel(stock) {
  const code = escapeHTML(stock.code);
  return `<a class="stock-link symbol-link" href="/stock/${code}" data-nav="/stock/${code}">${stockLogo(stock)}<span>${escapeHTML(stock.name)}<span class="ticker">${code}.${escapeHTML(stock.exchange)}</span></span></a>`;
}
function setToast(message) {
  toast.textContent = message;
  toast.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove('show'), 2400);
}
function watchCodes() {
  try {
    const value = JSON.parse(localStorage.getItem('marketlens.watch.v1') || '[]');
    return Array.isArray(value) ? [...new Set(value.filter(x => /^\d{6}$/.test(x)))] : [];
  } catch { return [...sessionWatch]; }
}
function recentCodes() {
  try {
    const value = JSON.parse(localStorage.getItem('marketlens.recent.v1') || '[]');
    return Array.isArray(value) ? [...new Set(value.filter(x => /^\d{6}$/.test(x)))].slice(0, 5) : [];
  } catch { return [...sessionRecent]; }
}
function saveCodes(key, values) {
  try { localStorage.setItem(key, JSON.stringify(values)); return true; }
  catch {
    if (key === 'marketlens.watch.v1') sessionWatch = [...values];
    if (key === 'marketlens.recent.v1') sessionRecent = [...values];
    return false;
  }
}
function isWatched(code) { return watchCodes().includes(code); }
function route() {
  const path = location.pathname.replace(/\/+$/, '') || '/market';
  if (path === '/') { history.replaceState({}, '', '/market'); return { page: 'market' }; }
  if (path === '/market') return { page: 'market' };
  if (path === '/watchlist') return { page: 'watchlist' };
  const match = path.match(/^\/stock\/(\d{6})$/);
  if (match) return { page: 'stock', code: match[1] };
  return { page: 'missing' };
}
function navigate(path, options = {}) {
  if (options.replace) history.replaceState({}, '', path);
  else history.pushState({}, '', path);
  currentRange = '1M';
  chartMode = 'candle';
  chartCursor = -1;
  window.scrollTo(0, 0);
  render();
}
async function getJSON(path, { signal, force = false } = {}) {
  const url = `${API}${path}`;
  if (!force && cache.has(url) && cache.get(url).expires > Date.now()) return cache.get(url).value;
  const response = await fetch(url, { signal, headers: { Accept: 'application/json' } });
  let payload;
  try { payload = await response.json(); } catch { payload = {}; }
  if (!response.ok) {
    const error = new Error(payload?.error?.message || payload?.detail?.message || '行情暂时不可用');
    error.status = response.status;
    throw error;
  }
  cache.set(url, { value: payload, expires: Date.now() + CACHE_MS });
  return payload;
}
function metaText(data) {
  const time = data?.as_of ? new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'short' }).format(new Date(data.as_of)) : '时间未知';
  return `${data?.is_mock ? '模拟行情' : '行情'} · ${time}`;
}
function statusText(status) {
  return ({ pre_open: '盘前', open: '交易中', lunch_break: '午间休市', closed: '已收盘', holiday: '节假日休市', unknown: '状态未知' })[status] || '状态未知';
}
function header(title, subtitle = '', right = '') {
  return `<div class="page-heading"><div><h1>${title}</h1>${subtitle ? `<div class="subheading">${subtitle}</div>` : ''}</div><span class="spacer"></span>${right}</div>`;
}
function indexCards(indices) {
  return `<div class="index-strip" role="group" aria-label="切换指数走势">${indices.map(item => `
    <button type="button" class="index-quote" data-index="${escapeHTML(item.id)}" aria-pressed="${item.id === selectedIndex}">
      <span class="index-name">${escapeHTML(item.name)}</span>
      <strong class="index-quote-value">${format(item.price)}</strong>
      <span class="index-quote-change ${tone(item.change_percent)}">${signed(item.change_percent, '%')}</span>
    </button>`).join('')}</div>`;
}
function chartControls({ stock = false, indexName = '' } = {}) {
  const title = stock ? '历史行情' : `<span id="index-chart-title">${escapeHTML(indexName)}</span><small>模拟行情</small>`;
  const ranges = stock ? ['1M', '3M', '1Y'] : ['1D', '1M', '3M', '1Y'];
  const selected = stock ? currentRange : marketRange;
  return `<div class="chart-head"><h2 class="section-title">${title}${stock ? ` <small id="chart-range-label">${RANGE_LABEL[currentRange]}</small>` : ''}</h2><span class="spacer"></span>${stock ? `<div class="chart-modes" aria-label="图表类型"><button type="button" data-mode="candle" aria-pressed="${chartMode === 'candle'}">日 K</button><button type="button" data-mode="line" aria-pressed="${chartMode === 'line'}">折线</button></div>` : ''}<div class="range-tabs" aria-label="时间范围">${ranges.map(range => `<button type="button" data-range="${range}" aria-pressed="${range === selected}">${range === '1D' ? '分时' : range}</button>`).join('')}</div></div>`;
}
function chartMarkup({ stock = false } = {}) {
  return `<div class="chart-wrap"><canvas id="price-chart" tabindex="0" aria-label="${stock ? '股票历史行情图' : '指数走势图'}，使用左右方向键浏览数据"></canvas><div id="chart-tooltip" class="chart-tooltip" aria-hidden="true" hidden></div></div><div id="chart-summary" class="chart-summary" role="status">正在读取行情</div>`;
}

function selectIndexSeries(index) {
  chartData = (marketRange === '1D' ? index?.intraday : index?.trend) ?? [];
  chartReference = index ? index.price - index.change : undefined;
}
function quoteTable(rows, { manage = false } = {}) {
  const headerCell = (label, key) => manage ? `<th scope="col" aria-sort="${sortKey === key ? (sortDirection > 0 ? 'ascending' : 'descending') : 'none'}"><button type="button" data-sort="${key}">${label}${sortKey === key ? (sortDirection > 0 ? ' ↑' : ' ↓') : ''}</button></th>` : `<th scope="col">${label}</th>`;
  return `<div class="table-scroll"><table class="quote-table"><thead><tr>${headerCell('名称 / 代码', 'name')}${headerCell('最新价', 'price')}${headerCell('涨跌幅', 'change_percent')}${manage ? '<th scope="col">成交量</th><th scope="col">操作</th>' : ''}</tr></thead><tbody>${rows.map(stock => `<tr><td>${stockLabel(stock)}</td><td>${format(stock.price)}</td><td class="${tone(stock.change_percent)}">${signed(stock.change_percent, '%')}</td>${manage ? `<td>${format(stock.volume / 10000, 0)} 万</td><td><button type="button" class="table-action" data-remove="${escapeHTML(stock.code)}" aria-label="移除${escapeHTML(stock.name)}">移除</button></td>` : ''}</tr>`).join('')}</tbody></table></div>`;
}
function statusNote() {
  return `<div class="notice">样本覆盖沪深两市部分股票。行情、指数走势与衍生指标均为模拟演示数据。</div>`;
}
function errorMarkup(error, retry) {
  return `<section class="panel error-state"><strong>行情暂时无法载入</strong><p>${escapeHTML(error.message || '请检查服务连接后重试。')}</p><button class="primary-button" type="button" data-retry="${retry}">重试</button></section>`;
}

function sectionLinks(label, sections) {
  return `<nav class="section-links" aria-label="${label}">${sections.map(([id, title]) => `<a href="#${id}" data-section="${id}">${title}</a>`).join('')}</nav>`;
}

function scrollToSection(id) {
  document.querySelectorAll('.market-sectionbar [data-section]').forEach(link => {
    if (link.dataset.section === id) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  });
  document.getElementById(id)?.scrollIntoView({ block: 'start' });
}

function marketBreadth({ advancing, unchanged, declining, total }, aboveMA = {}, extremes) {
  const groups = [['上涨', advancing, 'up'], ['平盘', unchanged, 'flat'], ['下跌', declining, 'down']];
  return `<section class="panel breadth-panel" aria-labelledby="breadth-title">
    <h2 class="section-title" id="breadth-title">市场宽度 <small>${total} 只模拟样本</small></h2>
    <p class="data-caption">样本涨跌分布</p>
    <div class="breadth-track" aria-hidden="true">${groups.filter(([, count]) => count).map(([, count, color]) => `<span class="${color}" style="flex-grow:${count}"></span>`).join('')}</div>
    <dl class="breadth-counts">${groups.map(([label, count, color]) => `<div><dt>${label}</dt><dd class="${color}">${count}</dd></div>`).join('')}</dl>
    ${Object.keys(aboveMA).length ? `<div class="ma-list">${[50, 200].map(period => {
      const count = aboveMA[period] ?? 0;
      const percent = total ? count / total * 100 : 0;
      return `<div class="ma-row"><span>高于 ${period} 日均线</span><strong>${count}/${total} · ${format(percent, 0)}%</strong><progress max="100" value="${percent}" aria-label="高于 ${period} 日均线的样本占比"></progress></div>`;
    }).join('')}</div>` : ''}
    ${extremes ? `<div class="extreme-row"><span>52 周新高 <strong class="up">${extremes.high}</strong></span><span>52 周新低 <strong class="down">${extremes.low}</strong></span></div>` : ''}
  </section>`;
}

function heatmapPanel(sectors, selected) {
  const limit = Math.max(1, ...sectors.flatMap(sector => sector.stocks.map(stock => Math.abs(stock[heatmapPeriod] ?? 0))));
  return `<div class="industry-toolbar"><div><h2 class="section-title">行业热力图</h2><p class="data-caption">每格一只股票，颜色深浅表示涨跌幅大小</p></div>
    <div class="ranking-modes" role="group" aria-label="热力图周期">${Object.entries(MARKET_PERIODS).map(([key, label]) =>
      `<button type="button" data-heat-period="${key}" aria-pressed="${key === heatmapPeriod}">${label}</button>`).join('')}</div></div>
    <div class="heatmap-grid">${sectors.map(sector => `<section class="heatmap-industry ${selected?.id === sector.id ? 'heatmap-selected' : ''}">
      <button type="button" class="heatmap-heading" data-heat-industry="${escapeHTML(sector.id)}" aria-pressed="${selected?.id === sector.id}"><span>${escapeHTML(sector.name)}</span>
      <strong class="${tone(sector[heatmapPeriod])}">${sector[heatmapPeriod] == null ? '—' : signed(sector[heatmapPeriod], '%')}</strong></button>
      <div class="heatmap-stocks">${sector.stocks.map(stock => {
        const change = stock[heatmapPeriod];
        return `<a class="heat-cell ${tone(change)}" style="--heat:${0.09 + Math.abs(change ?? 0) / limit * 0.36}" href="/stock/${escapeHTML(stock.code)}" data-nav="/stock/${escapeHTML(stock.code)}"><span class="heat-symbol">${stockLogo(stock)}${escapeHTML(stock.name)}</span><b>${change == null ? '—' : signed(change, '%')}</b></a>`;
      }).join('')}</div></section>`).join('')}</div>`;
}

function hotlistsPanel(stocks) {
  const lists = [
    { mode: 'gainers', title: '涨幅领先', value: stock => signed(stock.change_percent, '%') },
    { mode: 'losers', title: '跌幅领先', value: stock => signed(stock.change_percent, '%') },
    { mode: 'turnover', title: '成交最活跃', value: stock => inBillions(stock.estimated_turnover) },
    { mode: 'relative', title: '放量榜', value: stock => `${format(stock.relative_volume)}×` },
    { mode: 'amplitude', title: '日内振幅榜', value: stock => `${format(stock.amplitude_percent)}%` },
  ];
  return lists.map(({ mode, title, value }) => {
    const field = RANK_FIELDS[mode];
    const direction = mode === 'gainers' ? 1 : -1;
    const rows = stocks.filter(stock => field ? stock[field] != null : direction * stock.change_percent > 0)
      .sort((a, b) => field ? b[field] - a[field] : direction * (b.change_percent - a.change_percent)).slice(0, 4);
    return `<section class="panel hotlist-panel"><h3 class="section-title">${title}</h3>
      ${rows.length ? `<ol>${rows.map(stock => `<li>${stockLink(stock)}<strong>${value(stock)}</strong></li>`).join('')}</ol>` : '<p class="data-caption">暂无样本数据</p>'}
      <button type="button" class="stock-link inline-link" data-open-rank="${mode}">在筛选器查看 →</button></section>`;
  }).join('');
}

function rankingPanel(sector, sectors) {
  const sample = sector ? sector.stocks : sectors.flatMap(item => item.stocks);
  const field = RANK_FIELDS[rankingMode];
  const direction = rankingMode === 'gainers' ? 1 : -1;
  const query = rankingQuery.trim().toLowerCase();
  const rows = sample.filter(stock => {
    const matchesRank = field ? stock[field] != null : direction * stock.change_percent > 0;
    const matchesExchange = !rankingExchange || stock.exchange === rankingExchange;
    const matchesQuery = !query || `${stock.name} ${stock.code}`.toLowerCase().includes(query);
    const matchesPE = !rankingMaxPE || (stock.pe_ttm > 0 && stock.pe_ttm <= Number(rankingMaxPE));
    return matchesRank && matchesExchange && matchesQuery && matchesPE;
  });
  rows.sort(field
    ? (a, b) => (b[field] ?? -Infinity) - (a[field] ?? -Infinity)
    : (a, b) => direction * (b.change_percent - a.change_percent));
  const display = showAllRanked ? rows : rows.slice(0, 6);
  return `<div class="industry-toolbar"><div><h2 class="section-title">发现个股</h2><p class="data-caption" aria-live="polite">${escapeHTML(sector?.name ?? '全部行业')} · ${rows.length} / ${sample.length} 只样本</p></div>
    <label>行业 <select id="ranking-industry"><option value="">全部行业</option>${sectors.map(item => `<option value="${escapeHTML(item.id)}" ${item.id === sector?.id ? 'selected' : ''}>${escapeHTML(item.name)}</option>`).join('')}</select></label></div>
    <form class="screener-filters" id="screener-filters"><label>名称或代码 <input name="query" value="${escapeHTML(rankingQuery)}" placeholder="如 600519"></label>
      <label>交易所 <select name="exchange"><option value="">全部</option><option value="SH" ${rankingExchange === 'SH' ? 'selected' : ''}>上交所</option><option value="SZ" ${rankingExchange === 'SZ' ? 'selected' : ''}>深交所</option></select></label>
      <label>市盈率上限 <input name="maxPE" type="number" min="0.01" step="0.01" value="${escapeHTML(rankingMaxPE)}" placeholder="不限"></label>
      <button type="submit">应用筛选</button><button type="button" data-reset-screener>清除</button></form>
    <div class="ranking-modes" role="group" aria-label="榜单类型">${Object.entries(RANKING_MODES).map(([key, label]) => `<button type="button" data-rank="${key}" aria-pressed="${key === rankingMode}">${label}</button>`).join('')}</div>
    ${display.length ? `<div class="table-scroll"><table class="quote-table discovery-table"><thead><tr>
      <th scope="col">名称 / 代码</th><th scope="col">行业</th><th scope="col">最新价（元）</th><th scope="col">日涨跌</th>
      <th scope="col">近 20 日</th><th scope="col">成交量（万股）</th><th scope="col">估算成交额</th><th scope="col">量比</th><th scope="col">振幅</th><th scope="col">总市值</th><th scope="col">市盈率 TTM</th>
    </tr></thead><tbody>${display.map(stock => `<tr>
      <td>${stockLabel(stock)}</td><td>${escapeHTML(stock.industry)}</td><td>${format(stock.price)}</td>
      <td class="${tone(stock.change_percent)}">${signed(stock.change_percent, '%')}</td>
      <td class="${tone(stock.return_20d)}">${stock.return_20d == null ? '—' : signed(stock.return_20d, '%')}</td>
      <td>${stock.volume == null ? '—' : format(stock.volume / 10_000, 0)}</td>
      <td>${inBillions(stock.estimated_turnover)}</td>
      <td>${stock.relative_volume == null ? '—' : `${format(stock.relative_volume)}×`}</td>
      <td>${stock.amplitude_percent == null ? '—' : `${format(stock.amplitude_percent)}%`}</td>
      <td>${inBillions(stock.market_cap)}</td><td>${format(stock.pe_ttm)}</td>
    </tr>`).join('')}</tbody></table></div>` : '<p class="empty-copy">当前范围暂无符合条件的样本。</p>'}
    ${rows.length > 6 ? `<button type="button" class="table-action ranking-more" data-rank-more aria-expanded="${showAllRanked}">${showAllRanked ? '收起列表' : `查看全部 ${rows.length} 只`}</button>` : ''}
    <p class="research-copy">量比为当日成交量 ÷ 前 20 个交易日日均成交量。振幅为日内高低差 ÷ 昨收。</p>`;
}

function industryPanel(selected, sectors) {
  const rows = [...sectors].sort((a, b) => b[sectorSort] - a[sectorSort]);
  return `<div class="industry-toolbar"><h2 class="section-title">行业表现 <small>${sectors.length} 个模拟行业</small></h2>
    <label>排序 <select id="industry-sort">${Object.entries(SECTOR_SORTS).map(([key, label]) => `<option value="${key}" ${key === sectorSort ? 'selected' : ''}>${label}</option>`).join('')}</select></label></div>
    <div class="industry-tiles" role="group" aria-label="选择行业">${[...sectors].sort((a, b) => b.change_percent - a.change_percent).map(sector => `<button type="button" class="industry-tile ${tone(sector.change_percent)}" data-industry="${escapeHTML(sector.id)}" aria-expanded="${selected?.id === sector.id}" aria-controls="industry-${escapeHTML(sector.id)}"><span>${escapeHTML(sector.name)}</span><strong>${signed(sector.change_percent, '%')}</strong><small>${sector.stocks.length} 只样本</small></button>`).join('')}</div>
    <div class="table-scroll"><table class="quote-table industry-table"><thead><tr><th scope="col">行业</th>${Object.values(MARKET_PERIODS).map(label => `<th scope="col">${label}</th>`).join('')}<th scope="col">上涨占比</th><th scope="col">估算成交额</th><th scope="col">领涨股</th></tr></thead>
    <tbody>${rows.map(sector => {
      const open = selected?.id === sector.id;
      return `<tr class="${open ? 'industry-selected' : ''}"><td><button type="button" class="stock-link industry-button" data-industry="${escapeHTML(sector.id)}" aria-expanded="${open}" aria-controls="industry-${escapeHTML(sector.id)}"><span aria-hidden="true">${open ? '▾' : '▸'}</span> ${escapeHTML(sector.name)}</button></td>
        ${Object.keys(MARKET_PERIODS).map(key => `<td class="${tone(sector[key])}">${sector[key] == null ? '—' : signed(sector[key], '%')}</td>`).join('')}<td>${format(sector.advance_ratio, 1)}%</td><td>${inBillions(sector.estimated_turnover)}</td><td>${stockLink(sector.leader)}</td></tr>
        <tr id="industry-${escapeHTML(sector.id)}" ${open ? '' : 'hidden'}><td colspan="9" class="industry-detail">
        ${open ? `<div class="industry-toolbar"><h3>${escapeHTML(sector.name)} · ${sector.stocks.length} 只样本</h3><a class="inline-link" href="#market-ranking" data-section="market-ranking">查看行业榜单 ↑</a></div>${quoteTable([...sector.stocks].sort((a, b) => b.change_percent - a.change_percent))}` : ''}</td></tr>`;
    }).join('')}</tbody></table></div>
    <p class="research-copy">行业涨跌幅为样本等权平均。估算成交额按模拟最新价 × 成交量计算。</p>`;
}

function updateMarketResearch({ ranking = true, industries = true, heatmap = true } = {}) {
  const id = new URLSearchParams(location.search).get('industry');
  const sector = marketSectors.find(item => item.id === id);
  if (ranking) document.querySelector('#market-ranking').innerHTML = rankingPanel(sector, marketSectors);
  if (industries) document.querySelector('#market-industries').innerHTML = industryPanel(sector, marketSectors);
  if (heatmap) document.querySelector('#market-heatmap').innerHTML = heatmapPanel(marketSectors, sector);
}

function selectIndustry(id) {
  const url = new URL(location.href);
  if (id) url.searchParams.set('industry', id);
  else url.searchParams.delete('industry');
  history.replaceState(history.state, '', url);
  showAllRanked = false;
  updateMarketResearch();
}

function stockResearch(stock) {
  const metrics = Object.entries(stock.performance ?? {}).map(([period, change]) =>
    `<div><dt>近 ${period} 个交易日</dt><dd class="${tone(change)}">${signed(change, '%')}</dd></div>`);
  const averages = Object.entries(stock.moving_averages ?? {}).map(([period, value]) =>
    `<div><dt>${period} 日均线</dt><dd>${format(value)} 元</dd></div>`);
  return `<section class="panel research-panel" id="stock-performance">
    <h2 class="section-title">区间表现 <small>模拟日线</small></h2>
    <dl class="performance-grid">${metrics.join('')}</dl>
    <dl class="performance-grid averages-grid">${averages.join('')}</dl>
    <p class="research-copy">区间涨跌以对应交易日前的收盘价为基准。均线为最近相应交易日的收盘价均值。</p>
  </section>`;
}

function disclosurePanel(stock) {
  const report = SAMPLE_REPORTS.find(item => item.code === stock.code);
  return `<section class="panel research-panel" id="stock-disclosures">
    <h2 class="section-title">公告与披露</h2>
    ${report ? `<div class="report-line"><span>2025 年年度报告 <small>${report.date} · 巨潮资讯网</small></span><a class="inline-link" href="${report.url}" target="_blank" rel="noopener">查看原文 ↗</a></div>` : ''}
    <p class="research-copy">可在巨潮资讯网用 ${escapeHTML(stock.code)} 查询定期报告、分红和其他公司公告。</p>
    <a class="disclosure-link inline-link" href="${DISCLOSURE_SEARCH}" target="_blank" rel="noopener">巨潮资讯网 · 公告查询 ↗</a>
  </section>`;
}

function marketBriefPanel(sectors, stocks) {
  const leaders = [...sectors].sort((a, b) => b.return_20d - a.return_20d);
  const maxMove = Math.max(1, ...leaders.map(sector => Math.abs(sector.return_20d)));
  const active = [...stocks].sort((a, b) => b.estimated_turnover - a.estimated_turnover).slice(0, 4);
  return `<aside class="panel market-brief" aria-label="盘面速读">
    <section class="brief-sectors"><div class="market-section-head"><h2 class="section-title">行业表现 <small>近 20 日</small></h2><a class="inline-link" href="#market-industries" data-section="market-industries">全部行业</a></div>
      <div class="brief-sector-list">${leaders.map(sector => `<button type="button" data-heat-industry="${escapeHTML(sector.id)}"><span>${escapeHTML(sector.name)}</span><strong class="${tone(sector.return_20d)}">${signed(sector.return_20d, '%')}</strong><span class="sector-bar" aria-hidden="true"><i class="${tone(sector.return_20d)}" style="--sector-move:${Math.abs(sector.return_20d) / maxMove * 50}%"></i></span></button>`).join('')}</div>
    </section>
    <section class="brief-active"><div class="market-section-head"><h2 class="section-title">活跃股票</h2><button type="button" class="stock-link inline-link" data-open-rank="turnover">查看榜单</button></div>
      <div class="brief-active-row brief-active-label" aria-hidden="true"><span>股票</span><span>现价</span><span>涨跌</span></div>
      ${active.map(stock => `<div class="brief-active-row">${stockLink(stock)}<strong aria-label="现价 ${format(stock.price)}">${format(stock.price)}</strong><span class="${tone(stock.change_percent)}" aria-label="涨跌 ${signed(stock.change_percent, '%')}">${signed(stock.change_percent, '%')}</span></div>`).join('')}
    </section>
  </aside>`;
}

function marketReportsPanel() {
  return `<section class="panel market-section" id="market-reports"><h2 class="section-title">公司披露 <small>定期报告选读</small></h2>
    <div class="report-list">${SAMPLE_REPORTS.map(report => `<article class="report-line">
      <div>${stockLink(report)}<div>2025 年年度报告</div><small>${report.date} · 巨潮资讯网</small></div>
      <a class="inline-link" href="${report.url}" target="_blank" rel="noopener">查看原文 ↗</a></article>`).join('')}</div>
    <a class="inline-link disclosure-link" href="${DISCLOSURE_SEARCH}" target="_blank" rel="noopener">查询更多公告 ↗</a></section>`;
}

function miniTrend(values = []) {
  if (values.length < 2) return '';
  const low = Math.min(...values), span = Math.max(...values) - low || 1;
  const coordinates = values.map((value, i) => `${(1 + i / (values.length - 1) * 96).toFixed(1)},${(27 - (value - low) / span * 24).toFixed(1)}`);
  return `<svg class="symbol-trend" viewBox="0 0 98 30" aria-hidden="true" focusable="false"><polyline points="${coordinates.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.8" vector-effect="non-scaling-stroke"/></svg>`;
}

function trendSymbols(stocks) {
  const rows = [...stocks].sort((a, b) => Math.abs(b.return_20d) - Math.abs(a.return_20d)).slice(0, 6);
  return `<section class="market-section" id="trend-symbols"><div class="industry-toolbar"><div><h2 class="section-title">趋势标的</h2><p class="data-caption">按近 20 个交易日涨跌幅的绝对值排列 · 模拟行情</p></div>
    <button class="stock-link inline-link" type="button" data-open-rank="performance">查看近 20 日涨幅榜 →</button></div>
    <div class="trend-deck">${rows.map(stock => {
      const code = escapeHTML(stock.code);
      return `<a class="panel trend-card" href="/stock/${code}" data-nav="/stock/${code}">
        <div class="trend-card-symbol">${stockLogo(stock)}<span><strong>${escapeHTML(stock.name)}</strong><span class="ticker">${code}.${escapeHTML(stock.exchange)}</span></span></div>
        <div class="trend-card-quote"><strong>${format(stock.price)}</strong><span class="${tone(stock.return_20d)}">${signed(stock.return_20d, '%')}</span></div>
        <div class="trend-card-chart ${tone(stock.return_20d)}">${miniTrend(stock.trend)}</div></a>`;
    }).join('')}</div></section>`;
}

function collectionsPanel() {
  return `<section class="panel" id="market-collections"><h2 class="section-title">股票专题</h2>
    <div class="collection-grid">${Object.entries(RANKING_MODES).map(([mode, label]) => `<button type="button" data-open-rank="${mode}"><span>${label}</span><span aria-hidden="true">↗</span></button>`).join('')}</div></section>`;
}

function calendarPanel(events = []) {
  if (!events.length) return '';
  return `<section class="panel" id="market-calendar"><h2 class="section-title">财报与公司日历 <small>模拟事件</small></h2>
    <ul class="market-calendar">${events.map(item => `<li><time datetime="${escapeHTML(item.date)}">${escapeHTML(item.date)}</time>${stockLink(item)}<span>${escapeHTML(item.event)}</span></li>`).join('')}</ul>
    <p class="data-caption">相对模拟行情快照的演示日程。</p></section>`;
}

function breadthTimeline() {
  const rows = breadthHistory.slice(-breadthPeriod);
  if (!rows.length) return '';
  const peak = Math.max(1, ...rows.flatMap(row => [row.high, row.low]));
  const latest = rows.at(-1);
  return `<div class="industry-toolbar"><div><h2 class="section-title">新高与新低</h2><p class="data-caption">逐日统计突破此前 20 个交易日高低点的样本数</p></div>
    <div class="ranking-modes" role="group" aria-label="市场宽度周期">${[5, 20, 60].map(period =>
      `<button type="button" data-breadth-period="${period}" aria-pressed="${period === breadthPeriod}">${period} 日</button>`).join('')}</div></div>
    <div class="breadth-plot" aria-hidden="true"><div class="breadth-timeline">${rows.map(row =>
      `<div title="${escapeHTML(row.date)} · 新高 ${row.high} 只 / 新低 ${row.low} 只"><i style="--bar-height:${row.high / peak * 50}%"></i><i style="--bar-height:${row.low / peak * 50}%"></i></div>`).join('')}</div><div class="breadth-axis"><span>${peak}</span><span>0</span><span>−${peak}</span></div></div>
    <div class="timeline-dates"><time>${rows[0].date}</time><time>${latest.date}</time></div>
    <p class="data-caption">最新一日 · <span class="up">新高 ${latest.high} 只</span> · <span class="down">新低 ${latest.low} 只</span></p>`;
}

function ideasPanel() {
  const modes = { popular: '热门', recent: '最新', replay: '图表回放' };
  const ideas = (marketEditorial.ideas ?? []).filter(item => (!ideaCode || item.code === ideaCode) &&
    (ideasMode !== 'replay' || item.topic === '走势回看'));
  ideas.sort(ideasMode === 'popular'
    ? (a, b) => (b.likes + b.comments) - (a.likes + a.comments)
    : (a, b) => b.date.localeCompare(a.date));
  const filterStock = marketStocks.get(ideaCode);
  return `<div class="industry-toolbar"><div><h2 class="section-title">社区观点 <small>模拟内容</small></h2>
    ${filterStock ? `<p class="data-caption">筛选：${escapeHTML(filterStock.name)} <button type="button" class="stock-link inline-link" data-idea-code="">显示全部</button></p>` : ''}</div>
    <div class="ideas-actions"><div class="ranking-modes" role="group" aria-label="观点排序与类型">${Object.entries(modes).map(([mode, label]) =>
      `<button type="button" data-ideas-mode="${mode}" aria-pressed="${mode === ideasMode}">${label}</button>`).join('')}</div>
    ${ideas.length > 1 ? '<div class="idea-navigation"><button type="button" data-ideas-step="-1" aria-label="向前浏览观点" aria-controls="ideas-strip" disabled>←</button><button type="button" data-ideas-step="1" aria-label="向后浏览观点" aria-controls="ideas-strip">→</button></div>' : ''}</div></div>
    <div class="idea-grid" id="ideas-strip" aria-label="观点列表">${ideas.map(item => {
      const stock = marketStocks.get(item.code);
      return `<article class="panel idea-card">
        <div class="idea-chart ${tone(stock?.return_20d)}">${stock ? `<span class="idea-chart-symbol">${stockLogo(stock)}${escapeHTML(stock.name)}</span>` : ''}${miniTrend(stock?.trend)}</div>
        <div class="idea-copy"><div class="data-caption">${escapeHTML(item.topic)} · ${escapeHTML(item.date)}</div>
        <h3><button type="button" class="stock-link" data-article="ideas:${escapeHTML(item.id)}">${escapeHTML(item.title)}</button></h3>
        <p>${escapeHTML(item.summary)}</p><footer><span>${escapeHTML(item.author)}</span><span>${item.likes} 赞 · ${item.comments} 条评论</span></footer></div>
      </article>`;
    }).join('')}</div>${ideas.length ? '' : '<p class="empty-copy">当前筛选暂无观点。</p>'}`;
}

function updateIdeasNavigation() {
  const strip = document.querySelector('#ideas-strip');
  if (!strip) return;
  const previous = document.querySelector('[data-ideas-step="-1"]');
  const next = document.querySelector('[data-ideas-step="1"]');
  if (previous) previous.disabled = strip.scrollLeft <= 1;
  if (next) next.disabled = strip.scrollLeft + strip.clientWidth >= strip.scrollWidth - 1;
}

function communityPanel() {
  const items = [...(marketEditorial.community ?? [])].sort((a, b) => b.threads - a.threads);
  return `<section class="panel" id="community-trends"><h2 class="section-title">社区趋势 <small>模拟讨论热度</small></h2>
    <div class="community-list"><div class="community-row community-label" aria-hidden="true"><span>讨论标的</span><span>讨论数</span><span>变化</span><span>观点</span></div>${items.map(item => {
      const stock = marketStocks.get(item.code);
      if (!stock) return '';
      return `<div class="community-row">${stockLabel(stock)}<span>${item.threads} 条讨论</span>
        <span class="${tone(item.change)}" title="较上期讨论数变化">${item.change > 0 ? '+' : ''}${format(item.change, 0)}</span>
        <button type="button" class="table-action" data-idea-code="${escapeHTML(item.code)}">相关观点</button></div>`;
    }).join('')}</div><p class="data-caption">变化值为模拟讨论数较上期的增减。</p></section>`;
}

function newsPanel() {
  return `<section class="panel" id="market-news"><h2 class="section-title">市场资讯 <small>模拟资讯</small></h2>
    <ol class="news-list">${(marketEditorial.news ?? []).map(item => `<li>
      <time datetime="${escapeHTML(item.date)}T${escapeHTML(item.time)}+08:00">${escapeHTML(item.time)}</time>
      <div><span class="data-caption">${escapeHTML(item.topic)}</span><h3><button type="button" class="stock-link" data-article="news:${escapeHTML(item.id)}">${escapeHTML(item.title)}</button></h3>
      <p>${escapeHTML(item.summary)}</p></div></li>`).join('')}</ol></section>`;
}

function ipoPanel() {
  return `<section class="panel" id="market-ipo"><h2 class="section-title">IPO 日历 <small>虚构公司与日期</small></h2>
    <div class="table-scroll ipo-table"><table class="quote-table"><thead><tr><th scope="col">公司</th><th scope="col">交易所</th><th scope="col">日期</th><th scope="col">阶段</th></tr></thead>
    <tbody>${(marketEditorial.ipo ?? []).map(item => `<tr><td>${escapeHTML(item.name)}</td><td>${escapeHTML(item.exchange)}</td><td>${escapeHTML(item.date)}</td><td>${escapeHTML(item.stage)}</td></tr>`).join('')}</tbody></table></div></section>`;
}

function openMarketArticle(key) {
  const [category, id] = key.split(':');
  const article = marketEditorial[category]?.find(item => item.id === id);
  if (!article) return;
  const stock = marketStocks.get(article.code);
  const trend = category === 'ideas' ? (stock?.trend ?? []) : [];
  const articleDialog = document.querySelector('#market-article');
  articleDialog.querySelector('.article-body').innerHTML = `
    <p class="data-caption">${category === 'ideas' ? '模拟观点' : '模拟资讯'} · ${escapeHTML(article.topic)} · ${escapeHTML(article.date)}${article.author ? ` · ${escapeHTML(article.author)}` : ''}</p>
    <h2 id="article-title">${escapeHTML(article.title)}</h2><p>${escapeHTML(article.body)}</p>
    ${trend.length > 1 ? `<div class="article-chart">${miniTrend(trend)}</div><label class="article-replay">图表回看 <input type="range" min="2" max="${trend.length}" value="${trend.length}" data-article-replay="${article.code}"></label><div class="article-controls"><button type="button" data-replay-play>播放</button><p class="data-caption article-price">最新收盘 ${format(trend.at(-1))} 元</p></div>` : ''}
    ${stock ? stockLink(stock) : ''}`;
  if (!articleDialog.open) articleDialog.showModal();
}

function stopArticleReplay() {
  clearInterval(replayTimer);
  replayTimer = undefined;
  const button = document.querySelector('[data-replay-play]');
  if (button) button.textContent = '播放';
}

function updateReplay(slider) {
  const end = Number(slider.value);
  const trend = marketStocks.get(slider.dataset.articleReplay)?.trend ?? [];
  const article = slider.closest('.article-body');
  article.querySelector('.article-chart').innerHTML = miniTrend(trend.slice(0, end));
  article.querySelector('.article-price').textContent = `第 ${end} 个交易日收盘 ${format(trend[end - 1])} 元`;
}

function marketFAQ() {
  return `<section class="panel market-section market-faq" id="market-faq"><h2 class="section-title">数据口径</h2>
    <details><summary>哪些是模拟数据？</summary><p>行情、社区观点与讨论热度、资讯和日历均用于演示。公司披露中单独列出的年报链接指向真实原文。</p></details>
    <details><summary>为什么有两种新高与新低？</summary><p>市场宽度卡统计快照当日的 52 周新高与新低。下方历史图统计每日突破此前 20 个交易日区间的样本数。</p></details>
    <details><summary>行业涨跌如何计算？</summary><p>同一行业样本等权平均，行业热力图和行业表使用相同的周期收益。</p></details></section>`;
}

function peerPanel(stock) {
  const peers = stock.peers ?? [];
  const rows = [stock, ...peers];
  return `<section class="panel research-panel" id="stock-peers"><div class="industry-toolbar"><h2 class="section-title">同行对比 <small>${escapeHTML(stock.industry)} · ${rows.length} 只模拟股票</small></h2></div>
    <div class="table-scroll"><table class="quote-table"><thead><tr><th scope="col">名称 / 代码</th><th scope="col">最新价（元）</th><th scope="col">近 20 交易日</th><th scope="col">总市值</th><th scope="col">市盈率 TTM</th></tr></thead>
    <tbody>${rows.map(item => `<tr class="${item.code === stock.code ? 'industry-selected' : ''}"><td>${item.code === stock.code ? `<strong>${escapeHTML(item.name)}</strong> <span class="market-stamp">当前</span><span class="ticker">${escapeHTML(item.code)}.${escapeHTML(item.exchange)}</span>` : stockLabel(item)}</td><td>${format(item.price)}</td><td class="${tone(item.return_20d)}">${item.return_20d == null ? '—' : signed(item.return_20d, '%')}</td><td>${inBillions(item.market_cap)}</td><td>${format(item.pe_ttm)}</td></tr>`).join('')}</tbody></table></div>
    <p class="research-copy">近 20 交易日涨跌以 20 个交易日前的收盘价为基准。</p></section>`;
}

async function renderMarket() {
  app.innerHTML = `<div class="loading-shell"><span class="spinner"></span>正在载入市场行情</div>`;
  try {
    const data = await getJSON(`/market/overview?range=${marketRange === '1D' ? '1M' : marketRange}`);
    if (route().page !== 'market') return;
    marketSectors = data.sectors;
    const index = data.indices.find(item => item.id === selectedIndex) ?? data.indices[0];
    if (index) selectedIndex = index.id;
    const stocks = data.sectors.flatMap(sector => sector.stocks);
    marketStocks = new Map(stocks.map(stock => [stock.code, stock]));
    marketEditorial = data.editorial ?? {};
    breadthHistory = data.breadth_history ?? [];
    const sections = [
      ['market-summary', '盘面概览'], ['ideas', '观点'], ['community-trends', '社区趋势'],
      ['market-hotlists', '市场异动'], ['market-ranking', '股票筛选'], ['market-news', '资讯'],
      ['market-calendar', '日历'], ['market-heatmap', '行业热力图'], ['market-reports', '公司披露'],
    ];
    app.innerHTML = `<div class="market-workspace market-terminal"><div class="market-content"><header class="market-masthead">
      <div class="market-masthead-top"><h1>中国 A 股</h1><div class="market-session"><span class="market-stamp">${escapeHTML(statusText(data.market_status))}</span><span>${escapeHTML(metaText(data))}</span></div></div>
      </header>
      <div class="market-sectionbar">${sectionLinks('市场栏目', sections)}</div>
      <section class="market-grid market-dashboard" id="market-summary" aria-label="盘面概览">
        <section class="panel chart-panel market-chart">
          ${indexCards(data.indices)}<div class="market-chart-body">${chartControls({ indexName: index?.name ?? '主要指数' })}${chartMarkup()}</div>
        </section>
        ${marketBriefPanel(data.sectors, stocks)}
      </section>
      <div class="market-section market-breadth-grid">
        ${marketBreadth(data.breadth, data.above_ma, data.new_extremes)}
        ${breadthHistory.length ? `<section class="panel" id="market-breadth-history">${breadthTimeline()}</section>` : ''}
      </div>
      <section class="market-section" id="ideas">${ideasPanel()}</section>
      <div class="market-section community-layout">${communityPanel()}${trendSymbols(stocks)}</div>
      <section class="market-section" id="market-hotlists"><h2 class="section-title market-subtitle">市场异动 <small>模拟样本</small></h2><div class="hotlist-grid">${hotlistsPanel(stocks)}</div></section>
      <div class="market-section">${collectionsPanel()}</div>
      <section class="panel market-section" id="market-ranking"></section>
      <div class="market-section market-events-grid">${newsPanel()}<div class="market-calendar-stack">${calendarPanel(data.calendar)}${ipoPanel()}</div></div>
      <section class="panel market-section" id="market-heatmap"></section>
      <section class="panel market-section" id="market-industries"></section>
      ${marketReportsPanel()}${marketFAQ()}${statusNote()}</div></div>`;
    updateMarketResearch();
    updateIdeasNavigation();
    selectIndexSeries(index);
    drawChart();
    if (location.hash) scrollToSection(location.hash.slice(1));
    else document.querySelector('.market-sectionbar [data-section]')?.setAttribute('aria-current', 'location');
  } catch (error) {
    if (route().page === 'market') app.innerHTML = errorMarkup(error, 'market');
  }
}
let selectedIndex = '000001.SH';

async function renderStock(code) {
  app.innerHTML = `<div class="loading-shell"><span class="spinner"></span>正在载入股票行情</div>`;
  try {
    const [stock, history] = await Promise.all([getJSON(`/stocks/${code}`), getJSON(`/stocks/${code}/history?range=${currentRange}`)]);
    if (route().page !== 'stock' || route().code !== code) return;
    saveCodes('marketlens.recent.v1', [code, ...recentCodes().filter(item => item !== code)].slice(0, 5));
    const watched = isWatched(code);
    const metrics = [
      ['今开 / 昨收', `${format(stock.open)} / ${format(stock.previous_close)}`],
      ['日内低 — 高', `${format(stock.low)} — ${format(stock.high)}`],
      ['日内振幅', `${format(stock.amplitude_percent)}%`],
      ['量比（前 20 日）', stock.relative_volume == null ? '—' : `${format(stock.relative_volume)}×`],
      ['近一年低 — 高', `${format(stock.year_low)} — ${format(stock.year_high)}`],
      ['近 20 交易日', signed(stock.return_20d, '%'), tone(stock.return_20d)],
      ['成交量', `${format(stock.volume / 10000, 0)} 万股`],
      ['总市值', inBillions(stock.market_cap)],
      ['市盈率 TTM', format(stock.pe_ttm)],
    ];
    app.innerHTML = `<div class="stock-header">${stockLogo(stock)}<div><h1 class="stock-name">${escapeHTML(stock.name)}</h1><div class="stock-code">${escapeHTML(stock.code)}.${escapeHTML(stock.exchange)} · ${escapeHTML(stock.industry)}</div></div><button class="watch-button" type="button" data-watch="${escapeHTML(code)}" aria-pressed="${watched}">${watched ? '★ 已自选' : '＋ 加自选'}</button></div>
      <div class="stock-quote"><span class="stock-price">${format(stock.price)}</span><span class="quote-asof">CNY</span><strong class="stock-change ${tone(stock.change)}">${signed(stock.change)} (${signed(stock.change_percent, '%')})</strong></div>
      <div class="quote-asof">${escapeHTML(metaText(stock))}</div>
      ${sectionLinks('个股栏目', [['stock-overview', '行情概览'], ['stock-performance', '区间表现'], ['stock-peers', '同行对比'], ['stock-disclosures', '公告与披露']])}
      <div class="stock-grid" id="stock-overview"><section class="panel chart-panel">${chartControls({ stock: true })}${chartMarkup({ stock: true })}</section>
      <section class="panel"><h2 class="section-title">关键指标</h2><div class="metric-list">${metrics.map(([label, value, color = '']) => `<div class="metric-row"><span>${label}</span><strong class="${color}">${value}</strong></div>`).join('')}</div></section></div>
      ${stockResearch(stock)}${peerPanel(stock)}${disclosurePanel(stock)}`;
    chartData = history.data;
    drawChart({ stock: true });
    if (location.hash) scrollToSection(location.hash.slice(1));
  } catch (error) {
    if (route().page !== 'stock' || route().code !== code) return;
    if (error.status === 404) {
      app.innerHTML = `${header('未找到股票', code)}<section class="panel error-state"><strong>没有找到代码为 ${escapeHTML(code)} 的股票</strong><p>请返回市场或搜索其他 A 股标的。</p><button class="primary-button" type="button" data-nav="/market">返回市场</button> <button type="button" data-search="true">搜索股票</button></section>`;
    } else app.innerHTML = errorMarkup(error, `stock:${code}`);
  }
}

async function renderWatchlist() {
  const codes = watchCodes();
  app.innerHTML = `<div class="loading-shell"><span class="spinner"></span>正在读取自选列表</div>`;
  const results = await Promise.allSettled(codes.map(code => getJSON(`/stocks/${code}`)));
  if (route().page !== 'watchlist') return;
  const rows = results.filter(result => result.status === 'fulfilled').map(result => result.value);
  if (results.some(result => result.status === 'rejected')) {
    app.innerHTML = errorMarkup(new Error('部分自选行情暂不可用，请稍后重试。'), 'watchlist');
    return;
  }
  const field = sortKey === 'name' ? 'name' : sortKey;
  rows.sort((a, b) => sortDirection * (field === 'name' ? a.name.localeCompare(b.name, 'zh-CN') : (a[field] ?? -Infinity) - (b[field] ?? -Infinity)));
  const sortOptions = [['change_percent', '涨跌幅'], ['name', '名称'], ['price', '现价']];
  app.innerHTML = `${header('我的自选', `${rows.length} 只股票 · ${rows.length ? '模拟行情' : '从搜索添加感兴趣的股票'}`, `<div class="watch-toolbar"><select id="watch-sort" aria-label="自选排序">${sortOptions.map(([key, label]) => `<option value="${key}" ${sortKey === key ? 'selected' : ''}>按${label}排序</option>`).join('')}</select><button class="primary-button" type="button" data-search="true">＋ 添加股票</button></div>`)}${rows.length ? quoteTable(rows, { manage: true }) : `<section class="panel empty-state"><strong>暂无自选股票</strong><p>搜索并添加感兴趣的股票，报价会在这里持续跟踪。</p><button class="primary-button" type="button" data-search="true">搜索股票</button></section>`}`;
}

async function render() {
  const target = route();
  document.querySelectorAll('[data-route]').forEach(link => link.classList.toggle('active', link.dataset.route === target.page || (target.page === 'stock' && link.dataset.route === 'market')));
  if (target.page === 'market') return renderMarket();
  if (target.page === 'stock') return renderStock(target.code);
  if (target.page === 'watchlist') return renderWatchlist();
  app.innerHTML = `${header('页面不存在')}<section class="panel error-state"><strong>这个地址无法打开</strong><p>股票代码应为六位数字，或返回市场继续研究。</p><button class="primary-button" type="button" data-nav="/market">返回市场</button></section>`;
}

function drawChart({ stock = false } = {}) {
  const canvas = document.querySelector('#price-chart');
  if (!canvas) return;
  const summary = document.querySelector('#chart-summary');
  const tooltip = document.querySelector('#chart-tooltip');
  const data = chartData || [];
  if (tooltip) tooltip.hidden = true;
  if (!data.length) { summary.textContent = '该区间暂无历史数据'; return; }
  const ctx = canvas.getContext('2d');
  const box = canvas.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.floor(box.width * scale));
  canvas.height = Math.max(1, Math.floor(box.height * scale));
  ctx.scale(scale, scale);
  const width = box.width, height = box.height;
  const intraday = !stock && Boolean(data[0].timestamp);
  const afternoon = intraday ? data.findIndex(point => point.timestamp.slice(11, 16) >= '13:00') : -1;
  const gap = afternoon > 0 ? 3 : 0;
  const right = width - (width < 430 ? 62 : 76), top = 14, volumeHeight = stock ? 36 : 0, bottom = height - 26;
  const priceBottom = bottom - volumeHeight;
  const closes = data.map(item => item.close);
  let low = Math.min(...data.map(item => stock && chartMode === 'candle' ? item.low : item.close));
  let high = Math.max(...data.map(item => stock && chartMode === 'candle' ? item.high : item.close));
  const margin = (high - low) * .08 || Math.max(high * .005, .1);
  low -= margin; high += margin;
  const x = i => 7 + (i + (afternoon > 0 && i >= afternoon ? gap : 0)) * (right - 14) / Math.max(1, data.length - 1 + gap);
  const y = value => priceBottom - (value - low) / (high - low) * (priceBottom - top);
  const latest = data.at(-1);
  const rising = intraday ? latest.close >= chartReference : latest.close >= closes[0];
  const lineColor = stock ? (rising ? '#f05252' : '#24b47e') : '#52d5c5';
  ctx.font = '11px system-ui';
  ctx.fillStyle = '#8e8e93';
  ctx.strokeStyle = '#242a34';
  for (let i = 0; i <= 4; i++) {
    const value = low + (high - low) * i / 4;
    const py = y(value);
    ctx.beginPath(); ctx.moveTo(0, py); ctx.lineTo(right, py); ctx.stroke();
    if (stock || Math.abs(y(latest.close) - py) > 15) ctx.fillText(format(value), right + 7, py + 4);
  }
  if (intraday) {
    const times = width < 450 ? ['09:30', '13:00', '15:00']
      : ['09:30', '10:00', '10:30', '11:00', '13:00', '13:30', '14:00', '14:30', '15:00'];
    const marks = width < 650 && width >= 450 ? times.filter((_, index) => index % 2 === 0) : times;
    for (const time of marks) {
      const index = data.findIndex(point => point.timestamp.slice(11, 16) === time);
      if (index >= 0) ctx.fillText(time, Math.max(0, Math.min(right - 26, x(index) - 12)), height - 6);
    }
    if (afternoon > 0) {
      const divider = (x(afternoon - 1) + x(afternoon)) / 2;
      ctx.setLineDash([3, 4]);
      ctx.beginPath(); ctx.moveTo(divider, top); ctx.lineTo(divider, priceBottom); ctx.stroke();
      ctx.setLineDash([]);
    }
  } else {
    const labels = width < 450 ? 3 : 5;
    for (let i = 0; i < labels; i++) {
      const index = Math.round(i * (data.length - 1) / (labels - 1));
      ctx.fillText(String(data[index].date).slice(5), Math.min(right - 30, x(index)), height - 6);
    }
  }
  if (stock && chartMode === 'candle') {
    const maxVolume = Math.max(...data.map(item => item.volume || 0), 1);
    data.forEach((item, i) => {
      const positive = item.close >= item.open;
      ctx.strokeStyle = ctx.fillStyle = positive ? '#f05252' : '#24b47e';
      ctx.beginPath(); ctx.moveTo(x(i), y(item.high)); ctx.lineTo(x(i), y(item.low)); ctx.stroke();
      const candleWidth = Math.max(1.2, Math.min(9, right / data.length * .56));
      const topBody = Math.min(y(item.open), y(item.close));
      ctx.fillRect(x(i) - candleWidth / 2, topBody, candleWidth, Math.max(1, Math.abs(y(item.open) - y(item.close))));
      const barHeight = (item.volume / maxVolume) * volumeHeight;
      ctx.globalAlpha = .38; ctx.fillRect(x(i) - candleWidth / 2, bottom - barHeight, candleWidth, barHeight); ctx.globalAlpha = 1;
    });
  } else {
    const gradient = ctx.createLinearGradient(0, top, 0, priceBottom);
    gradient.addColorStop(0, lineColor + '52');
    gradient.addColorStop(1, lineColor + '03');
    const sessions = afternoon > 0 ? [[0, afternoon - 1], [afternoon, data.length - 1]] : [[0, data.length - 1]];
    ctx.strokeStyle = lineColor; ctx.lineWidth = 1.8; ctx.lineJoin = 'round';
    for (const [first, last] of sessions) {
      const trace = () => {
        ctx.beginPath();
        ctx.moveTo(x(first), y(data[first].close));
        for (let i = first + 1; i <= last; i++) ctx.lineTo(x(i), y(data[i].close));
      };
      trace();
      ctx.lineTo(x(last), priceBottom); ctx.lineTo(x(first), priceBottom); ctx.closePath();
      ctx.fillStyle = gradient; ctx.fill();
      trace(); ctx.stroke();
    }
    if (!stock) {
      const lastY = y(latest.close);
      ctx.beginPath(); ctx.arc(x(data.length - 1), lastY, 3.3, 0, 2 * Math.PI);
      ctx.fillStyle = lineColor; ctx.fill();
      ctx.fillStyle = '#244c49';
      ctx.fillRect(right + 2, lastY - 9, width - right - 3, 18);
      ctx.fillStyle = '#c9fff5';
      ctx.fillText(format(latest.close), right + 7, lastY + 4);
    }
  }
  if (chartCursor >= 0 && chartCursor < data.length) {
    const point = data[chartCursor];
    ctx.strokeStyle = '#9b9ba2'; ctx.setLineDash([3, 4]); ctx.beginPath(); ctx.moveTo(x(chartCursor), top); ctx.lineTo(x(chartCursor), bottom); ctx.stroke(); ctx.setLineDash([]);
    const pointTime = intraday ? `${point.timestamp.slice(0, 10)} · ${point.timestamp.slice(11, 16)} UTC+8` : point.date;
    const change = intraday && chartReference > 0 ? signed((point.close / chartReference - 1) * 100, '%') : '';
    summary.textContent = stock ? `${point.date} · 开 ${format(point.open)}　高 ${format(point.high)}　低 ${format(point.low)}　收 ${format(point.close)}　量 ${format(point.volume / 10000, 0)} 万股` : `${pointTime} · ${format(point.close)} 点${change ? ` · 较昨收 ${change}` : ''}`;
    if (!stock && tooltip) {
      ctx.beginPath(); ctx.arc(x(chartCursor), y(point.close), 4, 0, 2 * Math.PI);
      ctx.fillStyle = lineColor; ctx.fill();
      tooltip.innerHTML = `<strong>${format(point.close)} 点</strong><span>${escapeHTML(pointTime)}</span>${change ? `<span>较昨收 ${change}</span>` : ''}`;
      tooltip.hidden = false;
      const left = x(chartCursor) + 12;
      tooltip.style.left = `${Math.max(0, left + tooltip.offsetWidth <= width ? left : x(chartCursor) - tooltip.offsetWidth - 12)}px`;
      tooltip.style.top = `${Math.max(0, Math.min(y(point.close) + 9, bottom - tooltip.offsetHeight))}px`;
    }
  } else {
    const first = data[0], last = data.at(-1);
    summary.textContent = intraday
      ? `${last.timestamp.slice(0, 10)} · 北京时间 UTC+8 · 2 分钟采样 · 午间休市 11:30–13:00`
      : `${first.date} 至 ${last.date} · 最新 ${format(last.close)}${stock ? ' 元' : ' 点'} · ${data.length} 个交易日`;
  }
  canvas.onpointermove = event => {
    const bounds = canvas.getBoundingClientRect();
    const pointer = event.clientX - bounds.left;
    chartCursor = data.reduce((nearest, _, i) => Math.abs(x(i) - pointer) < Math.abs(x(nearest) - pointer) ? i : nearest, 0);
    drawChart({ stock });
  };
  canvas.onpointerleave = () => { chartCursor = -1; drawChart({ stock }); };
  canvas.onkeydown = event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault();
    chartCursor = chartCursor < 0 ? data.length - 1 : Math.max(0, Math.min(data.length - 1, chartCursor + (event.key === 'ArrowRight' ? 1 : -1)));
    drawChart({ stock });
  };
}

async function refreshChart() {
  const target = route();
  const requestId = ++chartRequestId;
  const range = target.page === 'market' ? marketRange : currentRange;
  document.querySelectorAll('[data-range]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.range === range)));
  const rangeLabel = document.querySelector('#chart-range-label');
  if (rangeLabel) rangeLabel.textContent = RANGE_LABEL[currentRange];
  const summary = document.querySelector('#chart-summary');
  if (!summary) return;
  summary.textContent = '正在读取历史行情';
  try {
    if (target.page === 'stock') {
      const response = await getJSON(`/stocks/${target.code}/history?range=${currentRange}`);
      if (requestId !== chartRequestId || route().page !== 'stock' || route().code !== target.code) return;
      chartData = response.data;
      drawChart({ stock: true });
    } else if (target.page === 'market') {
      const response = await getJSON(`/market/overview?range=${marketRange === '1D' ? '1M' : marketRange}`);
      if (requestId !== chartRequestId || route().page !== 'market') return;
      const index = response.indices.find(item => item.id === selectedIndex) ?? response.indices[0];
      const title = document.querySelector('#index-chart-title');
      if (title && index) title.textContent = index.name;
      selectIndexSeries(index);
      drawChart();
    }
  } catch (error) {
    if (requestId !== chartRequestId) return;
    summary.innerHTML = `${escapeHTML(error.message)} <button type="button" class="table-action" data-retry-chart="true">重试</button>`;
  }
}

function openSearch() {
  if (dialog.open) return;
  input.value = '';
  searchData = [];
  searchActive = 0;
  renderSearchResults([]);
  dialog.showModal();
  input.focus();
  loadRecents();
}
function renderSearchResults(items, query = '') {
  searchData = items;
  searchResults.innerHTML = items.map((item, index) => `<button class="search-option" type="button" role="option" aria-selected="${index === searchActive}" data-result="${index}">${stockLogo(item)}<strong>${escapeHTML(item.name)}</strong><span class="search-symbol">${escapeHTML(item.code)}.${escapeHTML(item.exchange)} · ${escapeHTML(item.industry || '')}</span></button>`).join('');
  searchEmpty.hidden = items.length > 0;
  searchEmpty.textContent = query ? '未找到相关股票' : '最近访问为空，输入名称或代码搜索';
  if (items.length) input.setAttribute('aria-activedescendant', `search-option-${searchActive}`);
  else input.removeAttribute('aria-activedescendant');
  searchResults.querySelectorAll('[data-result]').forEach((button, index) => { button.id = `search-option-${index}`; });
}
async function loadRecents() {
  const codes = recentCodes();
  if (!codes.length) return;
  try {
    const found = await Promise.all(codes.map(code => getJSON(`/stocks/${code}`).catch(() => null)));
    if (dialog.open && !input.value.trim()) renderSearchResults(found.filter(Boolean));
  } catch { /* Search remains available when recent data cannot load. */ }
}
async function querySearch() {
  const query = input.value.trim();
  clearTimeout(searchTimer);
  searchTimer = setTimeout(async () => {
    searchAbort?.abort();
    if (!query) { renderSearchResults([]); loadRecents(); return; }
    searchAbort = new AbortController();
    try {
      const result = await getJSON(`/stocks/search?q=${encodeURIComponent(query)}&limit=8`, { signal: searchAbort.signal, force: true });
      if (input.value.trim() !== query) return;
      searchActive = 0;
      renderSearchResults(result.items, query);
    } catch (error) {
      if (error.name === 'AbortError') return;
      renderSearchResults([], query);
      searchEmpty.innerHTML = '搜索失败，请检查网络后 <button type="button" class="table-action" data-search-retry="true">重试</button>';
    }
  }, 200);
}
function chooseSearch(index) {
  const item = searchData[index];
  if (!item) return;
  dialog.close();
  navigate(`/stock/${item.code}`);
}

async function toggleWatch(code) {
  const codes = watchCodes();
  const exists = codes.includes(code);
  const next = exists ? codes.filter(item => item !== code) : [...codes, code];
  const stored = saveCodes('marketlens.watch.v1', next);
  const name = document.querySelector('.stock-name')?.textContent || code;
  setToast(`${exists ? '已移除' : '已添加'}${name}${stored ? '' : ' · 仅本次会话有效'}`);
  await render();
  document.querySelector(`[data-watch="${code}"]`)?.focus();
}

document.addEventListener('click', event => {
  const button = event.target.closest('button,a');
  if (!button) return;
  if (button.matches('[data-nav]')) {
    if (button.tagName === 'A' && (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)) return;
    if (button.closest('#market-article')) document.querySelector('#market-article').close();
    event.preventDefault(); navigate(button.dataset.nav); return;
  }
  if (button.matches('[data-section]')) {
    if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    history.replaceState(history.state, '', button.href);
    scrollToSection(button.dataset.section);
    return;
  }
  if (button.matches('[data-breadth-period]')) {
    breadthPeriod = Number(button.dataset.breadthPeriod);
    document.querySelector('#market-breadth-history').innerHTML = breadthTimeline();
    document.querySelector(`[data-breadth-period="${breadthPeriod}"]`)?.focus();
    return;
  }
  if (button.matches('[data-ideas-mode]')) {
    ideasMode = button.dataset.ideasMode;
    document.querySelector('#ideas').innerHTML = ideasPanel();
    updateIdeasNavigation();
    document.querySelector(`[data-ideas-mode="${ideasMode}"]`)?.focus();
    return;
  }
  if (button.matches('[data-ideas-step]')) {
    const strip = document.querySelector('#ideas-strip');
    const card = strip?.firstElementChild;
    if (!card) return;
    const gap = parseFloat(getComputedStyle(strip).columnGap) || 0;
    const left = Number(button.dataset.ideasStep) * (card.getBoundingClientRect().width + gap);
    strip.scrollBy({ left, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
    return;
  }
  if (button.matches('[data-idea-code]')) {
    ideaCode = button.dataset.ideaCode;
    ideasMode = 'popular';
    document.querySelector('#ideas').innerHTML = ideasPanel();
    updateIdeasNavigation();
    scrollToSection('ideas');
    document.querySelector('[data-ideas-mode="popular"]')?.focus({ preventScroll: true });
    return;
  }
  if (button.matches('[data-article]')) { openMarketArticle(button.dataset.article); return; }
  if (button.matches('[data-replay-play]')) {
    if (replayTimer !== undefined) { stopArticleReplay(); return; }
    const slider = document.querySelector('[data-article-replay]');
    if (Number(slider.value) >= Number(slider.max)) slider.value = slider.min;
    button.textContent = '暂停';
    updateReplay(slider);
    replayTimer = setInterval(() => {
      slider.value = Number(slider.value) + 1;
      updateReplay(slider);
      if (Number(slider.value) >= Number(slider.max)) stopArticleReplay();
    }, 250);
    return;
  }
  if (button.matches('[data-reset-screener]')) {
    rankingQuery = rankingExchange = rankingMaxPE = '';
    selectIndustry('');
    document.querySelector('#screener-filters input')?.focus();
    return;
  }
  if (button.matches('[data-rank]')) {
    rankingMode = button.dataset.rank;
    showAllRanked = false;
    updateMarketResearch({ industries: false, heatmap: false });
    document.querySelector(`[data-rank="${rankingMode}"]`)?.focus();
    return;
  }
  if (button.matches('[data-open-rank]')) {
    rankingMode = button.dataset.openRank;
    rankingQuery = rankingExchange = rankingMaxPE = '';
    selectIndustry('');
    scrollToSection('market-ranking');
    document.querySelector(`[data-rank="${rankingMode}"]`)?.focus({ preventScroll: true });
    return;
  }
  if (button.matches('[data-heat-period]')) {
    heatmapPeriod = button.dataset.heatPeriod;
    updateMarketResearch({ ranking: false, industries: false });
    document.querySelector(`[data-heat-period="${heatmapPeriod}"]`)?.focus();
    return;
  }
  if (button.matches('[data-heat-industry]')) {
    const id = button.dataset.heatIndustry;
    const selected = new URLSearchParams(location.search).get('industry');
    selectIndustry(button.classList.contains('heatmap-heading') && selected === id ? '' : id);
    scrollToSection('market-industries');
    document.querySelector(`.industry-button[data-industry="${CSS.escape(id)}"]`)?.focus({ preventScroll: true });
    return;
  }
  if (button.matches('[data-rank-more]')) {
    showAllRanked = !showAllRanked;
    updateMarketResearch({ industries: false, heatmap: false });
    document.querySelector('[data-rank-more]')?.focus({ preventScroll: showAllRanked });
    return;
  }
  if (button.matches('[data-industry]')) {
    const id = button.dataset.industry;
    const selected = new URLSearchParams(location.search).get('industry');
    selectIndustry(selected === id ? '' : id);
    const control = button.classList.contains('industry-tile') ? '.industry-tile' : '.industry-button';
    document.querySelector(`${control}[data-industry="${CSS.escape(id)}"]`)?.focus();
    return;
  }
  if (button.matches('[data-search]')) { openSearch(); return; }
  if (button.matches('[data-watch]')) { toggleWatch(button.dataset.watch); return; }
  if (button.matches('[data-remove]')) {
    const code = button.dataset.remove;
    const stock = button.closest('tr')?.querySelector('.stock-link')?.textContent || code;
    saveCodes('marketlens.watch.v1', watchCodes().filter(item => item !== code));
    setToast(`已移除${stock}`); renderWatchlist(); return;
  }
  if (button.matches('[data-index]')) {
    selectedIndex = button.dataset.index;
    chartCursor = -1;
    document.querySelectorAll('[data-index]').forEach(item => item.setAttribute('aria-pressed', String(item === button)));
    refreshChart();
    return;
  }
  if (button.matches('[data-range]')) {
    if (route().page === 'market') marketRange = button.dataset.range;
    else currentRange = button.dataset.range;
    chartCursor = -1;
    refreshChart();
    return;
  }
  if (button.matches('[data-mode]')) { chartMode = button.dataset.mode; chartCursor = -1; drawChart({ stock: true }); document.querySelectorAll('[data-mode]').forEach(item => item.setAttribute('aria-pressed', item === button)); return; }
  if (button.matches('[data-sort]')) {
    const key = button.dataset.sort;
    sortDirection = sortKey === key ? -sortDirection : (key === 'name' ? 1 : -1);
    sortKey = key; renderWatchlist(); return;
  }
  if (button.matches('[data-result]')) { chooseSearch(Number(button.dataset.result)); return; }
  if (button.matches('[data-search-retry]')) { querySearch(); return; }
  if (button.matches('[data-retry]')) {
    const target = button.dataset.retry;
    if (target === 'market') { cache.clear(); renderMarket(); }
    else if (target === 'watchlist') { cache.clear(); renderWatchlist(); }
    else if (target.startsWith('stock:')) { cache.clear(); renderStock(target.slice(6)); }
    return;
  }
  if (button.matches('[data-retry-chart]')) { cache.clear(); refreshChart(); return; }
  if (button.matches('[data-route]')) { event.preventDefault(); navigate(button.getAttribute('href')); return; }
  if (button.id === 'search-open') { openSearch(); return; }
  if (button.id === 'search-close') { dialog.close(); return; }
});
document.addEventListener('submit', event => {
  if (event.target.id !== 'screener-filters') return;
  event.preventDefault();
  const filters = new FormData(event.target);
  rankingQuery = String(filters.get('query') ?? '');
  rankingExchange = String(filters.get('exchange') ?? '');
  rankingMaxPE = String(filters.get('maxPE') ?? '');
  showAllRanked = false;
  updateMarketResearch({ industries: false, heatmap: false });
  document.querySelector('#screener-filters button[type="submit"]')?.focus();
});
document.addEventListener('input', event => {
  if (!event.target.matches('[data-article-replay]')) return;
  stopArticleReplay();
  updateReplay(event.target);
});
document.addEventListener('change', event => {
  if (event.target.id === 'ranking-industry') {
    selectIndustry(event.target.value);
    document.querySelector('#ranking-industry')?.focus();
  }
  if (event.target.id === 'industry-sort') {
    sectorSort = event.target.value;
    updateMarketResearch({ ranking: false, heatmap: false });
    document.querySelector('#industry-sort')?.focus();
  }
  if (event.target.id === 'watch-sort') { sortKey = event.target.value; renderWatchlist(); }
});
input.addEventListener('compositionstart', () => { composing = true; });
input.addEventListener('compositionend', () => { composing = false; querySearch(); });
input.addEventListener('input', () => { if (!composing) querySearch(); });
input.addEventListener('keydown', event => {
  if (event.isComposing || composing) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    if (!searchData.length) return;
    event.preventDefault();
    searchActive = (searchActive + searchData.length + (event.key === 'ArrowDown' ? 1 : -1)) % searchData.length;
    searchResults.querySelectorAll('[role="option"]').forEach((item, i) => item.setAttribute('aria-selected', String(i === searchActive)));
    input.setAttribute('aria-activedescendant', `search-option-${searchActive}`);
  }
  if (event.key === 'Enter') { event.preventDefault(); chooseSearch(searchActive); }
});
dialog.addEventListener('close', () => { document.querySelector('#search-open').focus(); });
document.querySelector('#market-article').addEventListener('close', stopArticleReplay);
document.addEventListener('keydown', event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); openSearch(); }
});
window.addEventListener('popstate', render);
document.addEventListener('error', event => {
  if (event.target.matches?.('.stock-logo img')) event.target.hidden = true;
}, true);
document.addEventListener('scroll', event => {
  if (event.target.id === 'ideas-strip') updateIdeasNavigation();
}, true);
window.addEventListener('resize', () => {
  updateIdeasNavigation();
  drawChart({ stock: route().page === 'stock' });
});
render();
