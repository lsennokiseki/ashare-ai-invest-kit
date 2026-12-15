# ashare-ai-invest-kit

> **面向个人投资者的 A 股 AI 投研与每日收盘复盘 Starter Kit**  
> 12-Agent 投研与持仓跟踪体系 · 确定性每日复盘五步流水线 · 双门禁纪律自检 · 零门槛纯免费 Excel 模式开箱即用

> **⚠️ 免责声明（非投资建议）**：本项目仅提供个人投资研究方法论、数据工程流水线与 AI 协作规则模板，不构成任何证券买卖建议或收益承诺。所有示例组合（`汇总持仓.xlsx`、`当前生效计划_总表.md` 及 `examples/` 示例报告）均基于公开行情或虚构仓位演示。投资有风险，最终买卖决策权与责任均由使用者本人承担。

---

## 一、核心特性

- **零门槛开箱即跑（默认 Excel + 免费行情）**：无需付费金融终端或券商接口，仅靠一份本地 `汇总持仓.xlsx` + 腾讯/新浪/东方财富/巨潮免费公开接口，即可跑通账本快照聚合、行情交叉校验、持仓距离计算与 15 章护眼复盘看板生成。
- **12-Agent 投研与跟踪体系**：
  - **建仓研究组（7 个角色）**：`fact-finder`（基本面事实）、`financial-doctor`（财务排雷）、`industry-analyst`（行业竞争格局）、`valuation-analyst`（情景估值）、`catalyst-analyst`（成长催化）、`risk-officer`（反方挑刺）、`master-synthesis`（综合统筹报告）。
  - **持仓跟踪组（5 个角色）**：`monthly-monitor`（高频数据）、`quarterly-reviewer`（季报核验）、`falsification-trigger`（证伪触发监控）、`catalyst-tracker`（催化兑现跟踪）、`portfolio-synthesizer`（持仓统筹指令）。
- **确定性每日复盘五步流**：由脚本完成所有算术与汇总（`snap_book.py` → `daily_prep.py` → `render_daily_review.py`），AI 主会话只读极简摘要（`复盘核心摘要.md`）并输出研判 JSON（`review_analysis.json`），杜绝大模型幻觉算错数字。
- **双门禁 + 隐私审计守护**：
  - `plan_lint.py`：18 项计划总表自检（档位单调性、S/T 方向、授权总额、豁免四要素、待办双向覆盖、跨章节同价）。
  - `review_lint.py`：17 项复盘 HTML 自检（表格列数、折叠完整性、驾驶舱 vs 正文数字一致性、快照溯源、密度下限）。
  - `agents_lint.py`：规则文件体积与核心锚点联合体检。
  - `privacy_audit.py`：开源发布前 7 类隐私/凭据/实盘词强制拦截扫描器。

---

## 二、示例效果预览

仓库内 `examples/` 目录内置两份由 Demo 流水线真实生成的离线 HTML 成品，可直接用浏览器打开查看（支持清雅浅色 / 护眼暖纸 / 柔和深色三主题切换与折叠打印）：

- [今日复盘看板示例（15 章护眼看板）](examples/今日复盘_示例.html)
- [公司深度研究报告示例（长江电力 · 公开财务数据）](examples/公司研究报告_示例.html)

---

> **🚀 不会写代码？直接把整个项目交给你的 AI（推荐入口）**  
> 本仓库内置了写给 AI 的接手引导手册《[启动说明书.md](启动说明书.md)》。你只需要在 AI 客户端中打开本目录，复制下面这句话发给 AI，它就会自动体检环境、问答式帮你建立个人持仓与计划，并教会你平时怎么用：  
> **`我刚下载了这个项目，请先阅读根目录的《启动说明书.md》，帮我检查运行环境、带我初始化我的个人投资组合，并教会我平时怎么用自然语言和你配合。`**

---

## 三、3 分钟快速上手（纯免费 Excel 模式）

### 1. 安装依赖

推荐使用 Python 3.10+（核心复盘流程仅依赖 `openpyxl` 与 `requests`；渲染公司研报 HTML 需额外安装 `markdown`）：

```bash
pip install -r requirements.txt
```

### 2. 准备配置文件（可选）

开箱直接运行会自动回退加载 `workspace_config.example.json`。如需自定义你的账户名、保留现金底线或风控分组，可复制一份本地私有配置（已被 `.gitignore` 忽略，不会被提交）：

```bash
cp workspace_config.example.json workspace_config.json
```

编辑 `汇总持仓.xlsx`（包含 `持仓明细` 与 `账户现金` 两张 Sheet）及 `复盘与计划/止盈止损计划/当前生效计划_总表.md` 后，即可按以下流水线运行。

### 3. 跑通每日复盘全链路

将 `<YYYYMMDD>` 替换为最近交易日（例如 `20261215`）：

```bash
# 1. 计划总表与规则门禁校验
python 工具/plan_lint.py
python 工具/agents_lint.py

# 2. 从 Excel 生成并校验标准账本快照
python 工具/取数/snap_book.py --date 20261215 --from-excel 汇总持仓.xlsx

# 3. 联网拉取免费行情、交叉校验并预处理复盘数据包与极简摘要
python 工具/取数/daily_prep.py --date 20261215 --sync-pool

# 4. 生成或让 AI 写入 数据快照/20261215/review_analysis.json 后，确定性渲染 15 章 HTML
python 工具/render_daily_review.py --date 20261215

# 5. 复盘交付门禁校验（必须 0 FAIL）
python 工具/review_lint.py 复盘与计划/今日复盘/今日复盘_20261215.html
```

---

## 四、架构与工作流说明

