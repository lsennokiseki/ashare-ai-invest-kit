---
trigger: model_decision
description: 工作区目录结构与关键文件索引（当前生效计划总表、变更日志、已实现盈亏台账、取数脚本、lint校验器、方法论与示例路径）。查找项目文件或核对唯一权威源时读取。
---

## 四、关键文件索引

> **📂 目录结构（找文件先看这里）**
> - **根目录核心**：`AGENTS.md`（常驻核心红线与路由）、`workspace_config.example.json` / `workspace_config.json`（工作区账本/风控/阈值配置）、`汇总持仓.xlsx`（Excel 默认持仓数据源）、`操作记录.md`、`建仓候选观察池.md`、`投资研究Agent系统_方法论文档.md`、`README.md`
> - **`复盘与计划/`**：`今日复盘/`、`账本快照/`、`止盈止损计划/`（含 `当前生效计划_总表.md`、`变更日志.md`、`持仓退出标准_六类机制总表.md`）、`候选池跟踪清单.md`、`想买登记簿.md`、`已实现盈亏台账.md`
> - **`工具/`**：`config_loader.py`（配置加载）、`privacy_audit.py`（隐私与合规审计）、`plan_lint.py`、`review_lint.py`、`agents_lint.py`、`render_daily_review.py`、`render_report.py`、以及 **`工具/取数/`**（`snap_book.py`、`daily_prep.py`、`daily_prep_ext.py`、`fetch.py`、`derive.py`、`ifind.py`、`fuyao.py`、`report_lint.py`、`trading_calendar.py`、`hf_freq.json`）
> - **`方法论/`**：`投资方法论_固化手册.md`、`买入三档纪律_规则_20261104.md`、`双闸门适用边界与分类型入场标准_20260912.md`、`工具说明/`（含 `数据取数规范.md`、`iFinD指标名对照表.md`、`同花顺两套数据接口对照.md`、`分红可持续性核查表.md`、`投资账本MCP_接入说明.md` 等）
> - **`examples/`**：`今日复盘_示例.html`、`公司研究报告_示例.html`
> - **`数据快照/`**：每日行情、预处理包与中间缓存目录（已纳入 `.gitignore`）

### 核心文件说明

- `workspace_config.example.json` / `workspace_config.json` — **工作区唯一配置中心**：定义 `data_mode`（`excel` / `mcp`）、`accounts` 列表、`risk_controls`（如 `cash_floor_wan`、`closed_positions`）、`exposure_groups`、`trailing_stops`、`time_exits`、`hf_monitor`、`lint_thresholds` 与 `integrations`。缺失 `workspace_config.json` 时由 `工具/config_loader.py` 自动回退读取示例配置。
- `汇总持仓.xlsx` — **零门槛默认账本源**：包含 Sheet 1 `持仓明细` 与 Sheet 2 `账户现金`，配合 `python 工具/取数/snap_book.py --date YYYYMMDD --from-excel` 生成标准化账本快照。
- `操作记录.md` — **复盘期操作流水**：记录成交、挂单与关键决策，每日复盘仅尾部追加（禁止整文件读取）。
- `复盘与计划/候选池跟踪清单.md` — **候选池防遗忘总表**：`§〇` 为全池状态表（A 已持仓 / B 活跃 / C 远期归档），`§〇之二` 为待裁决登记；**每日复盘步骤 6 逐只巡检**。
- `复盘与计划/想买登记簿.md` — **想买登记与“错过”取证台账**：承载规则真身（R-悔-1～3 ＋ 基准价三条禁令 ＋ 回看口径）与 `§三` 主表；每次表达买入意愿即登记一行，T+20 交易日由 `daily_prep.py` 自动带出回看。
- `复盘与计划/止盈止损计划/当前生效计划_总表.md` — **全组合档位的唯一权威（活文档）**：含 `§1.0` 标的编号对照表、`§一` 持仓档位主表（`.B` 买入 / `.S` 止盈 / `.T` 止损或移动保护 / `.R` 复核线）、`§二` 在架委托单、`§三` 买入七条规则＋四把锁＋卖出纪律、`§三之五` 当前有效豁免表（四要素登记处）、`§四` 资金状态、`§五` 待办唯一清单、`§六` 永久立场、`§七` 变更指向。**改计划＝改本表对应行 ＋ 追加 `变更日志.md` ＋ 跑 `plan_lint.py`**。
- `复盘与计划/止盈止损计划/变更日志.md` — **计划变更的“为什么”（只追加、不改历史）**：记录改了什么、为什么、依据与影响条款。
- `复盘与计划/止盈止损计划/持仓退出标准_六类机制总表.md` — **六类退出机制（活文档）**：一票否决、逻辑 L1–L3、证伪线、止盈、止损、时间出口。
- `复盘与计划/已实现盈亏台账.md` — **已实现盈亏唯一权威**：`已实现 ＝ Σ卖出 − Σ买入 − 手续费 − 红利税 ＋ Σ派息`，禁止用账面冲减单位成本倒推（见 `数据取数规范.md` 硬规则 24）。
- `工具/plan_lint.py` — **计划总表自检器**：动态解析 `§1.0` 对照表，核验档位单调性与方向、`closed_positions` 隔离、豁免四要素与授权总额对账、在架委托单与待办双向覆盖。
- `工具/review_lint.py` — **复盘 HTML 自检器**：按 `workspace_config.json` 的 `lint_thresholds` 动态校验表格列数、`<details>` 折叠规范与 `.fold-meta`、驾驶舱三卡、章节字数下限、落盘溯源（16a–16d）。
- `工具/取数/snap_book.py` — **账本快照写入器**：支持 `--from-excel` 与 MCP 两种输入，执行三项硬校验（账本齐全、总资产等于各账本相加、账内自洽）后落盘 `复盘与计划/账本快照/账本快照_<日>.json`。
- `工具/取数/fetch.py` — **免费行情与巨潮财报出口**：`quote`、`index`、`kline`、`div`、`fin`、`report`；自动落盘 `数据快照/YYYYMMDD/`。
- `工具/取数/ifind.py` / `工具/取数/fuyao.py` — **可选进阶数据源适配器**：分别对接同花顺 iFinD MCP 与 fuyao API，未配置凭据时优雅降级提示，密钥不入仓。
- `工具/取数/derive.py` / `工具/取数/report_lint.py` / `工具/render_report.py` — **深度研究工具链**：派生估值指标与反向 DCF 计算 → 研究报告数值自检 → 两层折叠 HTML 渲染。
- `工具/取数/trading_calendar.py` — **A 股交易日历**：基于上证指数日K反推真实交易日并落盘 `trading_days_2026.json`。
- `.dsh/skills/` — **技能根目录**：含 `daily-review`、`portfolio-sweep`、`stock-screener`、`research-company`、12 个专业研究/跟踪技能与 `ifind-finance-data`。
- `.agents/` & `.codex/agents/` — **多客户端适配层**：规则分册、12 个自定义 Agent 定义（Markdown 与 TOML 两套）及 `web-search` 技能。
