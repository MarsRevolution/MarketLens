# MarketLens 观市

MarketLens 是一个 A 股个人研究工作台 MVP，提供市场总览、股票搜索、个股实时行情与日线、自选管理和场外资讯。行情与新闻来自东方财富、新浪财经和巨潮资讯的公开数据。

## 本地启动（Windows）

当前项目的依赖已安装在 `D:\CodingProject\Asharedemo\.venv`。分别打开两个 PowerShell 窗口，直接运行下面的命令。两个服务运行期间请保持窗口打开。

```powershell
# 窗口 1：启动后端
Set-Location 'D:\CodingProject\Asharedemo'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8001
```

```powershell
# 窗口 2：启动前端
Set-Location 'D:\CodingProject\Asharedemo'
.\.venv\Scripts\python.exe frontend\dev_server.py
```

在浏览器打开 [MarketLens 市场首页](http://127.0.0.1:5173/market)，搜索 `600519`（贵州茅台），即可查看实时行情和真实历史日线。后端的 [健康检查](http://127.0.0.1:8001/api/health) 应返回 `{"status":"ok"}`。

[后端根地址](http://127.0.0.1:8001/) 返回服务信息和入口路径，[接口文档](http://127.0.0.1:8001/docs) 可直接试用行情接口。若重复启动时报端口占用，先检查健康接口。已有项目服务时可以继续使用，更新后端代码时请先在原终端停止旧进程。

市场页显示实时指数、成交活跃股票、市场宽度、行业表现、多源财经新闻、上市公司公告和东方财富股吧讨论。社区帖子可按 `阅读量 + 评论量 × 5` 排序，后台每 5 分钟刷新社区缓存，可通过 `INTEL_COMMUNITY_REFRESH_SECONDS` 调整。市场资讯独立每 15 分钟抓取，可通过 `INTEL_REFRESH_SECONDS` 调整。企业标志来自 [CompaniesLogo](https://companieslogo.com/logos/china)，归各权利人所有。

首页和个股页的「场外信息」接入东方财富新闻、东方财富公告和巨潮资讯公告。输入股票代码或关键词，点击「立即抓取」，可查看抓回、新增和跳过条数。列表支持按「全部 / 新闻 / 公告 / 讨论帖 / 全网热点」筛选，公告分类合并展示两个公告来源，卡片保留具体来源和原文链接。可切换查看清洗后和原始文本。SQLite 在项目根目录的 `stock_intel.db` 保存两种文本、原文链接和抓取时间，按股票、干净标题和发布日期或原文链接去重。

「按热度」先计算标题关键词命中次数 × 5，再给过去 24 小时内发布的条目加 3 分，并补上 `ln(1 + 阅读数 + 5 × 评论数)`。互动数据缺失时贡献为 0。列表也可按发布时间倒序。时间统一为北京时间。

### 公开讨论与全网热点

在启动后端的终端设置 `TAVILY_API_KEY`，部署时设置同名环境变量。点击「立即抓取」会额外用 Tavily 搜索该股近一周的研报、催化消息，并在雪球、淘股吧索引中查找公开讨论详情页。这些结果以来源摘要入库。索引日期由搜索服务估计，缺失时显示「时间未知」。前端不会接触密钥。

未配置密钥时，东方财富新闻和公告、巨潮资讯公告照常抓取，页内会提示站外搜索未配置。东方财富股吧可用时，后台保存可取得的帖子和公开互动数。股吧访问异常时，首页仍可显示上次成功取得的帖子。

### 按指导书验收场外数据

在项目根目录运行下列命令两次。本地安装了 Python 依赖，也可以直接运行 `python adapter.py 600519`。

```powershell
.\.venv\Scripts\python.exe adapter.py 600519
.\.venv\Scripts\python.exe adapter.py 600519
```

标准输出逐行打印含标题、发布时间、链接和原始正文的 JSON。标准错误输出包含 `fetched`、`inserted`、`skipped` 和 `full_articles`，便于核对本次抓取和入库结果。少于 10 条已核验的正文时，命令返回退出码 1。连续两次收到同一批记录时，第二次 `inserted` 应为 0。可设置 `INTEL_DB_PATH` 指向一个新的数据库文件路径，验证首次启动自动建表和入库。

### 自选股自动轮询

浏览器打开项目后，会把本设备的自选股票代码同步到后端。添加或移除自选会更新轮询名单。后端默认每 5 分钟抓取一次已同步自选股的新闻和公告，合并不同浏览器重复订阅的代码，并在终端记录轮询批次和逐股抓取结果。列表保存在 SQLite 中，关闭页面后，只要后端仍在运行就会继续轮询。「我的自选」显示「上次自动更新于 HH:MM」，可用 `INTEL_WATCH_REFRESH_SECONDS` 调整间隔。Tavily 仅随手动抓取调用。

停止时，在两个窗口中分别按 `Ctrl+C`。本地启动直接使用虚拟环境里的 Python，无需激活环境，也无需安装 Node.js 或 npm 包。

### 首次配置或重建环境

如果换电脑、重新下载项目，或项目目录中缺少 `.venv\Scripts\python.exe`，先创建虚拟环境并安装依赖。使用可用的 Python 3.10，下面以当前电脑 D 盘的安装路径为例。安装依赖需要访问 PyPI。

```powershell
Set-Location 'D:\CodingProject\Asharedemo'
& 'D:\Python\Python310\python.exe' -m venv .venv
.\.venv\Scripts\python.exe -m pip install --index-url https://pypi.org/simple -r backend\requirements.txt
```

已有虚拟环境的用户更新后，请在项目根目录用上面的命令安装新增的 AkShare 依赖，然后重启后端。

## API

- `GET /api/health`
- `GET /api/stocks/search?q=茅台&limit=8`
- `GET /api/stocks/600519`
- `GET /api/stocks/600519/history?range=1M`
- `GET /api/stocks/600519/bars?interval=1d&range=3M`
- `GET /api/stocks/600519/bars?interval=5m`、`GET /api/stocks/600519/bars?interval=5m&trade_date=2026-12-08`
- `GET /api/stocks/600519/comparison?range=3M`
- `GET /api/stocks/600519/money-flow?range=3M`
- `GET /api/market/overview?range=3M`
- `POST /api/intel/fetch`、`GET /api/intel?query=600519&source=all&sort=hot`
- `POST /api/intel/watchlist/{client_id}` 同步列表，`GET /api/intel/watchlist/{client_id}` 查看同步及轮询状态
- `GET /api/intel/hotspots`、`GET /api/community`、`GET /api/intel/refresh-status`

行情响应包含 `source`、`is_mock` 和带 `+08:00` 时区的 `as_of`。数值价格以元计、成交量以股计、市值以元计，涨跌幅以百分点表示。范围支持 `1M`、`3M`、`1Y`。未知股票返回 404，参数无效返回 422。

个股行情图表接口保留旧 `/history` 路由，新增 `/bars` 以返回带 `bar_end`、`is_closed`、`fetched_at`、`market_status`、`data_status`、数据版本和逐根 MA5/10/20、DIF/DEA/MACD 的未复权行情。默认优先使用新浪 A 股日线与 5 分钟线，东方财富为备选；按来源分别规范化后验证并缓存于项目 `.cache/market-bars/`，上游失败时保留最近成功的真实缓存。`BARS_PRIMARY_SOURCE=eastmoney` 可切换首选来源。接口按最近观察到的沪指交易日解析默认分钟日期，并返回来源实际覆盖的可选日期；来源没有该日数据时明确返回 `no_coverage`，不将其解释为停牌。分时沿用 5 分钟数据，按周期收盘价绘制。

个股日 K 的 `volume_spike` 以此前 20 根有效日 K 的平均成交量为基准，默认达到 2 倍时标记，并返回当日量、基准、倍率和阈值；可通过 `VOLUME_SPIKE_THRESHOLD` 调整。`/comparison` 使用个股和沪深 300 都有数据的共同交易日，以共同首日未复权收盘价为 0% 比较区间收益，缺少共同覆盖时返回空序列和状态说明。

个股历史资金流通过 AkShare 获取东方财富每日主力净流入，金额单位为元，无需配置 Tushare Token。历史覆盖取决于东方财富实际返回的日期，缺失金额保留空值。日线暂不可用时，仍可展示资金流来源已返回的记录，并提示覆盖情况。

每日涨跌停价通过后端环境变量 `TUSHARE_TOKEN` 使用 Tushare Pro 的 `stk_limit`。未配置 Token 或数据未覆盖时，涨跌停标记留空。

自选和近期访问保存在浏览器 LocalStorage，无需登录。自选资讯轮询按浏览器生成的随机标识和同步的股票代码区分。图表使用原生 Canvas，支持日 K、折线、区间切换、指针提示和方向键浏览。

## 测试

```powershell
cd D:\CodingProject\Asharedemo\backend
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

```powershell
cd D:\CodingProject\Asharedemo
node --check frontend\app.js
```

## 部署

前端目录为 `frontend/`，可部署为静态站点；其中 `vercel.json` 将 `/market`、`/watchlist`、`/stock/*` 重写到 `/index.html`。后端根目录为 `backend/`，Render 安装命令为 `pip install -r requirements.txt`，启动命令为 `uvicorn app.main:app --host 0.0.0.0 --port $PORT`，健康检查路径为 `/api/health`。设置 `ALLOWED_ORIGINS` 为逗号分隔的生产前端源。

本地前端通过 `localhost:5173` 或 `127.0.0.1:5173` 打开时请求 `8001`。部署环境默认请求当前主机的 `8000`，也可在 `frontend/index.html` 的 `app.js` 之前设置 `<script>window.MARKETLENS_API_BASE = "https://你的 API 域名/api"</script>`。

行情服务通过 `app/providers/live.py` 与路由隔离：东方财富提供实时报价与证券行业分类，新浪财经提供历史日线及行情连接失败时的报价回退。市场概览拉取实时指数、覆盖股票涨跌和行业聚合；个股的区间表现、均线和同行报价基于真实行情与日线计算。行情源会限流或延迟，接口不可用时页面会提示错误，部分源站未提供的区间指标显示为空值。