```text
  汇总持仓.xlsx / 账本 MCP
          │
          ▼  snap_book.py
  账本快照_YYYYMMDD.json ──┐
                           ├──▶ daily_prep.py ──▶ 复盘数据包.json + 复盘核心摘要.md
  当前生效计划_总表.md ────┘                            │
  （plan_lint.py 校验）                                 ▼ (AI 输出研判)
                                                review_analysis.json
                                                        │
                                                        ▼  render_daily_review.py
  review_lint.py (0 FAIL) ◀────────────────── 今日复盘_YYYYMMDD.html (15 章看板)
```

- **交易反人性规则**：内建「想买登记簿（R-悔-1～3）」与「三关两段入场标准」，要求先登记动心价、再判闸、禁止以盘中最低价作事后基准、禁止悔后期内加价追高。
- **方法论沉淀**：详见 `投资研究Agent系统_方法论文档.md` 与 `方法论/投资方法论_固化手册.md`。

---

## 五、多 AI 客户端适配（单一真源 · 按需自适配）

为避免多客户端配置各自演化导致过时，本仓库确立**唯一详细真源为 `AGENTS.md` + `.agents/rules/` + `.dsh/skills/`**：

| 目录 / 角色 | 定位 | 说明 |
|:---|:---|:---|
| **`AGENTS.md` + `.agents/rules/`** | 规则真源 | 全局工作约束、复盘规范、想买防追高纪律与索引 |
| **`.dsh/skills/`** | 技能与 12-Agent 唯一真源 | 包含 `daily-review`、`research-company`、`portfolio-sweep`、`stock-screener`、`ifind-finance-data` 及全部 12 个角色详细指令 |
| **`.agents/agents/` 与 `.codex/agents/`** | 精简路由壳 | 已统一收口为指向 `.dsh/skills/<角色>/SKILL.md` 的薄路由壳，不再维护重复正文 |
| **其他客户端（Claude Code / Cursor / Windsurf / Cline 等）** | AI 自动适配 | 市面工具众多，无需作者逐一手工维护；只需把《[启动说明书.md](启动说明书.md)》顶部的“客户端自动适配提示词”发给你的 AI，即可自动生成精简入口指针 |

---

## 六、进阶数据源接入指南（可选）

默认配置 `integrations` 均为 `false`，全程不依赖任何收费接口或本地服务。如需挂载进阶数据源：

1. **投资账本 MCP（直连多账本快照）**：
   - 复制 `.agents/mcp_config.example.json` 为 `.agents/mcp_config.json`，将 `<YOUR_HOME>` 替换为本机用户目录；
   - 在 `workspace_config.json` 中设置 `"data_mode": "mcp"`、`"integrations": {"tzzb_mcp_enabled": true}`，并在 `accounts` 中填入各账本对应 `id_type` 与 `account_id`。详见 `方法论/工具说明/投资账本MCP_接入说明.md`。
2. **同花顺 iFinD（宏观/行业高频与智能选股）**：
   - 复制 `.dsh/skills/ifind-finance-data/config/mcp_config.example.json` 为 `mcp_config.json` 并填入个人 `auth_token`；
   - 设置 `"integrations": {"ifind_enabled": true}`，在 `hf_monitor.groups` 中配置 `"source": "ifind"` 跟踪项。
3. **fuyao 免费历史数据集（分红除息与长期财务）**：
   - 设置环境变量 `HITHINK_FINANCE_API_KEY` 并在 `workspace_config.json` 开启 `"fuyao_enabled": true`。

---

## 七、目录结构

```text
ashare-ai-invest-kit/
├── AGENTS.md                        # 工作区总控规范与永久立场模板
├── 启动说明书.md                    # 写给 AI 的接手初始化与用户上手引导 SOP
├── workspace_config.example.json    # 开源标准配置模板（账户/底线/暴露/高频/Lint 阈值）
├── requirements.txt                 # Python 最小依赖清单
├── 汇总持仓.xlsx                    # Demo 模拟持仓（3 只标的 · 两账本 · 30 万总资产）
├── 操作记录.md                      # Demo 成交与挂单流水示例
├── 建仓候选观察池.md                # Demo 候选池深度逻辑底稿
├── 投资研究Agent系统_方法论文档.md   # 12-Agent 系统设计总纲
├── examples/                        # 脱敏生成的示例 HTML（复盘看板 + 个股研报）
├── 工具/
│   ├── config_loader.py             # 统一配置加载器（自动回退示例配置）
│   ├── render_daily_review.py       # 15 章护眼复盘 HTML 渲染器
│   ├── render_report.py             # 公司深度研究报告 HTML 渲染器
│   ├── plan_lint.py                 # 计划总表 18 项自检门禁
│   ├── review_lint.py               # 复盘 HTML 17 项自检门禁
│   ├── agents_lint.py               # 规则与技能一致性门禁
│   ├── privacy_audit.py             # 开源隐私与版权红线扫描器
│   └── 取数/                        # snap_book / daily_prep / fetch / derive / trading_calendar 等
├── 复盘与计划/
│   ├── 止盈止损计划/                # 当前生效计划_总表.md、变更日志.md、六类机制总表
│   ├── 候选池跟踪清单.md            # 全池状态表与待裁决登记
│   ├── 想买登记簿.md                # 防追高取证台账
│   └── 已实现盈亏台账.md            # 清仓对账台账
├── 方法论/                          # 固化手册、三档纪律、双闸门边界与工具说明
├── .agents/                         # Rules + 12 Agents + MCP 示例 + web-search
├── .codex/agents/                   # Codex TOML Agent 配置
└── .dsh/skills/                     # 每日复盘、公司研究、扫池、选股等全套 Skills
```

---

## 八、开源协议

本项目基于 [MIT License](LICENSE) 开源。提交代码或分享定制配置前，请务必运行 `python 工具/privacy_audit.py` 确保未携带任何个人账户 ID、凭据或实盘隐私数据。
