# MarketLens 观市

MarketLens 是一个 A 股个人研究工作台 MVP，提供市场总览、股票搜索、个股行情与日线、自选管理。当前行情来自固定模拟数据，页面和 API 均明确标注模拟数据状态。

## 本地启动（Windows）

当前项目的依赖已安装在 `D:\CodingProject\Asharedemo\.venv`。分别打开两个 PowerShell 窗口，直接运行下面的命令。两个服务运行期间请保持窗口打开。

```powershell
# 窗口 1：启动后端
Set-Location 'D:\CodingProject\Asharedemo'
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --port 8000
```

```powershell
# 窗口 2：启动前端
Set-Location 'D:\CodingProject\Asharedemo'
.\.venv\Scripts\python.exe frontend\dev_server.py
```

在浏览器打开 [MarketLens 市场首页](http://127.0.0.1:5173/market)，搜索 `600519`（贵州茅台），即可查看模拟行情和日线。后端的 [健康检查](http://127.0.0.1:8000/api/health) 应返回 `{"status":"ok"}`。

[后端根地址](http://127.0.0.1:8000/) 返回服务信息和入口路径，[接口文档](http://127.0.0.1:8000/docs) 可直接试用行情接口。

市场页的行情、社区观点与讨论热度、资讯、财报和 IPO 日历使用模拟内容。公司披露中标有来源的年报链接指向真实原文。企业标志来自 [CompaniesLogo](https://companieslogo.com/logos/china) 的图片目录，归各权利人所有，页面用其识别公司。

停止时，在两个窗口中分别按 `Ctrl+C`。本地启动直接使用虚拟环境里的 Python，无需激活环境，也无需安装 Node.js 或 npm 包。

### 首次配置或重建环境

如果换电脑、重新下载项目，或项目目录中缺少 `.venv\Scripts\python.exe`，先创建虚拟环境并安装依赖。使用可用的 Python 3.10，下面以当前电脑 D 盘的安装路径为例。安装依赖需要访问 PyPI。

```powershell
Set-Location 'D:\CodingProject\Asharedemo'
& 'D:\Python\Python310\python.exe' -m venv .venv
.\.venv\Scripts\python.exe -m pip install --index-url https://pypi.org/simple -r backend\requirements.txt
```

如果虚拟环境已存在，但启动时报 `No module named uvicorn`，在项目根目录运行上面的安装依赖命令即可。

## API

- `GET /api/health`
- `GET /api/stocks/search?q=茅台&limit=8`
- `GET /api/stocks/600519`
- `GET /api/stocks/600519/history?range=1M`
- `GET /api/market/overview?range=3M`

行情响应包含 `source`、`is_mock` 和带 `+08:00` 时区的 `as_of`。数值价格以元计、成交量以股计、市值以元计，涨跌幅以百分点表示。范围支持 `1M`、`3M`、`1Y`。未知股票返回 404，参数无效返回 422。

自选与最近访问保存在浏览器 LocalStorage 中，不需要登录。图表使用原生 Canvas，支持日 K、折线、区间切换、指针提示和方向键浏览。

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

前端默认请求当前主机的 `8000` 端口。部署到其他 API 地址时，在 `frontend/index.html` 的 `app.js` 之前加入 `<script>window.MARKETLENS_API_BASE = "https://你的 API 域名/api"</script>`。

行情服务通过 `app/providers/` 与路由隔离；接入获授权的行情源时，可替换 `MockProvider` 数据实现。分析接口目前按产品规格保留为待接入项。
