---
name: daily-review
description: A股组合每日收盘复盘——按方案 A 五步流执行（flash 子代理采数落盘 → 主会话读极简核心摘要 → 产出 review_analysis.json → 确定性渲染 15 章护眼看板 HTML → plan_lint 与 review_lint 双门禁 0 FAIL 交付）。触发词：复盘 / 每日复盘 / 帮我复盘。
whenToUse: 用户要求"复盘"、每日收盘后需要生成今日复盘报告时。
---

# 每日复盘（Daily Review · 方案 A 编排）

> **唯一规则真源**：口径、公式、15 章规格与门禁见 `.agents/rules/01-review-spec.md`；永久立场与配置入口见 `AGENTS.md` 及 `workspace_config.json`。本技能仅保留 **5 步执行流与命令清单**。

## 数据源双模式（以 `workspace_config.json` 的 `data_mode` 为准）

- **默认零门槛 Excel 模式（`data_mode: "excel"`）**：直接读取根目录 `汇总持仓.xlsx`（Sheet 1 `持仓明细` + Sheet 2 `账户现金`），无需配置任何外部券商 MCP 或付费密钥，联网走免费腾讯/新浪行情即可跑通全流程。
- **可选 MCP 直连模式（`data_mode: "mcp"`）**：由 `workspace_config.json` 的 `accounts` 列表定义各账本 `id_type` 与 `account_id`，通过投资账本 MCP 采集原始数据后生成标准快照。

## 5 步标准执行流

### Step 1：采数与预处理（支持轻量子代理时派发如 `flash` 模型执行，否则由主会话依次运行）
为避免主会话被大体积原始取数撑爆上下文，支持子代理的客户端可派发轻量子代理（如 `flash` 档位角色）执行以下命令并回执精简摘要；不支持子代理的客户端由主会话依次执行：
1. **Excel 模式**：跳过 MCP，直接执行 `python 工具/取数/snap_book.py --date <YYYYMMDD> --from-excel` 生成 `复盘与计划/账本快照/账本快照_<YYYYMMDD>.json`；
2. **MCP 模式**：按 `workspace_config.json` 的 `accounts` 列表调用 `promptAccountSelection` 与逐账本 `queryStockPosition`、`queryDayProfitSummary`、`queryMoneyHistory`、`queryPnlSummary`、`queryDayCalendarSummary`、`queryMonthCalendarSummary`，落盘 `数据快照/<日>/books_raw.json` 与 `pnl_calendar_raw.json`，再运行 `python 工具/取数/snap_book.py --date <YYYYMMDD>`；
3. 启用 `integrations.ifind_enabled` 时可于周五加跑 `python 工具/取数/ifind.py --all`；
4. 运行 `python 工具/取数/daily_prep.py --date <YYYYMMDD> --sync-pool`；
5. **回执 ≤300 字**：数据模式、`snap_book` 结果、成交笔数与冲突、`daily_prep` 告警数与摘要路径。

### Step 2：主会话极简阅读（≤6.5 KB）
仅读 `数据快照/<日>/复盘核心摘要.md`（3～5 KB）与 `复盘与计划/今日复盘/_最新交接速览.md`（≤1.5 KB）；仅在摘要报异常时局部下钻。**严禁整文件读 `复盘数据包.json`、历史 HTML、`template.html`、`操作记录.md`**。

### Step 3：产出 `数据快照/<日>/review_analysis.json`（4～6 KB）
填写 `hero_title`、`user_operation_raw`、`reverse_repo_status`（涉逆回购必含「待确认」）、`ch0_verdict`（大盘用符号，涨/跌%留给总资产口径）、`ch0_verdict_pts`、`ch2_*`、`ch7_score`（含五层责任 ≥400 字）、`ch8_attribution`（当前持仓全量）+ `ch8_five_steps`（≥1,100 字）、`ch13_tomorrow_watch`、`extra_unverified`。

### Step 4：确定性渲染 ＋ 双门禁（0 FAIL）
```powershell
python 工具/render_daily_review.py --date <YYYYMMDD>
python 工具/plan_lint.py
python 工具/review_lint.py 复盘与计划/今日复盘/今日复盘_<YYYYMMDD>.html
```
验收统一跑默认模式（不加 `--verbose`），有 FAIL 修正重跑至 0 FAIL。

### Step 5：轻量沉淀与交付
- `操作记录.md` 仅用 `write_file(Append=true)` 尾部追加当日一段；
- 聊天给出简明结论（总资产、当日盈亏与双口径、执行评价、贴脸/过期提醒）及 HTML 链接。
