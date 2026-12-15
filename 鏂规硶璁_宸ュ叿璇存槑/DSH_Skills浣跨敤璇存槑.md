# DeepSeek Harness Skills 使用说明

> 本文件说明固化到 DeepSeek Harness 的投资研究技能包。
> 固化日期：2026-08-14｜来源：`.claude/`、`.codex/`、`.agents/` 下的既有 Agent 与 Skill。
> 存储位置：`.dsh/skills/`（DSH 项目级 rank 100，最高优先级）。

---

## 一、这套技能是什么

DeepSeek Harness 有一套 **skill 机制**：把可复用的指令集放到 `.dsh/skills/<名称>/SKILL.md`，模型就能在会话中**按需自动加载**这些指令，而不必每次把完整工作流粘贴进对话。

本项目原本由 **Claude Code**（`.claude/agents/`）和 **Codex**（`.codex/agents/`）生成了一套"投资研究 Agent"体系（12 个深度分析角色）+ 一个"每日复盘"Skill，外加一个**"一句话入口"**（`帮我研究一下XXX`，调度这 12 个角色）。由于 DSH 只扫描 `.dsh/skills`、`.agents/skills` 等目录，且 skill 名称必须是英文 kebab-case，这些资产 DSH 原本识别不到——本次已全部固化为 DSH 原生 skills，共 **14 个**（12 个角色 + 每日复盘 + `research-company` 一句话入口）。

**原 `.claude/`、`.codex/`、`.agents/` 文件一律未动**，Claude Code / Codex 仍可照常用；DSH 用的是这份独立副本。

---

## 二、技能清单与用途

| Skill 名 | 中文名 | 用途 / 解决什么问题 | 常见触发词 |
|:---|:---|:---|:---|
| `research-company` | 一键研究入口 | **一句话研究公司基本面**："帮我研究一下 XXX"→ 自动调度事实/财务/行业/估值/催化剂/风控/综合全部角色，出完整报告；也支持"快速看看"轻量简报 | 研究 / 帮我研究 / 调研 / 快速看看 / 公司基本面 |
| `daily-review` | 每日复盘 | 收盘后读取 `汇总持仓.xlsx`（或可选 MCP 账本）+ 用户操作说明，对照止盈止损计划计算触发距离、评价执行，输出 `今日复盘_YYYYMMDD.html` | 复盘 / 每日复盘 / 帮我复盘 |
| `fact-finder` | 事实挖掘师 | 提取可验证的基本面事实，区分"事实 vs 预期"，只输出客观信息 | 挖掘事实 / 事实清单 / 基本面事实 |
| `financial-doctor` | 财务体检师 | 财务健康检查与价值陷阱排雷（四步排雷法、盈利/资产/现金流诊断） | 财务体检 / 财务健康 / 排雷 |
| `industry-analyst` | 行业分析师 | 行业周期定位、竞争格局、景气度判断 | 行业分析 / 行业定位 / 竞争格局 |
| `valuation-analyst` | 估值定价师 | 多维度估值（历史分位/同行对比/成长性匹配）、情景估值矩阵、安全边际 | 估值分析 / 估值报告 / 合理价格 |
| `catalyst-analyst` | 催化剂分析师 | 识别成长驱动与潜在股价催化剂、预期差 | 催化剂 / 成长驱动 / 预期差 |
| `risk-officer` | 风控官 | 反方论证、列示亏损情景、构建证伪清单（与 catalyst-analyst 交叉验证） | 风控 / 风险检查 / 挑刺 / 反面论证 / 证伪 |
| `master-synthesis` | 综合统筹官 | 整合研究阶段 6 个 Agent 输出，生成完整可执行的深度研究报告 | 深度研究报告 / 综合报告 / 研究报告 |
| `monthly-monitor` | 月度跟踪官 | 季报间跟踪高频数据（价格/经营/资金面），提前感知变化 | 月度跟踪 / 月度报告 / 高频数据 |
| `quarterly-reviewer` | 季报体检官 | 季报后核对"预期 vs 实际"，验证核心假设是否仍成立 | 季报体检 / 财报验证 / 预期对比 |
| `falsification-trigger` | 证伪触发器 | 逐条核对证伪清单，触发即执行，不被情绪左右 | 证伪 / 证伪检查 / 证伪清单 |
| `catalyst-tracker` | 催化剂进度官 | 跟踪催化剂兑现/延期/证伪进度、催化密度 | 催化剂进度 / 兑现跟踪 |
| `portfolio-synthesizer` | 持仓统筹官 | 整合跟踪类 Agent 报告，更新持仓逻辑日记，输出行动指令 | 持仓检查 / 持仓统筹 / 持仓逻辑日记 |

> **研究流程**（`master-synthesis` 统筹）：fact-finder → financial-doctor → industry-analyst → valuation-analyst → catalyst-analyst → risk-officer
> **跟踪流程**（`portfolio-synthesizer` 统筹）：monthly-monitor → quarterly-reviewer → falsification-trigger → catalyst-tracker

---

## 三、怎么用（三种方式）

### 1. 直接说关键词（最常用）
在会话里提到对应触发词，模型会自动加载对应的 skill 并按其指令执行。例如：
- "**帮我研究一下 XXX**" → 加载 `research-company`，一句话启动完整研究流程（你的老入口）
- "帮我快速看看 XXX，就出2页简报" → 加载 `research-company` + 轻量模式
- "复盘" → 加载 `daily-review`
- "研究一下某公司的财务健康和风险" → 加载 `financial-doctor` + `risk-officer`
- "每月跟踪下这几个持仓的高频数据" → 加载 `monthly-monitor`

