# MarketLens 观市

[V5.4 现状评估与开发设计提案](docs/MarketLens-V5.4-Development-Design.html) · 内含三批历史核验、可调参回测实验台、模拟与风险交互设计及验收清单。

## V5.4 交易工作台 · 研究版

[本轮实现与复测](docs/MarketLens-V5.4-run.md) · [招商银行五组回测和配对结果](docs/validation/v54-evidence.json)

回测默认采用重建时点并校验回购主体。在“交易参数与成本”中切换原归档或严格入库时点，锁定对照后重跑可定位变化日。每日自动运行仍待真实交易日验收。

### V5.3 基线

[版本说明与验收记录](docs/MarketLens-V5.3-run.md) · [设计规格](docs/MarketLens-V5.3-Product-Engineering.html) · [逐日复算记录](docs/validation/v53-baseline.json)

本地服务启动后可打开 [策略回测](http://127.0.0.1:5173/strategy)、[模拟交易](http://127.0.0.1:5173/paper) 和 [风险中心](http://127.0.0.1:5173/risks)。旧固定计划需要先检查版本。个人计划使用独立开关，默认关闭调度。外部服务与两个真实交易日的持续运行需单独核验。

MarketLens 是一个 A 股个人研究工作台 MVP，提供市场总览、股票搜索、个股实时行情与日线、自选管理和场外资讯。行情与新闻来自东方财富、新浪财经和巨潮资讯的公开数据。

## 本地启动（Windows）

首次使用请先按下文「首次配置或重建环境」安装依赖。分别打开两个 PowerShell 窗口，进入项目根目录后运行下面的命令。两个服务运行期间请保持窗口打开。

```powershell
# 窗口 1：启动后端
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8001
```

```powershell
# 窗口 2：启动前端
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

如果换电脑、重新下载项目，或项目目录中缺少 `.venv\Scripts\python.exe`，先创建虚拟环境并安装依赖。请先安装 Python 3.10，并在项目根目录执行以下命令（若未安装 Windows Python Launcher，可使用对应版本的 `python` 命令）。安装依赖需要访问 PyPI。

```powershell
py -3.10 -m venv .venv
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
- `GET /api/stocks/600519/analysis?date=2026-12-16` 获取已存档的个股报告
- `POST /api/stocks/600519/analysis/rebuild` 或添加 `?date=YYYY-MM-DD` 提交真实采集与事后重建，返回任务 ID
- `GET /api/analysis/jobs/{job_id}` 查询任务，`GET /api/analysis/{report_id}/evidence/{ref}` 查询报告原文版本或行情快照
- `GET /api/stocks/600519/analysis/2026-12-16/graph`、`POST /api/stocks/600519/analysis/2026-12-16/debate`
- `POST /api/intel/fetch`、`GET /api/intel?query=600519&source=all&sort=hot`
- `POST /api/intel/watchlist/{client_id}` 同步列表，`GET /api/intel/watchlist/{client_id}` 查看同步及轮询状态
- `GET /api/intel/hotspots`、`GET /api/community`、`GET /api/intel/refresh-status`

行情响应包含 `source`、`is_mock` 和带 `+08:00` 时区的 `as_of`。数值价格以元计、成交量以股计、市值以元计，涨跌幅以百分点表示。范围支持 `1M`、`3M`、`1Y`。未知股票返回 404，参数无效返回 422。

个股行情图表接口保留旧 `/history` 路由，新增 `/bars` 以返回带 `bar_end`、`is_closed`、`fetched_at`、`market_status`、`data_status`、数据版本和逐根 MA5/10/20、DIF/DEA/MACD 的未复权行情。默认优先使用新浪 A 股日线与 5 分钟线，东方财富为备选；按来源分别规范化后验证并缓存于项目 `.cache/market-bars/`，上游失败时保留最近成功的真实缓存。`BARS_PRIMARY_SOURCE=eastmoney` 可切换首选来源。接口按最近观察到的沪指交易日解析默认分钟日期，并返回来源实际覆盖的可选日期；来源没有该日数据时明确返回 `no_coverage`，不将其解释为停牌。分时沿用 5 分钟数据，按周期收盘价绘制。

个股日 K 的 `volume_spike` 以此前 20 根有效日 K 的平均成交量为基准，默认达到 2 倍时标记，并返回当日量、基准、倍率和阈值；可通过 `VOLUME_SPIKE_THRESHOLD` 调整。`/comparison` 使用个股和沪深 300 都有数据的共同交易日，以共同首日未复权收盘价为 0% 比较区间收益，缺少共同覆盖时返回空序列和状态说明。

个股历史资金流通过 AkShare 获取东方财富每日主力净流入，金额单位为元，无需配置 Tushare Token。历史覆盖取决于东方财富实际返回的日期，缺失金额保留空值。日线暂不可用时，仍可展示资金流来源已返回的记录，并提示覆盖情况。

### 个股综合研判与历史快照

研判按已观察到的沪指交易日确定日期。北京时间 15:00 是消息归属分界，收盘报告在 15:30 读取当时首次采集的文本版本和闭合行情。恰好 15:00 的消息计入下一交易日。只有日期的消息按下一日零点及首次采集时间确定可用时刻。搜索引擎估计发布时间、冲突时间以及超过 72 小时的补录文本不参与计分。它们保留为待核验记录。

首次采集和正文升级逐版写入 SQLite。分数按来源可信度和正文完整度加权，并保留原文、来源链接、情绪类型和事件版本。摘要、正文、转载与标题识别为同一事件时只取最佳版本计分。可用的沪深300对照日线、分钟线及东方财富 AkShare 资金流同时保存来源、行情版本、采集时间和覆盖状态。

个股页显示已生成报告。没有报告时，可提交真实行情采集与事后重建并查询任务进度。事后重建标记为 `reconstructed`，不是当时已冻结的历史结论。定时收盘报告使用 `frozen` 标记，并由后端自选轮询和分析任务在 15:01 至 15:30 期间为已订阅个股采集。

报告 JSON 包含事件得分、行情涨跌、沪深300同区间涨跌、相对收益、历史 20 根日线量比、资金净流入、风险提示、数据来源及警告。证据条目可以返回首次采集或正文升级时的原始版本。缺乏文本、同日对照行情、足量独立事件或可信采集时间时会显示「证据不足」，不推断缺失数据或价格因果。

每日涨跌停价通过后端环境变量 `TUSHARE_TOKEN` 使用 Tushare Pro 的 `stk_limit`。未配置 Token 或数据未覆盖时，涨跌停标记留空。

自选和近期访问保存在浏览器 LocalStorage，无需登录。自选资讯轮询按浏览器生成的随机标识和同步的股票代码区分。图表使用原生 Canvas，支持日 K、折线、区间切换、指针提示和方向键浏览。

## V4 日线融合预测

在个股页打开「融合预测」，可读取最近保存的报告，或提交新的预测任务。留空会按数据采集完成时的实际时间建立锚点。显式冻结锚点只读取该时点已入库的版本。历史研究重建会单独标记，并排除在冻结预测评估之外。

KiT-300M 使用 250 根已闭合日线，输出 16 条各 20 步的 OHLCV 路径。推理在独立 Python 环境运行，服务端校验官方权重哈希和路径形状。默认在 `.cache/kit-upstream` 读取上游代码和 `ckpt` 下的权重、`stats.json`、`instruments.json`，在 `.cache/kit-env` 读取推理环境。也可用 `KIT_HOME`、`KIT_WEIGHTS`、`KIT_PYTHON` 指定路径。安装推理依赖可参考上游 requirements，项目 Web 服务不需要安装 PyTorch。日线预测的未来横轴按步编号。模型当前用工作日规则生成未来时间条件。

多空辩论调用 OpenAI Responses API 的 `gpt-6.2-sol`。在启动后端的进程环境中设置 `OPENAI_API_KEY`，或将有效 OpenAI 密钥单独保存为 UTF-8 的 `docs/api.txt`。本地凭据文件已加入 Git 忽略。缺少有效凭据时，规则研报和新闻试算照常可用。

使用 AiCodeMirror 时，将网关密钥保存在同一个 `docs/api.txt` 中，在项目根目录的 `.env` 中设置 `OPENAI_BASE_URL=https://api.aicodemirror.net`。后端进程的同名环境变量优先于 `.env`。应用会在该地址后添加 `/responses`，并请求 `gpt-6.2-sol`。辩论请求会向配置的服务发送报告锚点、证券代码、预测统计和引用的公开资讯片段。

- `POST /api/stocks/{code}/forecasts` 提交日线预测。请求可传带时区的 `anchor_ts`、`mode` 和 `seed`。
- `GET /api/analysis/jobs/{job_id}` 轮询任务，`GET /api/forecasts/{id}` 回放结果。
- `GET /api/stocks/{code}/forecasts/latest` 读取该股最近的预测，优先返回冻结版本。
- `POST /api/forecasts/{id}/simulate` 传入原报告的 `event_ids` 重算新闻贡献。原路径和分位带保持一致。
- `GET /api/forecasts/{id}/graph` 读取事件关系，`GET /api/forecasts/{id}/evidence/{ref}` 回查证据，`POST /api/forecasts/{id}/debate` 运行多角色辩论。

「预测实验」页展示到期样本与逐折模型对照。使用 `python -m app.analysis.experiments` 从 `backend` 目录更新已到期标签。样本不足时页面显示待验证。

## 测试

在项目根目录执行以下命令：

```powershell
Push-Location backend
..\.venv\Scripts\python.exe -m unittest discover -s tests -v
Pop-Location
```

```powershell
node --check frontend\app.js
```

## 部署

前端目录为 `frontend/`，可部署为静态站点；其中 `vercel.json` 将 `/market`、`/watchlist`、`/stock/*` 重写到 `/index.html`。后端根目录为 `backend/`，Render 安装命令为 `pip install -r requirements.txt`，启动命令为 `uvicorn app.main:app --host 0.0.0.0 --port $PORT`，健康检查路径为 `/api/health`。设置 `ALLOWED_ORIGINS` 为逗号分隔的生产前端源。

本地前端通过 `localhost:5173` 或 `127.0.0.1:5173` 打开时请求 `8001`。部署环境默认请求当前主机的 `8000`，也可在 `frontend/index.html` 的 `app.js` 之前设置 `<script>window.MARKETLENS_API_BASE = "https://你的 API 域名/api"</script>`。

行情服务通过 `app/providers/live.py` 与路由隔离：东方财富提供实时报价与证券行业分类，新浪财经提供历史日线及行情连接失败时的报价回退。市场概览拉取实时指数、覆盖股票涨跌和行业聚合；个股的区间表现、均线和同行报价基于真实行情与日线计算。行情源会限流或延迟，接口不可用时页面会提示错误，部分源站未提供的区间指标显示为空值。

## V4 历史回测（路线 A）

顶部“预测实验” → “历史回测”。与原有“实时冻结”独立。历史数据库为项目运行数据库同目录下的 `marketlens_history.db`（不提交到 Git）。先采集或导入数据集，查看来源和缺失，再选择设备、锚点间隔、每股锚点数量，提交批量任务。每锚点使用一次 KiT 生成 16×20 路径，计算 T+1/3/5/20 四组预测；暂停在当前样本结束后生效，后端重启后可继续，重复提交复用记录。当前使用单进程后端，不建议多 Uvicorn worker 并发启动回测。

历史行情保留未复权口径，原始公告标题只按标题证据加权；东方财富搜索摘要若无法核实历史原版则仅作覆盖记录。必须保留可信公开时间、版本生效时间、实际采集时间，历史回放不能伪造当时已入库。除权日/停牌/缺线/原版不可核验的样本明确剔除，不自动置零。KiT 仍使用已有官方权重；T+1 波动用跨路径标准差，较长期限沿用路径内逐步收益标准差。LLM 回退为任务可选项，会使用现有 OpenAI 配置和额度，未开启时只用规则；模型失败不编造事件。

### 命令行数据导入

在 backend 目录（使用项目 Python 环境）：

```powershell
python -m app.analysis.dataset collect --codes 600519 300750 000001 601318 600036 --start 2026-09-01 --end 2026-11-30
python -m app.analysis.dataset import history-manifest.json
```

JSON 数据集格式：根对象包含 `codes`（六位股票代码数组）、`names`（代码到公司简称）、`start`、`end`（回测锚点范围）、`sessions`（经核实的交易日历，包含至少 250 根预热历史及真实后续交易日）、`calendar_source`、`bars`（代码到行情数组，沪深300用 benchmark）、`texts`（文本数组）。行情字段为 trade_date、open、high、low、close、volume、source、seen_at、adjustment（none）、amount、turnover、corporate_action（yes/no/unknown）、corporate_action_source（核验来源）；缺失字段不填假值。文本字段为 code、title、clean_content、source、url、body_kind、published_at、version_effective_at、seen_at、time_precision、verified_original、verification。仅在能核实原版时设 verified_original=true；CSV 导入可在同一 JSON 清单中改用 bars_csv（代码到 CSV 相对路径）和 texts_csv（CSV 相对路径）。这些可核验字段由真实采集或人工确认原件提供，而不是根据未来价格推断。

### 新增接口

- GET/POST /api/backtests/datasets：列表、JSON 导入
- POST /api/backtests/datasets/collect：按股票池与日期补采（同步请求，来源较慢时建议使用 CLI）
- GET/POST /api/backtests：任务列表、提交回测
- GET /api/backtests/{id}：任务进度、失败原因
- POST /api/backtests/{id}/pause 或 /resume：暂停、断点重试
- GET /api/backtests/{id}/samples 与 /samples/{sample_id}：案例及证据
- POST /api/backtests/{id}/samples/{sample_id}/simulate：新闻开关试算，不修改原路径
- GET /api/backtests/{id}/metrics 与 /export?format=csv|json|html：分期限实验和导出

小样本仅输出探索指标。正式对照按日期 80/35/10 划分，清除跨界标签，分别计算五个全样本模型以及同日有新闻可置换子集上的六组模型；没有可置换股票时不虚构错配。预测路径固定，融合不修改价格分位带。历史研究效果必须在真实采集、推理和标签核验完成后才能判断。

### 真实数据源排障与已核验历史回放

当外部数据源连接或 DNS 解析异常时，系统支持腾讯不复权日线备用源，以及已观测交易日历与真实历史缓存的回退读取，不使用模拟价格替代。

先在网络正常的终端运行以下命令（backend 目录，项目 Python 环境）：

```powershell
python -m app.analysis.source_diagnostics
python -m app.analysis.dataset collect --codes 600519 300750 000001 601318 600036 --start 2026-09-01 --end 2026-11-30
```

历史验证数据：贵州茅台与宁德时代各超过 1000 根真实历史日线，已通过公开的日期固定原始披露、经核实的新闻标题与除权日历补充历史证据。证据清单见 docs/validation/verified-evidence.json。使用固定的历史核验时间和真实缓存建立独立数据集；只处理有证据的原件/短摘录，未覆盖的新闻及行情不填补。

```powershell
# 三个已准备的真实锚点（已有完全匹配的 KiT 路径自动复用）
python -m app.analysis.validate_archive --run

# 9 个预先指定的探索性锚点；有模型缓存时自动复用
python -m app.analysis.validate_archive --nine --run

# 导出当前真实完成情况、结果、路径哈希和指标
python -m app.analysis.export_validation
```

### KiT GPU/CUDA 推理（Windows）

新提交的实时预测和历史回测默认使用 CUDA（不静默降级为 CPU）；既有 CPU 报告保留，CUDA 任务不会命中 CPU 路径缓存。GPU 推理使用 FP16 autocast；保持同种子的 CPU 随机噪声以供对照，模型前向和积分在 GPU 上执行。

从项目根目录、可联网的普通 PowerShell 运行：

```powershell
& .\backend\setup_kit_cuda.ps1
```

脚本首先检查 `.cache/kit-env` 中已有的 PyTorch（KiT 要求 >=2.4）及 CUDA 实际运算能力，通过则直接退出，不再下载。若环境不可用，脚本默认从阿里云 PyTorch CUDA 镜像下载 PyTorch 2.5.1+cu124，将完整 Windows wheel 保留在 `.cache/kit-wheelhouse`，并仅安装到 `.cache/kit-env`，不会卸载系统 Python 的 CPU 版 PyTorch。下载缓存与临时文件位于 `.cache/kit-pip`。可用 `-Source Official` 改用官方源；已有对应 Windows CPython 3.10 CUDA wheel 时可加 `-Wheel ".\torch-2.5.1+cu124-cp310-cp310-win_amd64.whl"` 离线安装。Windows wheel 和虚拟环境不能直接搬到 Linux：Linux 部署需按服务器驱动及 Python 版本重新安装对应 Linux CUDA wheel。

```powershell
.\.cache\kit-env\Scripts\python.exe -c "import torch; print(torch.__version__, torch.version.cuda, torch.cuda.is_available()); print(torch.cuda.get_device_name(0))"
cd backend
..\.venv\Scripts\python.exe -m app.analysis.validate_archive --nine --run --device cuda
..\.venv\Scripts\python.exe -m app.analysis.export_validation
```

如果服务器无 NVIDIA GPU，可在启动后端之前设置 `$env:KIT_DEVICE="cpu"`（Linux: `export KIT_DEVICE=cpu`）；历史回测页面也可以显式选择 CPU / Auto。Auto 允许回退，也可能复用已有 CPU 路径。已完成实验不能修改设备，须创建新的 CUDA 批次。报告的 `model.device`、`model.precision`、`model.gpu_name`、`model.peak_gpu_mib`、`model.elapsed_seconds` 记录实际运行设备和性能。运行独立 CLI 批次时避免同时运行网页回测任务，防止争用推理资源。

遇到行情源或 PyTorch 下载连接异常时，可在 PowerShell 中用 `Resolve-DnsName download.pytorch.org`、`Resolve-DnsName quotes.sina.cn` 和 `Test-NetConnection download.pytorch.org -Port 443` 检查 DNS 解析和 HTTPS 连接；无需先修改系统 DNS 或关闭防火墙。
