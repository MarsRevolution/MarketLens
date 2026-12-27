/* MarketLens browser client. Set window.MARKETLENS_API_BASE before this file for a hosted API. */
const localDev = location.port === '5173' && ['localhost', '127.0.0.1'].includes(location.hostname);
const API = window.MARKETLENS_API_BASE || `${location.protocol}//${location.hostname}:${localDev ? 8001 : 8000}/api`;
const app = document.querySelector('#app');
const dialog = document.querySelector('#search-dialog');
const input = document.querySelector('#search-input');
const searchResults = document.querySelector('#search-results');
const searchEmpty = document.querySelector('#search-empty');
const toast = document.querySelector('#toast');
const RANGE_LABEL = { '1M': '1 个月', '3M': '3 个月', '1Y': '1 年' };
const CACHE_MS = 20_000;
const cache = new Map();
let currentRange = '3M';
let marketRange = '1D';
let chartMode = 'candle';
let stockInterval = '1d';
let showMovingAverages = true;
let showMacd = true;
let stockChartMeta = {};
let stockTradeDate = '';
let comparisonData = null;
let comparisonCursor = -1;
let moneyFlowData = null;
let moneyFlowCursor = -1;
let moneyFlowRequestId = 0;
let chartCursor = -1;
let chartZoom = 1;
let chartOffset = 0;
let chartDrag;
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
let quoteRequestId = 0;
let comparisonRequestId = 0;
let sessionWatch = [];
let sessionRecent = [];
const WATCH_KEY = 'marketlens.watch.v1';
const WATCH_CLIENT_KEY = 'marketlens.watch-client.v1';
let watchClientId;
let syncedWatchList;
let watchSyncInFlight = false;
let watchSyncPending = false;
let latestWatchStatus;
let watchSyncError = '';
let intelRequestId = 0;
let analysisRequestId = 0;
let rankingMode = 'turnover';
let sectorSort = 'change_percent';
let marketSectors = [];
let showAllRanked = false;
let heatmapPeriod = 'change_percent';
let marketEditorial = {};
let communityTimer;
let communitySnapshot;
let marketStocks = new Map();
let breadthHistory = [];
let breadthPeriod = 20;
let breadthRefreshTimer;
let ideasMode = 'popular';
let ideaCode = '';
let rankingExchange = '';
let rankingQuery = '';
let rankingMaxPE = '';

const RANKING_MODES = { turnover: '成交额', gainers: '涨幅榜', losers: '跌幅榜', relative: '放量', amplitude: '振幅', volume: '成交量', cap: '大市值', valuation: '高市盈率' };
const RANK_FIELDS = { turnover: 'estimated_turnover', volume: 'volume', performance: 'return_20d', relative: 'relative_volume', amplitude: 'amplitude_percent', cap: 'market_cap', valuation: 'pe_ttm' };
const SECTOR_SORTS = { change_percent: '当日涨跌', advance_ratio: '上涨占比', estimated_turnover: '成交额' };
const MARKET_PERIODS = { change_percent: '当日' };

function escapeHTML(value) {
  return String(value ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
}
function format(value, digits = 2) {
  return value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}
function tone(value) { return value > 0 ? 'up' : value < 0 ? 'down' : 'flat'; }
function signed(value, suffix = '') { return value == null ? '—' : `${Number(value) > 0 ? '+' : ''}${format(value)}${suffix}`; }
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
    const value = JSON.parse(localStorage.getItem(WATCH_KEY) || '[]');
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
  try {
    localStorage.setItem(key, JSON.stringify(values));
    if (key === WATCH_KEY) syncWatchPolling();
    return true;
  }
  catch {
    if (key === WATCH_KEY) sessionWatch = [...values];
    if (key === 'marketlens.recent.v1') sessionRecent = [...values];
    return false;
  }
}

function pollingClientId() {
  const stored = localStorage.getItem(WATCH_CLIENT_KEY);
  if (/^[0-9a-f]{32}$/.test(stored || '')) return stored;
  watchClientId ||= Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('');
  localStorage.setItem(WATCH_CLIENT_KEY, watchClientId);
  return watchClientId;
}

function updateWatchPollingStatus() {
  const label = document.querySelector('#watch-polling-status');
  if (!label) return;
  if (watchSyncError) {
    label.textContent = watchSyncError;
    return;
  }
  if (!latestWatchStatus) {
    label.textContent = '正在同步自选资讯…';
    return;
  }
  const { stocks, interval_seconds } = latestWatchStatus;
  if (!stocks.length) {
    label.textContent = '添加自选股后，相关资讯会自动更新。';
    return;
  }
  const last = stocks.map(stock => stock.last_success).filter(Boolean).sort().at(-1);
  const time = last && new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit',
  }).format(new Date(last));
  const interval = interval_seconds % 60 === 0 ? String(interval_seconds / 60) + ' 分钟' : String(interval_seconds) + ' 秒';
  const failed = stocks.filter(stock => stock.error).length;
  label.textContent = ['每 ' + interval + ' 自动更新 ' + stocks.length + ' 只自选股',
    time ? '上次自动更新于 ' + time : '等待首次自动更新',
    failed ? failed + ' 只上次更新失败' : ''].filter(Boolean).join(' · ');
}

async function syncWatchPolling() {
  if (watchSyncInFlight) {
    watchSyncPending = true;
    return;
  }
  watchSyncInFlight = true;
  try {
    const codes = watchCodes().sort();
    if (codes.length || localStorage.getItem(WATCH_CLIENT_KEY)) {
      const clientId = pollingClientId();
      const path = '/intel/watchlist/' + clientId;
      const snapshot = JSON.stringify({ codes });
      const syncKey = clientId + snapshot;
      if (syncKey === syncedWatchList) {
        latestWatchStatus = await getJSON(path, { force: true });
        if (JSON.stringify(latestWatchStatus.stocks.map(stock => stock.code)) !== JSON.stringify(codes)) {
          syncedWatchList = undefined;
          watchSyncPending = true;
        }
      } else {
        const response = await fetch(API + path, {
          method: 'POST', headers: { 'Content-Type': 'application/json' }, body: snapshot,
        });
        if (!response.ok) throw new Error('同步失败');
        latestWatchStatus = await response.json();
        syncedWatchList = syncKey;
      }
    } else {
      latestWatchStatus = { stocks: [] };
    }
    watchSyncError = '';
  } catch {
    watchSyncError = '自选资讯暂时无法更新，页面会自动重试。';
  } finally {
    watchSyncInFlight = false;
    updateWatchPollingStatus();
    if (watchSyncPending) {
      watchSyncPending = false;
      syncWatchPolling();
    }
  }
}
function isWatched(code) { return watchCodes().includes(code); }
function route() {
  const path = location.pathname.replace(/\/+$/, '') || '/market';
  if (path === '/') { history.replaceState({}, '', '/market'); return { page: 'market' }; }
  if (path === '/market') return { page: 'market' };
  if (path === '/watchlist') return { page: 'watchlist' };
  if (path === '/experiments' || path === '/forecast') return { page: 'forecast' };
  if (path === '/paper' || path === '/risks') return {page:path.slice(1)};
  if (path === '/strategy') return { page: 'strategy' };
  const match = path.match(/^\/stock\/(\d{6})$/);
  if (match) return { page: 'stock', code: match[1] };
  return { page: 'missing' };
}
function navigate(path, options = {}) {
  if (options.replace) history.replaceState({}, '', path);
  else history.pushState({}, '', path);
  currentRange = '3M';
  chartMode = 'candle';
  stockInterval = '1d';
  stockTradeDate = '';
  chartCursor = -1;
  chartZoom = 1;
  chartOffset = 0;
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
  const source = ({
    sina: '新浪财经实时数据',
    tencent: '腾讯财经实时数据',
    'eastmoney+sina': '东方财富 / 新浪财经数据',
  })[data?.source] ?? '东方财富实时数据';
  return `${source} · ${time}`;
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
  const title = stock ? '历史行情' : `<span id="index-chart-title">${escapeHTML(indexName)}</span><small>指数走势</small>`;
  const ranges = stock ? (stockInterval === '1d' ? ['1M', '3M', '1Y'] : []) : ['1D', '1M', '3M', '1Y'];
  const selected = stock ? currentRange : marketRange;
  return `<div class="chart-head"><h2 class="section-title">${title}${stock ? ` <small id="chart-range-label">${stockInterval === '1d' ? RANGE_LABEL[currentRange] : '5 分钟采样'}</small>` : ''}</h2><span class="spacer"></span>${stock ? `<div class="chart-modes" aria-label="图表周期"><button type="button" data-interval="1d" aria-pressed="${stockInterval === '1d'}">日 K</button><button type="button" data-interval="5m" aria-pressed="${stockInterval === '5m' && chartMode === 'candle'}">5 分钟 K</button><button type="button" data-intraday="true" aria-pressed="${stockInterval === '5m' && chartMode === 'line'}">分时</button></div><button type="button" data-toggle="ma" aria-pressed="${showMovingAverages}">MA</button><button type="button" data-toggle="macd" aria-pressed="${showMacd}">MACD</button>` : ''}<div class="range-tabs" aria-label="时间范围">${ranges.map(range => `<button type="button" data-range="${range}" aria-pressed="${range === selected}">${range === '1D' ? '分时' : range}</button>`).join('')}</div>${stock && stockInterval === '5m' ? `<label class="chart-date-label">交易日 <select data-trade-date aria-label="选择交易日">${(stockChartMeta.available_dates || []).map(day => `<option value="${day}" ${day === stockTradeDate ? 'selected' : ''}>${day}</option>`).join('')}</select></label>` : ''}</div>`;
}
function chartMarkup({ stock = false } = {}) {
  return `<div class="chart-wrap"><canvas id="price-chart" tabindex="0" aria-label="${stock ? '股票历史行情图' : '指数走势图'}，使用左右方向键浏览数据"></canvas><div class="chart-empty" hidden>当前时段暂无行情</div><div id="chart-tooltip" class="chart-tooltip" aria-hidden="true" hidden></div><div class="chart-zoom" aria-label="缩放图表"><button type="button" data-zoom="out" aria-label="缩小时间范围">−</button><button type="button" data-zoom="in" aria-label="放大时间范围">＋</button><button type="button" data-zoom="reset">重置</button></div></div><div id="chart-summary" class="chart-summary" role="status">正在读取行情</div>`;
}

