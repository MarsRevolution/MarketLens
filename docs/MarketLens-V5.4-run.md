# V5.4 研究版复测记录

本轮用 SQLite 在线备份创建独立副本，浏览器测试禁用服务生命周期。未修改原计划、启用个人调度或登记新固定计划。旧报告继续按归档读取，重新提交按新引擎版本另存。

## 复核一笔交易

在策略回测选择扩展 KiT 批次 `free-f2d2edeb8649415a69deec3d5d6f`、招商银行、B、2026-07-13 至 2026-11-10。其余参数使用默认值，先选“原归档对照”运行并锁定，再切换“校验回购主体并去重”重跑。点击 8 月 27 日，展开证据筛选查看原句、放贷方、入库时间和排除原因。日账 CSV 可核对每次成交，完整 JSON 保留输入清单。

| 模式 | 买入信号 | 卖出信号 | 扣费后净收益 |
| --- | --- | --- | ---: |
| 原始 KiT，回购主体校验 | 08-28 | 09-04 | +3.0254% |
| 原始 KiT，严格入库 | 无 | 无 | 0.0000% |
| 原始 KiT，严格限价 | 3 次拒买 | 无 | 0.0000% |
| 扩展 KiT，原归档 | 08-27 | 09-03 | +2.2021% |
| 扩展 KiT，回购主体校验 | 08-31 | 09-03 | +1.2423% |

原始五股 2,815 次事件出现均未通过严格时点。扩展窗口只排除同一贷款版本的 10 次出现，预测路径及价格保持一致。收益下降来自买点变化。严格限价时持有基准无法建仓，不能计算相对持有收益。

[完整参数、摘要、配对差异及消融结果](validation/v54-evidence.json)来自开发样本。配对区间描述交易日收益差，按 5、10、20 日块重采样 1,000 次。独立留出尚未执行。回购主体识别使用规则，去重依赖规范化原句和结构化字段，复杂多主体和改写转载仍需人工复核。

## 本地验证

在项目根目录执行。历史测试需要含原始与扩展 KiT 的历史库。每次使用新的副本文件名，避免覆盖上次结果。

```powershell
$env:PYTHONPATH='backend'
$env:PYTHONUTF8='1'
$env:V5_HISTORY='1'
$env:MARKETLENS_TEST_DB=".cache/v54-$([guid]::NewGuid()).db"
@'
import os, sqlite3, unittest
from contextlib import closing
from pathlib import Path
from app.analysis import history_store
history_store.DB_PATH = Path(os.environ["MARKETLENS_TEST_DB"])
with closing(sqlite3.connect("file:marketlens_history.db?mode=ro", uri=True)) as src, closing(sqlite3.connect(history_store.DB_PATH)) as dst:
    src.backup(dst)
    assert dst.execute("pragma quick_check").fetchone()[0]=="ok"
suite = unittest.defaultTestLoader.discover("backend/tests")
raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
'@ | .venv/Scripts/python.exe -
.venv/Scripts/python.exe backend/tests/v53_browser_server.py
```

在另一终端设置 `$env:NODE_PATH=(Resolve-Path .cache/v53/node_modules).Path`，执行 `node backend/tests/v53_ui.cjs`。需要 Edge 和 playwright-core。服务仅监听本机 18753 端口。

本轮后端 134 项通过。Edge 回归覆盖缺样本、回测、严格时点对照、历史回放、风险和固定计划页面，检查 320、390、768、1024、1440 像素宽度，另验证键盘选日、81 行 CSV、旧报告、失败重试和迟到响应。

## 每日推演验收边界

计划详情导出的 receipts 包含逐日心跳、阶段、分源观察、风险、待单与开盘委托号核对。缺失、无待单和不一致分开记录。仅凭委托号一致不能认定成交，应继续核对执行状态、数量、成交价和费用。A06 仍需同一新计划在连续两个确认交易日的真实记录。受控时钟测试只验证流程。