### 2. 明确点名 skill
直接说 skill 名或中文名要求使用，例如：
- "用月度跟踪官给我跑一遍某周期标的"
- "调用 risk-officer 看看这笔持仓的风险"

### 3. 组合多角色（深度研究 / 持仓跟踪）
让模型按流程依次调用多个 skill。例：
> "调研某公司：先挖掘事实，再做财务体检、行业定位、估值，最后统筹成研究 + 风控对照。"
> "对持仓做一次综合检查：月度跟踪 + 证伪核对 + 催化剂进度，最后给行动指令。"

---

## 四、文件结构

```
.dsh/skills/
├── research-company/SKILL.md   ← 一句话研究入口（调度下列全部角色）
├── daily-review/SKILL.md
├── fact-finder/SKILL.md
├── financial-doctor/SKILL.md
├── industry-analyst/SKILL.md
├── valuation-analyst/SKILL.md
├── catalyst-analyst/SKILL.md
├── risk-officer/SKILL.md
├── master-synthesis/SKILL.md
├── monthly-monitor/SKILL.md
├── quarterly-reviewer/SKILL.md
├── falsification-trigger/SKILL.md
├── catalyst-tracker/SKILL.md
└── portfolio-synthesizer/SKILL.md
```

每个 `SKILL.md` 格式：
```markdown
---
name: <kebab-case 英文名>   # DSH 强制要求，中文名会被丢弃
description: <一句话描述 + 触发词>   # 模型靠它判断何时加载
whenToUse: <适用场景>        # 可选
---
<body: 完整指令/工作流>
```

---

## 五、方法论架构（固化依据）

> 2026-08-14 更新：**固化的方式参考 `投资研究Agent系统_方法论文档.md`**。这套技能不只搬运了每个角色的指令，还把方法论文档定的**方法论**内联进了编排类 skill：

**一条主线**：先问事实 → 再问逻辑 → 再问风险 → 再问证伪。
- 固化在 `research-company`：研究的四步主线，每步对应一组角色。
- 例：①事实挖掘师＝先问事实；②③④⑤＝再问逻辑；⑥风控官＝再问风险；证伪清单贯穿。

**两个根基**：
- **一条主线**：先问事实 → 再问逻辑 → 再问风险 → 再问证伪（全流程）
- **四步排雷法**：②财务体检师的财务健康核查底座

**三个关键纪律**（固化进 `research-company` 与 `portfolio-synthesizer`）：
1. 从不单独使用一个 Agent（至少事实挖掘师 + 一个分析角色交叉）；
2. 证伪优先原则（每次研究必须产出证伪清单，否则判断不完整）；
3. 跟踪纪律原则（持仓期证伪触发只能按预设清单执行，不许临时改标准）。

**两大阶段·12 角色编排**（固化调用顺序）：
- 研究：①→②→③+④+⑤（可并行）→⑥→⑦；⑥须看到③④⑤输出；③④⑤互不依赖。
- 跟踪：⑧月度 / ⑨季报 → ⑩+⑪（可并行）→ ⑫持仓统筹。
- 接点：研究报告的 **⑩后续跟踪清单** = 连接研究→跟踪的"输入接口"（每月/每季/证伪/催化剂四类）。

**研究报告标准模板**（固化进 `master-synthesis`）：①一句话结论…⑩后续跟踪清单 共 10 项。

---

## 六、纪律框架（已固化进技能）

> 2026-08-14 更新：**所有研究 / 跟踪 / 复盘类 skill** 都已把工作区的决策纪律（来自 `AGENTS.md`）内联固化。它们在 DSH 中独立运行时同样遵守，不依赖外部文件：

- **研究入口** `research-company`：新增"必须参考工作区纪律框架"一节——涉及买入/调仓/换仓建议时，须结合用户已确认决定与交易画像（逆向低吸、波段出场），并遵守"计划是框架不是规则、不评判自主决策、不用事后目标评判先前决定"。
- **持仓统筹** `portfolio-synthesizer`：新增"纪律约束"段——输出的行动指令必须锚定最新版止盈止损计划、尊重已确认决定、不自行发明买/卖价、证伪须基于基本面而非股价。
- **每日复盘** `daily-review`：内联强化——数字以 CSV 为准并注明日期、计划是框架、不评判自主决策、不用事后目标评判先前决定。

**设计意图**：研究/跟踪结论必须是"落在你的纪律框架内的建议"，而不是脱离你持仓与目标的独立炒股判断；最终买卖决定权始终在你。

---

## 七、维护说明

- **改了这些 skill 的内容**：修改对应 `SKILL.md` 正文即可，DSH 会实时监听变化（watch 机制），下次会话立即生效，无需重启。
- **想加新 skill**：在 `.dsh/skills/` 新建 `<英文名>/SKILL.md`（frontmatter 含 kebab-case name + description）。
- **名称规则硬约束**：skill 名必须用小写字母/数字/连字符（如 `fact-finder`），不能用中文或空格，否则 DSH 直接忽略该 skill。
- **源文件备份**：`.claude/agents/*.md`、`.codex/agents/*.toml` 是原始版本，如需回看历史或同步更新可对照。

---

*⚠️ 本说明为 DeepSeek Harness 技能包的使用手册，所有 skill 均为投资研究辅助决策支持，不构成投资建议。