function selectIndexSeries(index) {
  chartData = (marketRange === '1D' ? index?.intraday : index?.trend) ?? [];
  chartReference = index?.price != null && index.change != null ? index.price - index.change : undefined;
}
function quoteTable(rows, { manage = false } = {}) {
  const headerCell = (label, key) => manage ? `<th scope="col" aria-sort="${sortKey === key ? (sortDirection > 0 ? 'ascending' : 'descending') : 'none'}"><button type="button" data-sort="${key}">${label}${sortKey === key ? (sortDirection > 0 ? ' ↑' : ' ↓') : ''}</button></th>` : `<th scope="col">${label}</th>`;
  return `<div class="table-scroll"><table class="quote-table"><thead><tr>${headerCell('名称 / 代码', 'name')}${headerCell('最新价', 'price')}${headerCell('涨跌幅', 'change_percent')}${manage ? '<th scope="col">成交量</th><th scope="col">操作</th>' : ''}</tr></thead><tbody>${rows.map(stock => `<tr><td>${stockLabel(stock)}</td><td>${format(stock.price)}</td><td class="${tone(stock.change_percent)}">${signed(stock.change_percent, '%')}</td>${manage ? `<td>${format(stock.volume / 10000, 0)} 万</td><td><button type="button" class="table-action" data-remove="${escapeHTML(stock.code)}" aria-label="移除${escapeHTML(stock.name)}">移除</button></td>` : ''}</tr>`).join('')}</tbody></table></div>`;
}
function statusNote() {
  return `<div class="notice">行情与指数来自东方财富、新浪财经公开接口，报价存在源站延迟；停牌、未上市及特殊证券的部分指标可能为空。市场榜单展示当前接口返回的活跃股票。</div>`;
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

function marketBreadth({ advancing, unchanged, declining, total, universe_total, coverage }, aboveMA = {}, extremes) {
  const scope = coverage === 'complete' ? '全市场' : '部分覆盖';
  const coverageLabel = universe_total ? ` · 行情源共 ${format(universe_total, 0)} 只` : '';
  const groups = [['上涨', advancing, 'up'], ['平盘', unchanged, 'flat'], ['下跌', declining, 'down']];
  return `<section class="panel breadth-panel" aria-labelledby="breadth-title">
    <div class="breadth-main">
      <div class="breadth-distribution">
        <h2 class="section-title" id="breadth-title">市场宽度 <small>${scope} · 有行情 ${format(total, 0)} 只${coverageLabel}</small></h2>
        <div class="breadth-track" aria-hidden="true">${groups.filter(([, count]) => count).map(([, count, color]) => `<span class="${color}" style="flex-grow:${count}"></span>`).join('')}</div>
      </div>
      <dl class="breadth-counts">${groups.map(([label, count, color]) => `<div><dt>${label}</dt><dd><strong class="${color}">${format(count, 0)}</strong><span>${total ? format(count / total * 100, 0) + '%' : '—'}</span></dd></div>`).join('')}</dl>
    </div>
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
    ${sectors.length ? `<div class="heatmap-grid">${sectors.map(sector => `<section class="heatmap-industry ${selected?.id === sector.id ? 'heatmap-selected' : ''}">
      <button type="button" class="heatmap-heading" data-heat-industry="${escapeHTML(sector.id)}" aria-pressed="${selected?.id === sector.id}"><span>${escapeHTML(sector.name)}</span>
      <strong class="${tone(sector[heatmapPeriod])}">${sector[heatmapPeriod] == null ? '—' : signed(sector[heatmapPeriod], '%')}</strong></button>
      <div class="heatmap-stocks">${sector.stocks.map(stock => {
        const change = stock[heatmapPeriod];
        return `<a class="heat-cell ${tone(change)}" style="--heat:${0.09 + Math.abs(change ?? 0) / limit * 0.38}" href="/stock/${escapeHTML(stock.code)}" data-nav="/stock/${escapeHTML(stock.code)}"><span class="heat-symbol">${stockLogo(stock)}<span>${escapeHTML(stock.name)}</span></span><b>${signed(change, '%')}</b></a>`;
      }).join('')}</div></section>`).join('')}</div>` : '<p class="empty-copy">暂无可展示的行业行情。</p>'}`;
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
      ${rows.length ? `<ol>${rows.map(stock => `<li>${stockLink(stock)}<strong>${value(stock)}</strong></li>`).join('')}</ol>` : '<p class="data-caption">当前数据源没有返回该指标</p>'}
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
  return `<div class="industry-toolbar"><div><h2 class="section-title">发现个股</h2><p class="data-caption" aria-live="polite">${escapeHTML(sector?.name ?? '全部行业')} · ${rows.length} / ${sample.length} 只活跃股票</p></div>
    <label>行业 <select id="ranking-industry"><option value="">全部行业</option>${sectors.map(item => `<option value="${escapeHTML(item.id)}" ${item.id === sector?.id ? 'selected' : ''}>${escapeHTML(item.name)}</option>`).join('')}</select></label></div>
    <form class="screener-filters" id="screener-filters"><label>名称或代码 <input name="query" value="${escapeHTML(rankingQuery)}" placeholder="如 600519"></label>
      <label>交易所 <select name="exchange"><option value="">全部</option><option value="SH" ${rankingExchange === 'SH' ? 'selected' : ''}>上交所</option><option value="SZ" ${rankingExchange === 'SZ' ? 'selected' : ''}>深交所</option><option value="BJ" ${rankingExchange === 'BJ' ? 'selected' : ''}>北交所</option></select></label>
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
  return `<div class="industry-toolbar"><h2 class="section-title">行业表现 <small>${sectors.length} 个行业</small></h2>
    <label>排序 <select id="industry-sort">${Object.entries(SECTOR_SORTS).map(([key, label]) => `<option value="${key}" ${key === sectorSort ? 'selected' : ''}>${label}</option>`).join('')}</select></label></div>
    <div class="industry-tiles" role="group" aria-label="选择行业">${[...sectors].sort((a, b) => b.change_percent - a.change_percent).map(sector => `<button type="button" class="industry-tile ${tone(sector.change_percent)}" data-industry="${escapeHTML(sector.id)}" aria-expanded="${selected?.id === sector.id}" aria-controls="industry-${escapeHTML(sector.id)}"><span>${escapeHTML(sector.name)}</span><strong>${signed(sector.change_percent, '%')}</strong><small>${sector.stocks.length} 只活跃股票</small></button>`).join('')}</div>
    <div class="table-scroll"><table class="quote-table industry-table"><thead><tr><th scope="col">行业</th>${Object.values(MARKET_PERIODS).map(label => `<th scope="col">${label}</th>`).join('')}<th scope="col">上涨占比</th><th scope="col">估算成交额</th><th scope="col">领涨股</th></tr></thead>
    <tbody>${rows.map(sector => {
      const open = selected?.id === sector.id;
      return `<tr class="${open ? 'industry-selected' : ''}"><td><button type="button" class="stock-link industry-button" data-industry="${escapeHTML(sector.id)}" aria-expanded="${open}" aria-controls="industry-${escapeHTML(sector.id)}"><span aria-hidden="true">${open ? '▾' : '▸'}</span> ${escapeHTML(sector.name)}</button></td>
        ${Object.keys(MARKET_PERIODS).map(key => `<td class="${tone(sector[key])}">${sector[key] == null ? '—' : signed(sector[key], '%')}</td>`).join('')}<td>${format(sector.advance_ratio, 1)}%</td><td>${inBillions(sector.estimated_turnover)}</td><td>${stockLink(sector.leader)}</td></tr>
        <tr id="industry-${escapeHTML(sector.id)}" ${open ? '' : 'hidden'}><td colspan="9" class="industry-detail">
        ${open ? `<div class="industry-toolbar"><h3>${escapeHTML(sector.name)} · ${sector.stocks.length} 只活跃股票</h3><a class="inline-link" href="#market-ranking" data-section="market-ranking">查看行业榜单 ↑</a></div>${quoteTable([...sector.stocks].sort((a, b) => b.change_percent - a.change_percent))}` : ''}</td></tr>`;
    }).join('')}</tbody></table></div>
    <p class="research-copy">行业涨跌幅为当前行情覆盖股票的等权平均；区间收益暂不提供。</p>`;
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
    <h2 class="section-title">区间表现 <small>东方财富历史日线</small></h2>
    <dl class="performance-grid">${metrics.join('')}</dl>
    <dl class="performance-grid averages-grid">${averages.join('')}</dl>
    <p class="research-copy">区间涨跌以对应交易日前的收盘价为基准。均线为最近相应交易日的收盘价均值。</p>
  </section>`;
}

function disclosurePanel(code = '') {
  return `<section class="panel research-panel" id="stock-disclosures">
    <h2 class="section-title">新闻与公告</h2>
    <form class="intel-query" id="intel-query-form" role="search" aria-label="更新新闻与公告">
      <label for="intel-query">股票代码或关键词</label>
      <input id="intel-query" value="${escapeHTML(code)}" maxlength="80" placeholder="例如 600519" required>
      <button type="submit" class="primary-button" data-intel-fetch>更新资讯</button>
      <button type="button" data-intel-search>搜索资讯</button>
    </form>
    <div class="intel-actions">
      <select id="intel-source" aria-label="信息来源"><option value="all">全部</option><option value="news">新闻</option><option value="announcement">公告</option><option value="discussion">讨论帖</option><option value="hotspot">全网热点</option></select>
      <div class="ranking-modes" role="group" aria-label="排序"><button type="button" data-intel-sort="time" aria-pressed="true">按时间</button><button type="button" data-intel-sort="hot" aria-pressed="false">按热度</button></div>
      <div class="ranking-modes intel-view" role="group" aria-label="文本对比">
        <button type="button" data-intel-view="clean" aria-pressed="true" aria-controls="intel-list">精简版</button>
        <button type="button" data-intel-view="raw" aria-pressed="false" aria-controls="intel-list">原文</button>
      </div>
    </div>
    <div id="intel-fetch-status" class="research-copy" role="status"></div>
    <div id="intel-status" class="research-copy" role="status">${code ? '正在读取已保存的信息…' : ''}</div><div id="intel-list" class="intel-list" data-view="clean"></div>
  </section>`;
}

const intelCard = document.createElement('template');
intelCard.innerHTML = `<article class="intel-item">
  <div class="intel-meta"><span data-source></span><time></time><span data-body-kind></span><span data-engagement hidden></span></div>
  <h3><a target="_blank" rel="noopener noreferrer"></a></h3>
  <p data-excerpt></p>
  <details><summary>查看全文</summary><pre data-clean></pre></details>
  <pre data-raw aria-label="原文"></pre>
</article>`;

function renderIntelItem(item) {
  const card = intelCard.content.cloneNode(true);
  const sourceNames = { eastmoney_announcement: '东方财富公告', cninfo_announcement: '巨潮资讯公告', eastmoney_news: '东方财富新闻',
    eastmoney_guba: '东方财富股吧', xueqiu_discussion: '雪球讨论', taoguba_discussion: '淘股吧讨论', tavily_news: '全网热点 · Tavily' };
  const textKinds = { body: '正文', summary: '来源摘要', title: '标题', unknown: '历史记录' };
  card.querySelector('[data-source]').textContent = sourceNames[item.source] || '场外资讯';
  card.querySelector('time').textContent = item.published_at || '时间未知';
  if (item.published_at && ['tavily_news', 'xueqiu_discussion', 'taoguba_discussion'].includes(item.source)) {
    card.querySelector('time').title = '搜索索引估计的发布时间或更新时间';
  }
  card.querySelector('[data-body-kind]').textContent = textKinds[item.body_kind] || '';
  const engagement = [item.views == null ? '' : `${item.views} 阅读`, item.comments == null ? '' : `${item.comments} 评论`].filter(Boolean);
  const counts = card.querySelector('[data-engagement]');
  counts.hidden = !engagement.length;
  counts.textContent = engagement.join(' · ');
  const link = card.querySelector('a');
  link.textContent = item.title;
  try {
    const url = new URL(item.url);
    if (url.protocol === 'https:' || url.protocol === 'http:') {
      link.href = url.href;
      link.textContent += ' ↗';
    }
  } catch { /* No source link available. */ }
  const content = item.clean_content || '';
  card.querySelector('[data-excerpt]').textContent = content.length > 300 ? content.slice(0, 300) + '…' : content;
  card.querySelector('[data-raw]').textContent = item.raw_content || '';
  card.querySelector('[data-clean]').textContent = content;
  return card;
}

async function loadIntel(query = document.querySelector('#intel-query')?.value || '', source = document.querySelector('#intel-source')?.value || 'all', sort = 'time') {
  const list = document.querySelector('#intel-list'), status = document.querySelector('#intel-status');
  if (!list || !query.trim()) return;
  const requestId = ++intelRequestId;
  list.dataset.sort = sort;
  document.querySelectorAll('[data-intel-sort]').forEach(button => button.setAttribute('aria-pressed', button.dataset.intelSort === sort));
  status.textContent = '正在读取…';
  try {
    const data = await getJSON(`/intel?query=${encodeURIComponent(query.trim())}&source=${source}&sort=${sort}`, { force: true });
    if (!list.isConnected || requestId !== intelRequestId) return;
    const seen = new Set();
    const items = data.items.filter(item => {
      // Older API versions may return the same article under several titles.
      if (!item.url || ['https://www.cninfo.com.cn/', 'https://data.eastmoney.com/notices/'].includes(item.url)) return true;
      if (seen.has(item.url)) return false;
      seen.add(item.url);
      return true;
    });
    status.textContent = `${items.length} 条已存信息`;
    list.replaceChildren(...items.map(renderIntelItem));
    if (!items.length) {
      const empty = document.createElement('div');
      empty.className = 'empty-copy';
      empty.textContent = '暂无相关资讯。可输入股票代码或关键词后点击「更新资讯」。';
      list.append(empty);
    }
  } catch (error) {
    if (list.isConnected && requestId === intelRequestId) status.textContent = `读取失败：${error.message}`;
  }
}

async function fetchIntel(button) {
  const input = document.querySelector('#intel-query');
  const value = (input?.value || '').trim();
  const status = document.querySelector('#intel-fetch-status');
  if (!value || !status || button.disabled) return;
  button.disabled = true;
  status.textContent = '正在更新新闻与公告…';
  try {
    const response = await fetch(`${API}/intel/fetch`, { method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' }, body: JSON.stringify({ query: value }) });
    const result = await response.json();
    if (!response.ok) throw new Error(result?.error?.message || result?.detail?.message || '更新失败');
    const searchStatus = result.web_search === 'disabled' ? ' · 全网搜索需配置 API' : '';
    status.textContent = `${result.stock_code || result.query} · 新增 ${result.inserted} 条资讯${searchStatus}${result.errors?.length ? ' · 部分来源暂不可用' : ''}`;
    if (status.isConnected && input.value.trim() === value) {
      await loadIntel(result.stock_code || value, undefined, document.querySelector('#intel-list')?.dataset.sort);
    }
  } catch (error) { status.textContent = `更新失败：${error.message}`; }
  finally { button.disabled = false; }
}

function marketBriefPanel(sectors, stocks) {
  const leaders = [...sectors].sort((a, b) => b.change_percent - a.change_percent).slice(0, 4);
  const maxMove = Math.max(1, ...leaders.map(sector => Math.abs(sector.change_percent)));
  const active = [...stocks].sort((a, b) => b.estimated_turnover - a.estimated_turnover).slice(0, 4);
  return `<aside class="panel market-brief" aria-label="盘面速读">
    <section class="brief-sectors"><div class="market-section-head"><h2 class="section-title">行业表现 <small>当日</small></h2><a class="inline-link" href="#market-industries" data-section="market-industries">全部行业</a></div>
      <div class="brief-sector-list">${leaders.map(sector => `<button type="button" data-heat-industry="${escapeHTML(sector.id)}"><span>${escapeHTML(sector.name)}</span><strong class="${tone(sector.change_percent)}">${signed(sector.change_percent, '%')}</strong><span class="sector-bar" aria-hidden="true"><i class="${tone(sector.change_percent)}" style="--sector-move:${Math.abs(sector.change_percent) / maxMove * 50}%"></i></span></button>`).join('')}</div>
    </section>
    <section class="brief-active"><div class="market-section-head"><h2 class="section-title">活跃股票</h2><button type="button" class="stock-link inline-link" data-open-rank="turnover">查看榜单</button></div>
      <div class="brief-active-row brief-active-label" aria-hidden="true"><span>股票</span><span>现价</span><span>涨跌</span></div>
      ${active.map(stock => `<div class="brief-active-row">${stockLink(stock)}<strong aria-label="现价 ${format(stock.price)}">${format(stock.price)}</strong><span class="${tone(stock.change_percent)}" aria-label="涨跌 ${signed(stock.change_percent, '%')}">${signed(stock.change_percent, '%')}</span></div>`).join('')}
    </section>
  </aside>`;
}

function marketReportsPanel() {
  return '';
}

function miniTrend(values = []) {
  if (values.length < 2) return '';
  const low = Math.min(...values), span = Math.max(...values) - low || 1;
  const coordinates = values.map((value, i) => `${(1 + i / (values.length - 1) * 96).toFixed(1)},${(27 - (value - low) / span * 24).toFixed(1)}`);
  return `<svg class="symbol-trend" viewBox="0 0 98 30" aria-hidden="true" focusable="false"><polyline points="${coordinates.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.8" vector-effect="non-scaling-stroke"/></svg>`;
}

function trendSymbols(stocks) {
  const rows = [...stocks].sort((a, b) => b.estimated_turnover - a.estimated_turnover).slice(0, 6);
  return `<section class="market-section" id="trend-symbols"><div class="industry-toolbar"><div><h2 class="section-title">成交活跃标的</h2><p class="data-caption">按实时成交额排列</p></div>
    <button class="stock-link inline-link" type="button" data-open-rank="turnover">查看成交额榜 →</button></div>
    <div class="trend-deck">${rows.map(stock => {
      const code = escapeHTML(stock.code);
      return `<a class="panel trend-card" href="/stock/${code}" data-nav="/stock/${code}">
        <div class="trend-card-symbol">${stockLogo(stock)}<span><strong>${escapeHTML(stock.name)}</strong><span class="ticker">${code}.${escapeHTML(stock.exchange)}</span></span></div>
        <div class="trend-card-quote"><strong>${format(stock.price)}</strong><span class="${tone(stock.change_percent)}">${signed(stock.change_percent, '%')}</span></div>
        <div class="trend-card-chart ${tone(stock.change_percent)}">${miniTrend(stock.trend)}</div></a>`;
    }).join('')}</div></section>`;
}

function collectionsPanel() {
  return `<section class="panel" id="market-collections"><h2 class="section-title">股票专题</h2>
    <div class="collection-grid">${Object.entries(RANKING_MODES).map(([mode, label]) => `<button type="button" data-open-rank="${mode}"><span>${label}</span><span aria-hidden="true">↗</span></button>`).join('')}</div></section>`;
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
  const modes = { popular: '热门', recent: '最新' };
  const ideas = (marketEditorial.ideas ?? []).filter(item => !ideaCode || item.code === ideaCode);
  const isSnapshot = Boolean(marketEditorial.community_snapshot_at);
  ideas.sort(ideasMode === 'popular' && !isSnapshot
    ? (a, b) => (b.views + b.comments * 5) - (a.views + a.comments * 5)
    : (a, b) => b.date.localeCompare(a.date));
  const filterStock = marketStocks.get(ideaCode);
  const source = isSnapshot ? `东方财富股吧 · 公开帖子快照（${marketEditorial.community_snapshot_at}）`
    : marketEditorial.community_cached ? '东方财富股吧 · 上次成功更新' : '东方财富股吧 · 按阅读与评论热度排序';
  return `<div class="industry-toolbar"><div><h2 class="section-title">社区讨论 <small>${escapeHTML(source)}</small></h2>
    ${filterStock ? `<p class="data-caption">筛选：${escapeHTML(filterStock.name)} <button type="button" class="stock-link inline-link" data-idea-code="">显示全部</button></p>` : ''}</div>
    <div class="ideas-actions">${isSnapshot ? '' : `<div class="ranking-modes" role="group" aria-label="观点排序与类型">${Object.entries(modes).map(([mode, label]) =>
      `<button type="button" data-ideas-mode="${mode}" aria-pressed="${mode === ideasMode}">${label}</button>`).join('')}</div>`}
    ${ideas.length > 1 ? '<div class="idea-navigation"><button type="button" data-ideas-step="-1" aria-label="向前浏览观点" aria-controls="ideas-strip" disabled>←</button><button type="button" data-ideas-step="1" aria-label="向后浏览观点" aria-controls="ideas-strip">→</button></div>' : ''}</div></div>
    <div class="idea-grid" id="ideas-strip" aria-label="观点列表">${ideas.map(item => {
      const stock = marketStocks.get(item.code);
      return `<article class="panel idea-card">
        <div class="idea-chart ${tone(stock?.return_20d)}">${stock ? `<span class="idea-chart-symbol">${stockLogo(stock)}${escapeHTML(stock.name)}</span>` : ''}${miniTrend(stock?.trend)}</div>
        <div class="idea-copy"><div class="data-caption">${escapeHTML(item.topic)} · ${escapeHTML(item.date)}</div>
        <h3><a class="stock-link" href="${escapeHTML(item.url)}" target="_blank" rel="noopener noreferrer">${escapeHTML(item.title)} ↗</a></h3>
        <p>${escapeHTML(item.summary)}</p><footer><span>${escapeHTML(item.author)}</span>${isSnapshot ? '' : `<span>${format(item.views, 0)} 阅读 · ${format(item.comments, 0)} 评论</span>`}</footer></div>
      </article>`;
    }).join('')}</div>${ideas.length ? '' : `<p class="empty-copy">${communityEmptyMessage()}</p>`}`;
}

function communityEmptyMessage() {
  if (marketEditorial.community_errors?.length) return '东方财富股吧暂未返回可用帖子，系统会自动重试。';
  if (marketEditorial.community_updated_at) return '本轮未获取到股吧帖子，系统会自动重试。';
  return '正在读取股吧帖子…';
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
  const items = marketEditorial.community ?? [];
  return `<section class="panel" id="community-trends"><h2 class="section-title">社区热度 <small>股吧帖子阅读与评论</small></h2>
    <div class="community-list"><div class="community-row community-label" aria-hidden="true"><span>讨论标的</span><span>帖子数</span><span>阅读 / 评论</span><span>讨论区</span></div>${items.map(item => {
      const stock = marketStocks.get(item.code);
      return `<div class="community-row"><a class="stock-link symbol-link" href="/stock/${escapeHTML(item.code)}" data-nav="/stock/${escapeHTML(item.code)}"><span>${escapeHTML(stock?.name || item.code)}</span><span class="ticker">${escapeHTML(item.code)}</span></a><span>${item.posts} 条</span>
        <span>${format(item.views, 0)} 阅读 · ${format(item.comments, 0)} 评论</span>
        <a class="table-action" href="${escapeHTML(item.url)}" target="_blank" rel="noopener noreferrer">进入股吧 ↗</a></div>`;
    }).join('') || `<p class="data-caption">${communityEmptyMessage()}</p>`}</div><p class="data-caption">${marketEditorial.community_updated_at ? `最近成功获取 ${escapeHTML(marketEditorial.community_updated_at)} · ` : ''}按阅读量与评论量聚合，热度分 = 阅读 + 评论 × 5。</p></section>`;
}

function newsItems(items, emptyText) {
  const text = value => escapeHTML(String(value ?? '').replace(/<\/?em>/gi, ''));
  return items.map(item => `<li>
    <time><span>${escapeHTML(item.date)}</span><span>${escapeHTML(item.time)}</span></time>
    <div><span class="data-caption">${escapeHTML(item.topic)}</span><h3><a class="stock-link" href="${escapeHTML(item.url || '#')}" target="_blank" rel="noopener noreferrer">${text(item.title)}</a></h3>
    <p>${text(item.summary)}</p></div></li>`).join('') || `<li class="news-empty">${emptyText}</li>`;
}

function newsPanel() {
  return `<section class="panel" id="market-news"><h2 class="section-title">市场资讯 <small>全网热点</small></h2>
    <ol class="news-list">${newsItems(marketEditorial.news ?? [], '暂无实时资讯')}</ol></section>`;
}

async function loadMarketHotspots() {
  try {
    const data = await getJSON('/intel/hotspots?limit=18', { force: true });
    if (route().page !== 'market' || !document.querySelector('#market-news .news-list')) return;
    const hotspots = data.items.map(item => {
      const [date = '', time = ''] = String(item.published_at || '').split(' ');
      return { ...item, date, time, topic: '搜索热点 · 东方财富', summary: item.raw_content || item.title };
    });
    const seen = new Set(hotspots.map(item => item.url || item.title));
    const news = [...hotspots, ...(marketEditorial.news ?? []).filter(item => !seen.has(item.url || item.title))]
      .sort((a, b) => (b.score ?? 0) - (a.score ?? 0) || String(b.published_at ?? '').localeCompare(String(a.published_at ?? '')))
      .slice(0, 18);
    marketEditorial.news = news;
    document.querySelector('#market-news .news-list').innerHTML = newsItems(news, '暂无实时热点');
  } catch { /* The multi-source news feed already rendered by the overview remains visible. */ }
}

async function loadCommunity(attempt = 0) {
  clearTimeout(communityTimer);
  if (route().page !== 'market') return;
  if (!marketEditorial.ideas?.length) loadCommunitySnapshot();
  try {
    const data = await getJSON('/community', { force: true });
    if (route().page !== 'market') return;
    if (data.ideas?.length) {
      marketEditorial.ideas = data.ideas;
      marketEditorial.community = data.community ?? [];
      marketEditorial.community_snapshot_at = '';
      marketEditorial.community_cached = data.cached ?? false;
    }
    marketEditorial.community_errors = data.errors ?? [];
    marketEditorial.community_updated_at = data.updated_at ?? '';
    const ideas = document.querySelector('#ideas');
    if (ideas) ideas.innerHTML = ideasPanel();
    const trends = document.querySelector('#community-trends');
    if (trends) trends.outerHTML = communityPanel();
    updateIdeasNavigation();
    if (!data.updated_at && !data.errors?.length && attempt < 10) {
      communityTimer = setTimeout(() => loadCommunity(attempt + 1), 2000);
    } else {
      communityTimer = setTimeout(loadCommunity, 300000);
    }
  } catch {
    if (route().page === 'market') {
      communityTimer = attempt < 10
        ? setTimeout(() => loadCommunity(attempt + 1), 2000)
        : setTimeout(loadCommunity, 300000);
    }
  }
}

async function loadCommunitySnapshot() {
  try {
    communitySnapshot ??= fetch('/community-snapshot.json').then(response => {
      if (!response.ok) throw new Error('股吧快照暂不可用');
      return response.json();
    });
    const snapshot = await communitySnapshot;
    if (route().page !== 'market' || marketEditorial.ideas?.length) return;
    marketEditorial.ideas = snapshot.ideas;
    marketEditorial.community_snapshot_at = snapshot.captured_at;
    const ideas = document.querySelector('#ideas');
    if (ideas) ideas.innerHTML = ideasPanel();
    updateIdeasNavigation();
  } catch {
    communitySnapshot = undefined;
  }
}

function marketFAQ() {
  return `<section class="panel market-section market-faq" id="market-faq"><h2 class="section-title">数据口径</h2>
    <details><summary>数据从哪里来？</summary><p>行情由东方财富公开行情接口提供，连接受限时用新浪财经报价和日线补齐；财经新闻来自东方财富。数据会受源站更新节奏和可用性影响。</p></details>
    <details><summary>为什么部分区间指标为空？</summary><p>行情源当前提供实时成交与行业字段；缺少可验证的区间字段时页面留空，个股详情页会从日线计算对应指标。</p></details>
    <details><summary>行业涨跌如何计算？</summary><p>按行情源提供的行业分类，对当前覆盖证券当日涨跌幅等权平均。</p></details></section>`;
}

function peerPanel(stock) {
  const peers = stock.peers ?? [];
  const rows = [stock, ...peers];
  return `<section class="panel research-panel" id="stock-peers"><div class="industry-toolbar"><h2 class="section-title">同行对比 <small>${escapeHTML(stock.industry)} · 东方财富行业分类</small></h2></div>
    <div class="table-scroll"><table class="quote-table"><thead><tr><th scope="col">名称 / 代码</th><th scope="col">最新价（元）</th><th scope="col">近 20 交易日</th><th scope="col">总市值</th><th scope="col">市盈率 TTM</th></tr></thead>
    <tbody>${rows.map(item => `<tr class="${item.code === stock.code ? 'industry-selected' : ''}"><td>${item.code === stock.code ? `<strong>${escapeHTML(item.name)}</strong> <span class="market-stamp">当前</span><span class="ticker">${escapeHTML(item.code)}.${escapeHTML(item.exchange)}</span>` : stockLabel(item)}</td><td>${format(item.price)}</td><td class="${tone(item.return_20d)}">${item.return_20d == null ? '—' : signed(item.return_20d, '%')}</td><td>${inBillions(item.market_cap)}</td><td>${format(item.pe_ttm)}</td></tr>`).join('')}</tbody></table></div>
    <p class="research-copy">价格与估值来自实时报价；区间涨跌以历史日线收盘价计算。</p></section>`;
}

function renderMarketPending(status) {
  let quote = document.querySelector('#market-pending-quote');
  if (!quote) {
    app.innerHTML = `<div class="market-workspace market-terminal"><div class="market-content">
      <div id="market-pending-quote"></div>${disclosurePanel()}
      <section class="panel market-section" id="ideas">${ideasPanel()}</section>
      <div class="market-section">${communityPanel()}</div></div></div>`;
    quote = document.querySelector('#market-pending-quote');
    loadCommunity();
    if (location.hash) scrollToSection(location.hash.slice(1));
  }
  quote.innerHTML = status;
}

async function renderMarket() {
  clearTimeout(breadthRefreshTimer);
  renderMarketPending('<div class="loading-shell"><span class="spinner"></span>正在载入市场行情</div>');
  try {
    const data = await getJSON(`/market/overview?range=${marketRange === '1D' ? '1M' : marketRange}`);
    if (route().page !== 'market') return;
    if (!data.breadth.total) {
      renderMarketPending('<div class="loading-shell"><span class="spinner"></span>正在连接实时行情源…</div>');
      pollMarketSnapshot(0);
      return;
    }
    marketSectors = data.sectors;
    const index = data.indices.find(item => item.id === selectedIndex) ?? data.indices[0];
    if (index) selectedIndex = index.id;
    if (marketRange==='1D' && !index?.intraday?.length && index?.trend?.length) marketRange='1M';
    const stocks = data.sectors.flatMap(sector => sector.stocks);
    marketStocks = new Map(stocks.map(stock => [stock.code, stock]));
    marketEditorial = data.editorial ?? {};
    breadthHistory = data.breadth_history ?? [];
    const sections = [
      ['market-summary', '盘面概览'], ['market-hotlists', '市场异动'], ['market-ranking', '股票筛选'], ['stock-disclosures', '新闻与公告'], ['market-news', '资讯'],
      ['ideas', '社区讨论'], ['community-trends', '社区热度'],
      ['market-heatmap', '行业热力图'], ['market-industries', '行业表现'],
    ];
    const disclosure = document.querySelector('#stock-disclosures');
    app.innerHTML = `<div class="market-workspace market-terminal"><div class="market-content"><header class="market-masthead">
      <div class="market-masthead-top"><h1>A 股市场</h1><div class="market-session"><span class="market-stamp">${escapeHTML(statusText(data.market_status))}</span><span>${escapeHTML(metaText(data))}</span></div></div>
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
      <div class="market-section" id="trend-symbols">${trendSymbols(stocks)}</div>
      <section class="market-section" id="market-hotlists"><h2 class="section-title market-subtitle">市场异动 <small>实时活跃行情</small></h2><div class="hotlist-grid">${hotlistsPanel(stocks)}</div></section>
      <div class="market-section">${collectionsPanel()}</div>
      <section class="panel market-section" id="market-ranking"></section>
      ${disclosurePanel()}
      <div class="market-section">${newsPanel()}</div>
      <section class="panel market-section" id="ideas">${ideasPanel()}</section>
      <div class="market-section">${communityPanel()}</div>
      <section class="panel market-section" id="market-heatmap"></section>
      <section class="panel market-section" id="market-industries"></section>
      ${marketFAQ()}${statusNote()}</div></div>`;
    if (disclosure) document.querySelector('#stock-disclosures').replaceWith(disclosure);
    updateMarketResearch();
    updateIdeasNavigation();
    loadMarketHotspots();
    loadCommunity();
    selectIndexSeries(index);
    drawChart();
    scheduleIndexRefresh();
    if (data.breadth.coverage === 'partial') scheduleBreadthRefresh();
    if (location.hash) scrollToSection(location.hash.slice(1));
    else document.querySelector('.market-sectionbar [data-section]')?.setAttribute('aria-current', 'location');
  } catch (error) {
    if (route().page === 'market') renderMarketPending(errorMarkup(error, 'market'));
  }
}

function scheduleBreadthRefresh(attempt = 0) {
  if (attempt >= 18) return;
  breadthRefreshTimer = setTimeout(async () => {
    if (route().page !== 'market') return;
    try {
      const range = marketRange === '1D' ? '1M' : marketRange;
      const data = await getJSON(`/market/overview?range=${range}`, { force: true });
      const panel = document.querySelector('.breadth-panel');
      if (route().page !== 'market' || !panel) return;
      if (data.breadth.total) panel.outerHTML = marketBreadth(data.breadth, data.above_ma, data.new_extremes);
      if (data.breadth.coverage === 'complete') return;
    } catch {
      // Keep showing the previous coverage while refreshing.
    }
    scheduleBreadthRefresh(attempt + 1);
  }, 10000);
}

function pollMarketSnapshot(attempt) {
  setTimeout(async () => {
    if (route().page !== 'market') return;
    try {
      const path = `/market/overview?range=${marketRange === '1D' ? '1M' : marketRange}`;
      const data = await getJSON(path, { force: true });
      if (data.breadth.total) { await renderMarket(); return; }
      if (attempt >= 12) {
        renderMarketPending(errorMarkup(new Error('实时行情源暂时无响应，请检查网络或点击重试。'), 'market'));
        return;
      }
    } catch (error) {
      if (attempt >= 12) { renderMarketPending(errorMarkup(error, 'market')); return; }
    }
    pollMarketSnapshot(attempt + 1);
  }, 1500);
}
let selectedIndex = '000001.SH';

async function renderStock(code) {
  app.innerHTML = `<div class="loading-shell"><span class="spinner"></span>正在载入股票行情</div>`;
  try {
    const stock = await getJSON(`/stocks/${code}`);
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
      <div id="stock-current-quote"><div class="stock-quote"><span class="stock-price">${format(stock.price)}</span><span class="quote-asof">CNY</span><strong class="stock-change ${tone(stock.change)}">${signed(stock.change)} (${signed(stock.change_percent, '%')})</strong></div>
      <div class="quote-asof">${escapeHTML(metaText(stock))}</div></div>
      ${sectionLinks('个股栏目', [['stock-overview', '行情概览'], ['stock-forecast', '走势预测'], ['stock-analysis', '收盘复盘'], ['stock-comparison', '区间表现'], ['stock-money-flow', '资金流向'], ['stock-peers', '同行对比'], ['stock-disclosures', '公告与披露']])}
      <div class="stock-grid" id="stock-overview"><section class="panel chart-panel"><div id="stock-chart-controls">${chartControls({ stock: true })}</div>${chartMarkup({ stock: true })}</section>
      <section class="panel"><h2 class="section-title">关键指标</h2><div class="metric-list">${metrics.map(([label, value, color = '']) => `<div class="metric-row"><span>${label}</span><strong class="${color}">${value}</strong></div>`).join('')}</div></section></div>
      <section class="panel research-panel" id="stock-forecast"></section>
      <section class="panel comparison-panel" id="stock-comparison"><div class="comparison-head"><h2 class="section-title">区间表现 · 对比沪深300</h2><div class="range-tabs" aria-label="对比区间">${['1M', '3M', '1Y'].map(range => `<button type="button" data-comparison-range="${range}" aria-pressed="${range === currentRange}">${range}</button>`).join('')}</div></div><canvas id="comparison-chart" tabindex="0" aria-label="个股和沪深300的区间收益对比图，使用左右方向键查看数据"></canvas><div id="comparison-summary" class="chart-summary" role="status">正在读取共同交易日</div><p class="research-copy">蓝线为个股，金线为沪深300；以共同首个交易日为 0%，按未复权收盘价计算。成交量图中的金点表示达到可配置的前 20 日均量阈值，悬停或键盘浏览可查看基准和倍率。</p></section>
      <section class="panel money-flow-panel" id="stock-money-flow"><div class="comparison-head"><h2 class="section-title">主力资金净流入</h2><div class="range-tabs" aria-label="资金流向区间">${['1M', '3M', '1Y'].map(range => `<button type="button" data-flow-range="${range}" aria-pressed="${range === currentRange}">${range}</button>`).join('')}</div></div><canvas id="money-flow-chart" tabindex="0" aria-label="每日主力资金净流入柱图，使用左右方向键查看数据"></canvas><div id="money-flow-summary" class="chart-summary" role="status">正在读取资金流向</div><p class="research-copy">金额以亿元显示。主力净流入按大单与超大单买入减卖出；数据由来源统计口径计算，缺失日期留空，不视为零流入。</p></section>
      <section class="panel research-panel" id="stock-analysis"><h2 class="section-title">收盘复盘</h2><div id="stock-analysis-content" class="research-copy">正在整理收盘行情与资讯</div></section>
      ${stockResearch(stock)}${peerPanel(stock)}${disclosurePanel(code)}`;
    loadIntel(code);
    loadStockAnalysis(code);
    mountStockForecast(code);
    mountDemandStock(document.querySelector('#stock-forecast'),code);
    loadStockChart(code);
    loadComparison(code);
    loadMoneyFlow(code);
    if (location.hash) scrollToSection(location.hash.slice(1));
  } catch (error) {
    if (route().page !== 'stock' || route().code !== code) return;
    if (error.status === 404) {
      app.innerHTML = `${header('未找到股票', code)}<section class="panel error-state"><strong>没有找到代码为 ${escapeHTML(code)} 的股票</strong><p>请返回市场或搜索其他 A 股标的。</p><button class="primary-button" type="button" data-nav="/market">返回市场</button> <button type="button" data-search="true">搜索股票</button></section>`;
    } else {
      app.innerHTML = errorMarkup(error, `stock:${code}`);
      const demoLink=document.createElement('a'); demoLink.className='inline-link';
      demoLink.href=`/forecast?case=${encodeURIComponent(code)}`;
      demoLink.textContent='查看历史预测复盘'; app.append(demoLink);
    }
    if (/^[0-9]{6}$/.test(code)) mountDemandStock(app,code);
  }
}

async function loadStockAnalysis(code, date = '') {
  const requestId = ++analysisRequestId;
  const target = document.querySelector('#stock-analysis-content');
  if (!target) return;
  try {
    const query = date ? `?date=${encodeURIComponent(date)}` : '';
    const response = await fetch(`${API}/stocks/${encodeURIComponent(code)}/analysis${query}`);
    const report = await response.json();
    if (!response.ok) throw new Error(report?.error?.message || '研判暂不可用');
    if (requestId !== analysisRequestId || route().page !== 'stock' || route().code !== code || !document.querySelector('#stock-analysis-content')) return;
    const events = (report.events || []).map(event => `<li id="analysis-event-${escapeHTML(event.id)}"><strong>${escapeHTML(event.label)} · ${signed(event.sentiment)}</strong> ${escapeHTML(event.quote)} <span class="quote-asof">${escapeHTML(event.time_precision)}精度 · ${escapeHTML(event.available_at)}</span>${event.url && /^https?:\/\//i.test(event.url) ? ` <a class="inline-link" href="${escapeHTML(event.url)}" target="_blank" rel="noopener">来源</a>` : ''}</li>`).join('');
    const m = report.market || {};
    target.innerHTML = `<label class="analysis-date-label">研判日期 <input type="date" id="analysis-date" value="${escapeHTML(report.date || '')}"></label><p><strong>${escapeHTML(report.date || '日期未知')} · ${escapeHTML(report.headline || '')}</strong></p><p>文本情绪指数 ${signed(report.score)} · 个股涨跌 ${signed(m.stock_return_pct, '%')} · 相对沪深300 ${signed(m.excess_pct, ' 个百分点')} · 成交量 ${m.volume_multiple == null ? '未覆盖' : `${format(m.volume_multiple)} 倍`}</p>${events ? `<ol>${events}</ol>` : '<p>没有可计分的已归属事件。缺少文本不按中性计分。</p>'}<p class="research-copy">${escapeHTML(report.caveat || '')}</p><div class="analysis-actions"><button type="button" id="analysis-graph-button">查看 30 分钟事件图谱</button><button type="button" id="analysis-debate-button">查看多空观点</button></div><div id="analysis-graph" data-date="${escapeHTML(report.date || '')}"></div><div id="analysis-debate" data-date="${escapeHTML(report.date || '')}"></div><div id="analysis-evidence"></div>`;
    const summary = document.createElement('p');
    summary.textContent = report.report?.summary || '';
    const marketDetails = document.createElement('p');
    marketDetails.textContent = `正向 ${report.positive_count || 0} 条 · 负向 ${report.negative_count || 0} 条 · 中性 ${report.neutral_count || 0} 条 · 沪深300涨跌 ${signed(m.benchmark_return_pct, '%')} · 资金净流入 ${m.main_net_yi == null ? '未覆盖' : signed(m.main_net_yi, ' 亿元')}`;
    const provenance = document.createElement('p');
    provenance.className = 'research-copy';
    provenance.textContent = Object.entries(report.sources || {}).map(([key, item]) => `${key} · ${item.source || '未知来源'} · ${item.status || '未覆盖'} · ${item.fetched_at || '未采集'}`).join('；');
    const sources = document.createElement('details');
    sources.innerHTML = '<summary>数据来源</summary>';
    sources.append(provenance);
    target.append(sources);
    target.prepend(marketDetails);
    target.prepend(summary);
    const warnings = document.createElement('p');
    warnings.className = 'research-copy';
    warnings.textContent = (report.warnings || []).filter(Boolean).join(' · ');
    document.querySelector('#analysis-graph-button').before(warnings);
    const review = report.candidates || [];
    if (review.length) {
      const details = document.createElement('details');
      const heading = document.createElement('summary');
      heading.textContent = `盘后消息与待核验文本（${review.length}）`;
      const list = document.createElement('ol');
      review.forEach(item => {
        const entry = document.createElement('li');
        entry.textContent = `${item.title || item.reason} · ${item.reason || '待核验'} · ${item.source || ''}`;
        list.append(entry);
      });
      details.append(heading, list);
      document.querySelector('#analysis-evidence').before(details);
    }
    const evidenceTarget = document.querySelector('#analysis-evidence');
    (report.events || []).forEach((item, index) => {
      const entry = target.querySelectorAll('ol:first-of-type li')[index];
      if (!entry) return;
      entry.id = `analysis-event-${item.ref || item.id}`;
      const button = document.createElement('button');
      button.className = 'inline-link';
      button.type = 'button';
      button.textContent = `版本详情 · ${item.body_kind} · 权重 ${format(item.weight)} · ${item.sources?.length || 1} 个来源`;
      entry.append(' ', button);
      button.onclick = async () => {
        try {
          const response = await fetch(`${API}/analysis/${encodeURIComponent(report.id)}/evidence/${encodeURIComponent(item.ref || item.id)}`);
          const detail = await response.json();
          if (!response.ok) throw new Error(detail?.error?.message || '证据版本暂不可用');
          if (requestId !== analysisRequestId || route().code !== code || !evidenceTarget.isConnected) return;
          const version = detail.version || {};
          evidenceTarget.textContent = `${version.source || ''} · ${version.seen_at || ''} · ${version.title || ''} · ${version.clean_content || ''}`;
        } catch (error) {
          evidenceTarget.textContent = error.message;
        }
      };
    });
    document.querySelector('#analysis-date').onchange = event => loadStockAnalysis(code, event.target.value);
    document.querySelector('#analysis-graph-button').onclick = () => loadAnalysisGraph(code, report.date);
    document.querySelector('#analysis-debate-button').onclick = () => loadAnalysisDebate(code, report.date);
  } catch (error) {
    if (requestId !== analysisRequestId || route().page !== 'stock' || route().code !== code) return;
    target.textContent = `综合研判暂不可用。${error.message}`;
    if (String(error.message).includes('没有已冻结或已重建的分析报告')) {
      target.textContent = '暂无当日复盘。';
      const rebuild = document.createElement('button');
      rebuild.className = 'inline-link';
      rebuild.type = 'button';
      rebuild.textContent = '生成收盘复盘';
      const status = document.createElement('span');
      rebuild.onclick = async () => {
        rebuild.disabled = true;
        status.textContent = ' 正在整理行情与资讯';
        try {
          const suffix = date ? `?date=${encodeURIComponent(date)}` : '';
          const submitted = await fetch(`${API}/stocks/${encodeURIComponent(code)}/analysis/rebuild${suffix}`, { method: 'POST' });
          const created = await submitted.json();
          if (!submitted.ok) throw new Error(created?.error?.message || '无法提交研判任务');
          for (let attempt = 0; attempt < 40; attempt += 1) {
            if (route().page !== 'stock' || route().code !== code) return;
            const checked = await fetch(`${API}/analysis/jobs/${encodeURIComponent(created.job_id)}`);
            const job = await checked.json();
            if (!checked.ok) throw new Error(job?.error?.message || '研判任务状态暂不可用');
            if (job.status === 'completed' && job.report_id) {
              loadStockAnalysis(code, job.session || date);
              return;
            }
            if (job.status === 'failed') throw new Error(job.error || '研判任务失败');
            status.textContent = ` 已提交 · ${job.status || '处理中'}`;
            await new Promise(resolve => setTimeout(resolve, 1500));
          }
          throw new Error('更新仍在进行，请稍后重新加载报告');
        } catch (failure) {
          status.textContent = ` ${failure.message}`;
          rebuild.disabled = false;
        }
      };
      target.append(rebuild, status);
    }
  }
}

async function loadAnalysisGraph(code, date) {
  const target = document.querySelector('#analysis-graph');
  if (!target) return;
  target.textContent = '正在读取分钟行情并构建事件窗口';
  try {
    const response = await fetch(`${API}/stocks/${encodeURIComponent(code)}/analysis/${encodeURIComponent(date)}/graph`);
    const graph = await response.json();
    if (!response.ok) throw new Error(graph?.error?.message || '图谱不可用');
    if (route().code !== code || !document.querySelector('#analysis-graph') || document.querySelector('#analysis-graph').dataset.date !== date) return;
    const nodes = graph.nodes || [];
    const byId = Object.fromEntries(nodes.map((node, index) => [node.id, index]));
    const width = Math.max(420, nodes.length * 150);
    const links = (graph.edges || []).map(edge => {
      const a = byId[edge.from], b = byId[edge.to];
      return a == null || b == null ? '' : `<path d="M ${a * 150 + 90} 48 L ${b * 150 + 20} 48" fill="none" stroke="#667085" stroke-width="2"/><text x="${(a + b) * 75 + 55}" y="35" class="analysis-edge">${escapeHTML(edge.relation)}</text>`;
    }).join('');
    const shapes = nodes.map((node, index) => `<a href="#analysis-event-${encodeURIComponent(node.evidence_id || '').replace(/%/g, '')}"><rect x="${index * 150 + 8}" y="52" width="132" height="64" rx="9" fill="#1c1c1f" stroke="#3a3a42"/><text x="${index * 150 + 16}" y="76" class="analysis-node-title">${escapeHTML(node.type)}</text><text x="${index * 150 + 16}" y="99" class="analysis-node-label">${escapeHTML(String(node.label || '').slice(0, 18))}</text></a>`).join('');
    const windows = (graph.windows || []).map(item => `<li>${escapeHTML(item.status || 'complete')} · ${escapeHTML(item.reason || `${item.start || ''} ${item.return_pct == null ? '' : signed(item.return_pct, '%')}`)}</li>`).join('');
    target.innerHTML = `<svg class="analysis-graph" viewBox="0 0 ${width} 132" role="img" aria-label="事件时间关联图">${links}${shapes}</svg><ul>${windows}</ul><p class="research-copy">${escapeHTML(graph.caveat || '')} · 来源 ${escapeHTML(graph.source || '未知')} · 同频基准 ${graph.benchmark_source ? '可用' : '缺失'}</p>`;
  } catch (error) { target.textContent = `分钟事件图谱暂不可用。${error.message}`; }
}

async function loadAnalysisDebate(code, date) {
  const target = document.querySelector('#analysis-debate');
  if (!target) return;
  target.textContent = '正在整理双方证据';
  try {
    const response = await fetch(`${API}/stocks/${encodeURIComponent(code)}/analysis/${encodeURIComponent(date)}/debate`, { method: 'POST' });
    const debate = await response.json();
    if (!response.ok) throw new Error(debate?.error?.message || '辩论不可用');
    if (route().code !== code || !document.querySelector('#analysis-debate') || document.querySelector('#analysis-debate').dataset.date !== date) return;
    const arguments_ = debate.rounds?.[0]?.arguments || [];
    target.innerHTML = `${arguments_.map(item => `<article class="analysis-argument"><strong>${escapeHTML(item.role)}</strong><p>${escapeHTML(item.claim)}</p><p>反证 ${escapeHTML(item.counterevidence)}</p><p>可证伪条件 ${escapeHTML(item.falsifiable_condition)}</p><small>引用 ${item.evidence_ids.map(escapeHTML).join(', ') || '无'}</small></article>`).join('')}<p>裁判共识 ${escapeHTML(debate.judge?.consensus || '')}</p><p>待验证 ${(debate.judge?.unresolved || []).map(escapeHTML).join('；')}</p>`;
  } catch (error) { target.textContent = `多空分析暂不可用。${error.message}`; }
}

async function loadStockChart(code) {
  const requestId = ++chartRequestId;
  const summary = document.querySelector('#chart-summary');
  if (!summary) return;
  summary.textContent = '正在读取历史行情';
  chartData = [];
  try {
    const query = stockInterval === '1d' ? `interval=1d&range=${currentRange}` : `interval=5m${stockTradeDate ? `&trade_date=${stockTradeDate}` : ''}`;
    const response = await getJSON(`/stocks/${code}/bars?${query}`, { force: true });
    if (requestId !== chartRequestId || route().page !== 'stock' || route().code !== code) return;
    stockChartMeta = response;
    stockTradeDate = response.trade_date || '';
    chartData = response.data || [];
    document.querySelector('#stock-chart-controls').innerHTML = chartControls({ stock: true });
    const incomplete = response.data_status !== 'ok' ? ` · ${response.reason || response.data_status}` : '';
    const limitNote = stockInterval === '1d' && response.limit_status !== 'ok'
      ? ` · 涨跌停价${response.limit_reason || response.limit_status}` : '';
    summary.textContent = `${stockInterval === '5m' ? stockTradeDate : currentRange} · ${response.source || '行情源'} · 行情 ${response.as_of || '时间未知'} · 取数 ${response.fetched_at || '时间未知'} · ${statusText(response.market_status)} · 数据 ${response.data_status || 'unknown'}${incomplete}${limitNote}`;
    if (!chartData.length) summary.textContent += '。该来源没有该日行情覆盖，不能据此判断停牌。';
    drawChart({ stock: true });
  } catch (error) {
    if (requestId !== chartRequestId || route().page !== 'stock' || route().code !== code) return;
    summary.innerHTML = `${escapeHTML(error.message)} <button type="button" class="table-action" data-retry-chart="true">重试</button>`;
  }
}

async function loadComparison(code) {
  const summary = document.querySelector('#comparison-summary');
  if (!summary) return;
  const requestId = ++comparisonRequestId;
  summary.textContent = '正在读取共同交易日';
  try {
    const result = await getJSON(`/stocks/${code}/comparison?range=${currentRange}`, { force: true });
    if (requestId !== comparisonRequestId || route().page !== 'stock' || route().code !== code) return;
    comparisonData = result;
    comparisonCursor = -1;
    document.querySelectorAll('[data-comparison-range]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.comparisonRange === currentRange)));
    drawComparison();
  } catch (error) {
    if (requestId === comparisonRequestId && route().page === 'stock' && route().code === code)
      summary.innerHTML = `${escapeHTML(error.message)} <button type="button" class="table-action" data-retry-comparison="true">重试</button>`;
  }
}

async function loadMoneyFlow(code) {
  const summary = document.querySelector('#money-flow-summary');
  if (!summary) return;
  const requestId = ++moneyFlowRequestId;
  summary.textContent = '正在读取资金流向';
  try {
    const result = await getJSON(`/stocks/${code}/money-flow?range=${currentRange}`, { force: true });
    if (requestId !== moneyFlowRequestId || route().page !== 'stock' || route().code !== code) return;
    moneyFlowData = result;
    moneyFlowCursor = -1;
    document.querySelectorAll('[data-flow-range]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.flowRange === currentRange)));
    drawMoneyFlow();
  } catch (error) {
    if (requestId === moneyFlowRequestId && route().page === 'stock' && route().code === code)
      summary.innerHTML = `${escapeHTML(error.message)} <button type="button" class="table-action" data-retry-flow="true">重试</button>`;
  }
}

function drawMoneyFlow() {
  const canvas = document.querySelector('#money-flow-chart');
  const summary = document.querySelector('#money-flow-summary');
  if (!canvas || !summary) return;
  const rows = moneyFlowData?.data || [];
  const box = canvas.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.floor(box.width * dpr)); canvas.height = Math.max(1, Math.floor(box.height * dpr));
  const ctx = canvas.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = box.width, height = box.height, left = 50, right = width - 12, top = 15, bottom = height - 26;
  ctx.clearRect(0, 0, width, height);
  const values = rows.map(row => row.main_net_amount).filter(value => value != null).map(value => value / 1e8);
  if (!values.length) { summary.textContent = `该数据源没有可用的历史资金流覆盖 · ${moneyFlowData?.source || ''} · ${moneyFlowData?.reason || ''}`; return; }
  const limit = Math.max(...values.map(Math.abs), .01), mid = top + (bottom - top) / 2;
  const x = index => left + (index + .5) * (right - left) / rows.length;
  const step = (right - left) / rows.length;
  ctx.font = '11px system-ui'; ctx.fillStyle = '#8e8e93'; ctx.strokeStyle = '#303640';
  ctx.beginPath(); ctx.moveTo(left, mid); ctx.lineTo(right, mid); ctx.stroke();
  ctx.fillText(`+${limit.toFixed(1)} 亿`, 2, top + 4); ctx.fillText(`−${limit.toFixed(1)} 亿`, 2, bottom);
  rows.forEach((row, index) => {
    if (row.main_net_amount == null) return;
    const value = row.main_net_amount / 1e8, barHeight = Math.abs(value) / limit * (bottom - top) / 2;
    ctx.fillStyle = value >= 0 ? '#f05252' : '#24b47e';
    ctx.fillRect(x(index) - Math.max(1, step * .32), value >= 0 ? mid - barHeight : mid,
      Math.max(1, step * .64), Math.max(1, barHeight));
  });
  for (const index of [0, Math.floor((rows.length - 1) / 2), rows.length - 1]) {
    ctx.fillStyle = '#8e8e93'; ctx.fillText(rows[index].trade_date.slice(4, 6) + '-' + rows[index].trade_date.slice(6, 8),
      Math.max(left, Math.min(right - 35, x(index) - 18)), height - 5);
  }
  if (moneyFlowCursor >= 0 && moneyFlowCursor < rows.length) {
    const row = rows[moneyFlowCursor], pointerX = x(moneyFlowCursor);
    ctx.strokeStyle = '#9b9ba2'; ctx.setLineDash([3, 4]); ctx.beginPath(); ctx.moveTo(pointerX, top); ctx.lineTo(pointerX, bottom); ctx.stroke(); ctx.setLineDash([]);
    summary.textContent = row.main_net_amount == null
      ? `${row.trade_date} · 来源无该日数据（空值不代表零流入）`
      : `${row.trade_date} · 主力净流入 ${signed(row.main_net_amount / 1e8, ' 亿元')} · ${row.source} · ${moneyFlowData.definition}`;
  } else {
    const last = [...rows].reverse().find(row => row.main_net_amount != null);
    summary.textContent = `${moneyFlowData.range} · ${moneyFlowData.source} · ${moneyFlowData.data_status} · 最新覆盖 ${last?.trade_date || '无'}${moneyFlowData.reason ? ` · ${moneyFlowData.reason}` : ''}`;
  }
  canvas.onpointermove = event => {
    const pointer = event.clientX - canvas.getBoundingClientRect().left;
    moneyFlowCursor = Math.max(0, Math.min(rows.length - 1, Math.floor((pointer - left) / step)));
    drawMoneyFlow();
  };
  canvas.onpointerleave = () => { moneyFlowCursor = -1; drawMoneyFlow(); };
  canvas.onkeydown = event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault(); moneyFlowCursor = moneyFlowCursor < 0 ? rows.length - 1 : Math.max(0, Math.min(rows.length - 1, moneyFlowCursor + (event.key === 'ArrowRight' ? 1 : -1))); drawMoneyFlow();
  };
}

function drawComparison() {
  const canvas = document.querySelector('#comparison-chart');
  const summary = document.querySelector('#comparison-summary');
  if (!canvas || !summary) return;
  const rows = comparisonData?.data || [];
  const box = canvas.getBoundingClientRect();
  const dpr = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.floor(box.width * dpr)); canvas.height = Math.max(1, Math.floor(box.height * dpr));
  const ctx = canvas.getContext('2d'); ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  const width = box.width, height = box.height, left = 48, right = width - 55, top = 16, bottom = height - 27;
  ctx.clearRect(0, 0, width, height);
  if (!rows.length) { summary.textContent = `没有可对齐的共同交易日 · ${comparisonData?.data_status || '暂无数据'}`; return; }
  const values = rows.flatMap(row => [row.stock_return, row.benchmark_return]);
  let min = Math.min(0, ...values), max = Math.max(0, ...values);
  const pad = (max - min) * .1 || 1; min -= pad; max += pad;
  const x = index => left + index * (right - left) / Math.max(1, rows.length - 1);
  const y = value => bottom - (value - min) / (max - min) * (bottom - top);
  ctx.font = '11px system-ui'; ctx.fillStyle = '#8e8e93'; ctx.strokeStyle = '#29303a';
  for (let i = 0; i <= 4; i++) {
    const value = min + (max - min) * i / 4, py = y(value);
    ctx.beginPath(); ctx.moveTo(left, py); ctx.lineTo(right, py); ctx.stroke();
    ctx.fillText(`${value.toFixed(1)}%`, 2, py + 4);
  }
  for (const [key, color] of [['stock_return', '#52b7ff'], ['benchmark_return', '#f0b45c']]) {
    ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 1.8;
    rows.forEach((row, index) => index ? ctx.lineTo(x(index), y(row[key])) : ctx.moveTo(x(index), y(row[key])));
    ctx.stroke();
  }
  ctx.fillStyle = '#52b7ff'; ctx.fillText('个股', right - 56, 12);
  ctx.fillStyle = '#f0b45c'; ctx.fillText('沪深300', right - 24, 12);
  for (const index of [0, Math.floor((rows.length - 1) / 2), rows.length - 1]) {
    ctx.fillStyle = '#8e8e93'; ctx.fillText(rows[index].trade_date.slice(5), Math.max(left, Math.min(right - 34, x(index) - 16)), height - 5);
  }
  if (comparisonCursor >= 0 && comparisonCursor < rows.length) {
    const row = rows[comparisonCursor];
    ctx.strokeStyle = '#9b9ba2'; ctx.setLineDash([3, 4]); ctx.beginPath(); ctx.moveTo(x(comparisonCursor), top); ctx.lineTo(x(comparisonCursor), bottom); ctx.stroke(); ctx.setLineDash([]);
    summary.textContent = `${row.trade_date} · 个股 ${signed(row.stock_return, '%')} · 沪深300 ${signed(row.benchmark_return, '%')}`;
  } else {
    summary.textContent = `共同首日 ${comparisonData.start_date} · ${rows.length} 个交易日 · 未复权收盘价 · 来源：${comparisonData.source.stock} / ${comparisonData.source.benchmark}`;
  }
  canvas.onpointermove = event => {
    const pointer = event.clientX - canvas.getBoundingClientRect().left;
    comparisonCursor = rows.reduce((best, _, index) => Math.abs(x(index) - pointer) < Math.abs(x(best) - pointer) ? index : best, 0);
    drawComparison();
  };
  canvas.onpointerleave = () => { comparisonCursor = -1; drawComparison(); };
  canvas.onkeydown = event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    event.preventDefault(); comparisonCursor = comparisonCursor < 0 ? rows.length - 1 : Math.max(0, Math.min(rows.length - 1, comparisonCursor + (event.key === 'ArrowRight' ? 1 : -1))); drawComparison();
  };
}

async function refreshStockQuote(code) {
  const requestId = ++quoteRequestId;
  try {
    const stock = await getJSON(`/stocks/${code}`, { force: true });
    if (requestId !== quoteRequestId || route().page !== 'stock' || route().code !== code) return;
    const target = document.querySelector('#stock-current-quote');
    if (!target) return;
    target.innerHTML = `<div class="stock-quote"><span class="stock-price">${format(stock.price)}</span><span class="quote-asof">CNY</span><strong class="stock-change ${tone(stock.change)}">${signed(stock.change)} (${signed(stock.change_percent, '%')})</strong></div><div class="quote-asof">${escapeHTML(metaText(stock))}</div>`;
  } catch { /* Keep the last displayed quote while the chart reports its own status. */ }
}

async function renderWatchlist() {
  const codes = watchCodes();
  const sortOptions = [['change_percent', '涨跌幅'], ['name', '名称'], ['price', '现价']];
  const toolbar = `<div class="watch-toolbar"><select id="watch-sort" aria-label="自选排序">${sortOptions.map(([key, label]) => `<option value="${key}" ${sortKey === key ? 'selected' : ''}>按${label}排序</option>`).join('')}</select><button class="primary-button" type="button" data-search="true">＋ 添加股票</button></div>`;
  app.innerHTML = `${header('我的自选', `${codes.length} 只股票`, toolbar)}
    <p id="watch-polling-status" class="research-copy" role="status"></p>
    <div id="watch-quotes"><div class="loading-shell"><span class="spinner"></span>正在读取自选行情</div></div>`;
  const quotes = document.querySelector('#watch-quotes');
  updateWatchPollingStatus();
  const results = await Promise.allSettled(codes.map(code => getJSON(`/stocks/${code}`)));
  if (!quotes.isConnected) return;
  const rows = results.map((result, index) => result.status === 'fulfilled'
    ? result.value
    : { code: codes[index], name: codes[index], exchange: '' });
  const unavailable = results.some(result => result.status === 'rejected');
  const field = sortKey === 'name' ? 'name' : sortKey;
  rows.sort((a, b) => sortDirection * (field === 'name' ? a.name.localeCompare(b.name, 'zh-CN') : (a[field] ?? -Infinity) - (b[field] ?? -Infinity)));
  quotes.innerHTML = rows.length ? quoteTable(rows, { manage: true }) : `<section class="panel empty-state"><strong>暂无自选股票</strong><p>搜索并添加感兴趣的股票，报价会在这里持续跟踪。</p><button class="primary-button" type="button" data-search="true">搜索股票</button></section>`;
  if (unavailable) {
    quotes.insertAdjacentHTML('beforeend', '<div class="notice">部分自选行情暂不可用。<button type="button" data-retry="watchlist">重试行情</button></div>');
  }
}

async function render() {
  const target = route();
  Desk.reset();
  document.body.classList.toggle('workspace',['strategy','paper','risks'].includes(target.page));
  const page=target.page==='stock'?'market':target.page;
  document.body.dataset.page=target.page;
  for(const link of document.querySelectorAll('[data-route]')){
    const active=link.dataset.route===page;
    link.classList.toggle('active',active);
    if(active){
      link.setAttribute('aria-current','page');
      document.title=(target.code?target.code+' 个股行情':link.textContent)+' · MarketLens 观市';
    }else link.removeAttribute('aria-current');
  }
  if (target.page === 'market') return renderMarket();
  if (target.page === 'stock') return renderStock(target.code);
  if (target.page === 'watchlist') return renderWatchlist();
  if (target.page === 'forecast') return renderForecastHome(app);
  if (target.page === 'paper') return renderPaper(app);
  if (target.page === 'risks') return renderRisks(app);
  if (target.page === 'strategy') return renderStrategy(app);
  app.innerHTML = `${header('页面不存在')}<section class="panel error-state"><strong>这个地址无法打开</strong><p>股票代码应为六位数字，或返回市场查看行情。</p><button class="primary-button" type="button" data-nav="/market">返回市场</button></section>`;
}

// Quotes can arrive while index history is still unavailable.
function priceDistribution() {
  const values=Array.from(marketStocks.values(),s=>s.change_percent).filter(Number.isFinite);
  if(!values.length)return '';
  const bins=[0,0,0,0,0,0,0,0,0,0,0];
  const ranges=['平盘','0–1%','1–2%','2–3%','3–4%','超 4%'];
  for(const v of values){
    const band=Math.min(5,Math.ceil(Math.abs(v)));
    bins[5+Math.sign(v)*band]++;
  }
  const max=Math.max(...bins);
  return `<div class="distribution">
    <div class="market-section-head"><h3>个股涨跌分布</h3><small>当日 · ${values.length} 只股票</small></div>
    <div class="dist-plot">${bins.map((n,i)=>{
      const distance=Math.abs(i-5);
      const label=ranges[distance];
      const direction=i<5?'下跌':i>5?'上涨':'';
      return `<div class="${tone(i-5)}" aria-label="${direction}${label}，${n} 只">
        <b>${n}</b><i style="height:${n/max*75}%"></i><span>${label}</span></div>`;
    }).join('')}</div>
    <div class="dist-axis"><span class="down">下跌</span><span class="up">上涨</span></div>
  </div>`;
}

function drawChart({ stock = false } = {}) {
  const canvas = document.querySelector('#price-chart');
  if (!canvas) return;
  const summary = document.querySelector('#chart-summary');
  const tooltip = document.querySelector('#chart-tooltip');
  const allData = chartData || [];
  const visibleCount = Math.max(20, Math.ceil(allData.length / chartZoom));
  const endIndex = Math.max(visibleCount, allData.length - chartOffset);
  const data = allData.slice(Math.max(0, endIndex - visibleCount), endIndex);
  if (tooltip) tooltip.hidden = true;
  const emptyLabel = canvas.parentElement.querySelector('.chart-empty');
  emptyLabel.hidden = data.length > 0;
  canvas.hidden=!data.length;
  if(!stock)emptyLabel.innerHTML=data.length?'':priceDistribution()||'当前时段暂无行情';
  if (!data.length) {
    canvas.getContext('2d').clearRect(0, 0, canvas.width, canvas.height);
    if(!stock){
      summary.innerHTML='当前指数暂无数据，可切换周期或 <button class="table-action" data-retry-chart="true">重新加载</button>';
      return;
    }
    summary.textContent = `该区间暂无行情 · ${stockChartMeta.source || '行情源'} · ${stockChartMeta.reason || '该来源无覆盖，无法据此判断停牌'}`;
    return;
  }
  const ctx = canvas.getContext('2d');
  const box = canvas.getBoundingClientRect();
  const scale = window.devicePixelRatio || 1;
  canvas.width = Math.max(1, Math.floor(box.width * scale));
  canvas.height = Math.max(1, Math.floor(box.height * scale));
  ctx.scale(scale, scale);
  const width = box.width, height = box.height;
  const intraday = stock ? stockInterval === '5m' : Boolean(data[0].timestamp);
  const timeOf = point => point.bar_end || point.timestamp;
  const afternoon = intraday ? data.findIndex(point => timeOf(point).slice(11, 16) >= '13:00') : -1;
  const gap = afternoon > 0 ? 3 : 0;
  const right = width - (width < 430 ? 62 : 76), top = 14, bottom = height - 23;
  const priceBottom = stock ? height * (showMacd ? .55 : .76) : bottom;
  const volumeTop = stock ? height * .62 : bottom;
  const volumeBottom = stock ? height * .75 : bottom;
  const macdTop = stock ? height * .82 : bottom;
  const macdBottom = stock ? height * .95 : bottom;
  const closes = data.map(item => item.close);
  let low = Math.min(...data.map(item => stock && chartMode === 'candle' ? item.low : item.close));
  let high = Math.max(...data.map(item => stock && chartMode === 'candle' ? item.high : item.close));
  const margin = (high - low) * .08 || Math.max(high * .005, .1);
  low -= margin; high += margin;
  const x = i => 7 + (i + (afternoon > 0 && i >= afternoon ? gap : 0)) * (right - 14) / Math.max(1, data.length - 1 + gap);
  const y = value => priceBottom - (value - low) / (high - low) * (priceBottom - top);
  const latest = data.at(-1);
  const rising = latest.close >= (intraday ? chartReference ?? closes[0] : closes[0]);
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
  if (stock && showMovingAverages && chartMode === 'candle') {
    for (const [key, color] of [['ma5', '#f0b45c'], ['ma10', '#72b7ff'], ['ma20', '#d78cff']]) {
      ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 1.15;
      let started = false;
      data.forEach((item, index) => {
        if (item[key] == null) { started = false; return; }
        if (!started) { ctx.moveTo(x(index), y(item[key])); started = true; }
        else ctx.lineTo(x(index), y(item[key]));
      });
      ctx.stroke();
    }
  }
  if (intraday) {
    const times = width < 450 ? ['09:30', '13:00', '15:00']
      : ['09:30', '10:00', '10:30', '11:00', '13:00', '13:30', '14:00', '14:30', '15:00'];
    const marks = width < 650 && width >= 450 ? times.filter((_, index) => index % 2 === 0) : times;
    for (const time of marks) {
      const index = data.findIndex(point => timeOf(point).slice(11, 16) === time);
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
  if (stock && chartMode === 'line') {
    const maxVolume = Math.max(...data.map(item => item.volume || 0), 1);
    ctx.fillStyle = '#8e8e93'; ctx.font = '10px system-ui'; ctx.fillText('成交量', 2, volumeTop - 3);
    data.forEach((item, index) => {
      const height = (item.volume || 0) / maxVolume * (volumeBottom - volumeTop - 5);
      ctx.fillStyle = item.close >= item.open ? '#f05252' : '#24b47e';
      ctx.globalAlpha = .62;
      ctx.fillRect(x(index) - Math.max(1, right / data.length * .25), volumeBottom - height,
        Math.max(1, right / data.length * .5), height);
      if (item.volume_spike) {
        ctx.fillStyle = '#f0b45c'; ctx.beginPath(); ctx.arc(x(index), Math.max(volumeTop + 4, volumeBottom - height - 5), 3, 0, 2 * Math.PI); ctx.fill();
      }
    });
    ctx.globalAlpha = 1;
  }
  if (stock && chartMode === 'candle') {
    const maxVolume = Math.max(...data.map(item => item.volume || 0), 1);
    ctx.fillStyle = '#8e8e93'; ctx.font = '10px system-ui';
    ctx.fillText('成交量', 2, volumeTop - 3);
    data.forEach((item, i) => {
      const positive = item.close >= item.open;
      ctx.strokeStyle = ctx.fillStyle = positive ? '#f05252' : '#24b47e';
      ctx.beginPath(); ctx.moveTo(x(i), y(item.high)); ctx.lineTo(x(i), y(item.low)); ctx.stroke();
      const candleWidth = Math.max(1.2, Math.min(9, right / data.length * .56));
      const topBody = Math.min(y(item.open), y(item.close));
      ctx.fillRect(x(i) - candleWidth / 2, topBody, candleWidth, Math.max(1, Math.abs(y(item.open) - y(item.close))));
      const barHeight = (item.volume / maxVolume) * (volumeBottom - volumeTop - 5);
      ctx.globalAlpha = .62; ctx.fillRect(x(i) - candleWidth / 2, volumeBottom - barHeight, candleWidth, barHeight); ctx.globalAlpha = 1;
      if (item.volume_spike) {
        ctx.fillStyle = '#f0b45c'; ctx.beginPath(); ctx.arc(x(i), Math.max(volumeTop + 4, volumeBottom - barHeight - 5), 3, 0, 2 * Math.PI); ctx.fill();
      }
      if (item.price_limit?.upper_touched || item.price_limit?.lower_touched) {
        ctx.font = '10px system-ui';
        const markers = [item.price_limit.upper_touched ? ['涨', '#f05252', item.high, -9] : null,
          item.price_limit.lower_touched ? ['跌', '#24b47e', item.low, 13] : null].filter(Boolean);
        for (const [label, color, price, offset] of markers) {
          ctx.fillStyle = color; ctx.fillText(label, x(i) - 4, Math.max(top + 8, Math.min(priceBottom - 2, y(price) + offset)));
        }
      }
    });
    if (showMacd) {
      const valid = data.filter(item => item.macd_hist != null);
      if (valid.length) {
        const bound = Math.max(...valid.map(item => Math.abs(item.macd_hist)), .0001);
        const mid = (macdTop + macdBottom) / 2;
        ctx.strokeStyle = '#343a45'; ctx.beginPath(); ctx.moveTo(0, mid); ctx.lineTo(right, mid); ctx.stroke();
        ctx.fillStyle = '#8e8e93'; ctx.fillText('MACD(12,26,9) · 柱值 ×2', 2, macdTop - 3);
        data.forEach((item, index) => {
          if (item.macd_hist == null) return;
          const h = item.macd_hist / bound * (macdBottom - macdTop) * .43;
          ctx.fillStyle = h >= 0 ? '#f05252' : '#24b47e';
          ctx.fillRect(x(index) - Math.max(1, right / data.length * .25), h >= 0 ? mid - h : mid, Math.max(1, right / data.length * .5), Math.max(1, Math.abs(h)));
        });
        for (const [key, color] of [['dif', '#f0b45c'], ['dea', '#72b7ff']]) {
          ctx.beginPath(); ctx.strokeStyle = color; ctx.lineWidth = 1;
          let started = false;
          data.forEach((item, index) => {
            if (item[key] == null) { started = false; return; }
            const py = mid - item[key] / bound * (macdBottom - macdTop) * .42;
            if (!started) { ctx.moveTo(x(index), py); started = true; } else ctx.lineTo(x(index), py);
          });
          ctx.stroke();
        }
      }
    }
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
    const pointTime = intraday ? `${timeOf(point).slice(0, 16).replace('T', ' ')} UTC+8` : (point.date || point.trade_date);
    const change = intraday && chartReference > 0 ? signed((point.close / chartReference - 1) * 100, '%') : '';
    const spike = point.volume_spike;
    const limit = point.price_limit;
    const limitNote = limit ? ` · ${limit.upper_touched ? `触及涨停 ${limit.up_limit}${limit.close_at_upper ? '（收于涨停）' : ''}` : ''}${limit.lower_touched ? `触及跌停 ${limit.down_limit}${limit.close_at_lower ? '（收于跌停）' : ''}` : ''}` : '';
    summary.textContent = stock ? `${pointTime} · 开 ${format(point.open)}　高 ${format(point.high)}　低 ${format(point.low)}　收 ${format(point.close)}　量 ${format(point.volume / 10000, 0)} 万股 · MA5 ${format(point.ma5)} MA10 ${format(point.ma10)} MA20 ${format(point.ma20)} · DIF ${format(point.dif)} DEA ${format(point.dea)} MACD ${format(point.macd_hist)}${spike ? ` · 异常放量 ${format(spike.ratio)}×（前 20 日均量 ${format(spike.baseline_volume / 10000, 0)} 万股，阈值 ${format(spike.threshold)}×）` : ''}${limitNote}${!limit && stockInterval === '1d' ? ' · 涨跌停价未覆盖' : ''}${point.is_closed === false ? ' · 未闭合' : ''}` : `${pointTime} · ${format(point.close)} 点${change ? ` · 较昨收 ${change}` : ''}`;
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
      ? `${stock ? stockTradeDate : last.timestamp.slice(0, 10)} · 北京时间 UTC+8 · 5 分钟采样 · 午间休市 11:30–13:00`
      : `${stock ? (last.trade_date || last.date) : first.date} 至 ${stock ? (last.trade_date || last.date) : last.date} · 最新 ${format(last.close)}${stock ? ' 元' : ' 点'} · ${data.length}${stockInterval === '5m' ? ' 根 5 分钟 K' : ' 个交易日'} · ${stockChartMeta.source || '行情源'} · 行情 ${stockChartMeta.as_of || '时间未知'} · ${statusText(stockChartMeta.market_status)}${stockChartMeta.data_status && stockChartMeta.data_status !== 'ok' ? ` · ${stockChartMeta.reason || stockChartMeta.data_status}` : ''}`;
  }
  canvas.onpointermove = event => {
    const bounds = canvas.getBoundingClientRect();
    const pointer = event.clientX - bounds.left;
    if (chartDrag && stock) {
      const delta = event.clientX - chartDrag.x;
      if (Math.abs(delta) >= 2) {
        const step = Math.round(delta * Math.max(1, visibleCount) / Math.max(1, bounds.width));
        chartOffset = Math.max(0, Math.min(allData.length - visibleCount, chartDrag.offset + step));
        chartCursor = -1;
        drawChart({ stock });
        return;
      }
    }
    chartCursor = data.reduce((nearest, _, i) => Math.abs(x(i) - pointer) < Math.abs(x(nearest) - pointer) ? i : nearest, 0);
    drawChart({ stock });
  };
  canvas.onpointerdown = event => {
    if (!stock || chartZoom <= 1) return;
    chartDrag = { x: event.clientX, offset: chartOffset };
    canvas.setPointerCapture(event.pointerId);
  };
  canvas.onpointerup = () => { chartDrag = null; };
  canvas.onpointercancel = () => { chartDrag = null; };
  canvas.onpointerleave = () => { chartCursor = -1; drawChart({ stock }); };
  canvas.onwheel = event => {
    if (!stock) return;
    event.preventDefault();
    chartZoom = Math.max(1, Math.min(8, chartZoom * (event.deltaY < 0 ? 1.25 : .8)));
    chartCursor = -1; drawChart({ stock });
  };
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
      await loadStockChart(target.code);
    } else if (target.page === 'market') {
      const response = await getJSON(`/market/overview?range=${marketRange === '1D' ? '1M' : marketRange}`, { force: true });
      if (requestId !== chartRequestId || route().page !== 'market') return;
      const strip = document.querySelector('.index-strip');
      if (strip) strip.outerHTML = indexCards(response.indices);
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

function scheduleIndexRefresh(attempt = 0) {
  if (attempt >= 8 || route().page !== 'market') return;
  setTimeout(async () => {
    if (route().page !== 'market') return;
    await refreshChart();
    if (!chartData.length) scheduleIndexRefresh(attempt + 1);
  }, 1800);
}

function openSearch(forForecast = false) {
  if (dialog.open) return;
  dialog.dataset.forecast = String(forForecast);
  input.placeholder = forForecast ? '选择要预测的股票，输入名称或代码' : '搜索股票名称或代码';
  input.value = '';
  searchData = [];
  searchActive = 0;
  renderSearchResults([]);
  dialog.showModal();
  input.focus();
  loadRecents();
}
function renderSearchResults(items, query = '') {
  if(/^[0-9]{6}$/.test(query)&&!items.some(x=>x.code===query)){
    items=[{code:query,name:'按证券代码查询',exchange:query.startsWith('6')?'SH':/^[489]/.test(query)?'BJ':'SZ'},...items];
  }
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
  navigate(`/stock/${item.code}${dialog.dataset.forecast === 'true' ? '#stock-forecast' : ''}`);
}

async function toggleWatch(code) {
  const codes = watchCodes();
  const exists = codes.includes(code);
  const next = exists ? codes.filter(item => item !== code) : [...codes, code];
  const stored = saveCodes(WATCH_KEY, next);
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
    event.preventDefault(); navigate(button.dataset.nav); return;
  }
  if (button.matches('[data-intel-search]')) { loadIntel(); return; }
  if (button.matches('[data-intel-sort]')) { loadIntel(undefined, undefined, button.dataset.intelSort); return; }
  if (button.matches('[data-intel-view]')) {
    document.querySelector('#intel-list').dataset.view = button.dataset.intelView;
    button.parentElement.querySelectorAll('[data-intel-view]').forEach(control => control.setAttribute('aria-pressed', String(control === button)));
    return;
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
  if (button.matches('[data-forecast-search]')) { openSearch(true); return; }
  if (button.matches('[data-search]')) { openSearch(); return; }
  if (button.matches('[data-watch]')) { toggleWatch(button.dataset.watch); return; }
  if (button.matches('[data-remove]')) {
    const code = button.dataset.remove;
    const stock = button.closest('tr')?.querySelector('.stock-link')?.textContent || code;
    saveCodes(WATCH_KEY, watchCodes().filter(item => item !== code));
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
    chartZoom = 1; chartOffset = 0;
    refreshChart();
    if (route().page === 'stock') loadComparison(route().code);
    return;
  }
  if (button.matches('[data-comparison-range]')) {
    currentRange = button.dataset.comparisonRange;
    chartCursor = -1; chartZoom = 1; chartOffset = 0;
    document.querySelectorAll('[data-range]').forEach(item => item.setAttribute('aria-pressed', String(item.dataset.range === currentRange)));
    loadStockChart(route().code);
    loadComparison(route().code);
    loadMoneyFlow(route().code);
    return;
  }
  if (button.matches('[data-flow-range]')) {
    currentRange = button.dataset.flowRange;
    document.querySelectorAll('[data-range], [data-comparison-range], [data-flow-range]').forEach(item => {
      const selected = item.dataset.range || item.dataset.comparisonRange || item.dataset.flowRange;
      item.setAttribute('aria-pressed', String(selected === currentRange));
    });
    loadStockChart(route().code); loadComparison(route().code); loadMoneyFlow(route().code);
    return;
  }
  if (button.matches('[data-interval]')) {
    stockInterval = button.dataset.interval;
    chartMode = 'candle'; chartCursor = -1; chartZoom = 1; chartOffset = 0;
    stockTradeDate = '';
    loadStockChart(route().code); return;
  }
  if (button.matches('[data-intraday]')) {
    stockInterval = '5m'; chartMode = 'line'; chartCursor = -1; chartZoom = 1; chartOffset = 0;
    loadStockChart(route().code); return;
  }
  if (button.matches('[data-toggle]')) {
    if (button.dataset.toggle === 'ma') showMovingAverages = !showMovingAverages;
    else showMacd = !showMacd;
    button.setAttribute('aria-pressed', String(button.dataset.toggle === 'ma' ? showMovingAverages : showMacd));
    drawChart({ stock: true }); return;
  }
  if (button.matches('[data-zoom]')) {
    chartZoom = button.dataset.zoom === 'reset' ? 1 : Math.max(1, Math.min(8, chartZoom * (button.dataset.zoom === 'in' ? 1.5 : 1 / 1.5)));
    if (button.dataset.zoom === 'reset') chartOffset = 0;
    chartCursor = -1; drawChart({ stock: route().page === 'stock' }); return;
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
  if (button.matches('[data-retry-comparison]')) { loadComparison(route().code); return; }
  if (button.matches('[data-retry-flow]')) { loadMoneyFlow(route().code); return; }
  if (button.matches('[data-route]')) { event.preventDefault(); navigate(button.getAttribute('href')); return; }
  if (button.id === 'search-open') { openSearch(); return; }
  if (button.id === 'search-close') { dialog.close(); return; }
});
document.addEventListener('change', event => {
  if (event.target.matches('[data-trade-date]')) {
    stockTradeDate = event.target.value; chartCursor = -1; chartZoom = 1; chartOffset = 0; loadStockChart(route().code);
  }
});
document.addEventListener('submit', event => {
  if (event.target.id === 'intel-query-form') {
    event.preventDefault();
    fetchIntel(event.target.querySelector('[data-intel-fetch]'));
    return;
  }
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
  if (event.target.id === 'intel-source') loadIntel(undefined, undefined, document.querySelector('#intel-list')?.dataset.sort);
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
document.addEventListener('keydown', event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); openSearch(); }
});
window.addEventListener('popstate', render);
window.addEventListener('storage', event => {
  if (event.key === WATCH_KEY || event.key === WATCH_CLIENT_KEY || event.key === null) {
    syncWatchPolling();
    if (route().page === 'watchlist') renderWatchlist();
  }
});
document.addEventListener('error', event => {
  if (event.target.matches?.('.stock-logo img')) event.target.hidden = true;
}, true);
document.addEventListener('scroll', event => {
  if (event.target.id === 'ideas-strip') updateIdeasNavigation();
}, true);
window.addEventListener('resize', () => {
  updateIdeasNavigation();
  drawChart({ stock: route().page === 'stock' });
  drawComparison();
  drawMoneyFlow();
});
document.addEventListener('change', event => {
});
document.addEventListener('keydown', event => {
  if (event.target.id === 'intel-query' && event.key === 'Enter') { event.preventDefault(); loadIntel(); }
});
render();
syncWatchPolling();
setInterval(syncWatchPolling, 30_000);
setInterval(() => {
  if (document.visibilityState === 'visible' && route().page === 'stock' && stockChartMeta.market_status === 'open') {
    refreshStockQuote(route().code);
    loadStockChart(route().code);
  }
}, 30_000);
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && route().page === 'stock' && stockChartMeta.market_status === 'open') {
    refreshStockQuote(route().code);
    loadStockChart(route().code);
  }
});
