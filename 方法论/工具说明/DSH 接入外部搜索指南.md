# DeepSeek Harness 接入外部搜索指南（DuckDuckGo / Browser）

> **✅ 最终方案：Browser(Bing) —— 大陆网络下唯一实际可用（headless，无窗口）。**
> 已完成的部署（2026-08-14）：
> - `web-search` skill 已放入 `.agents/skills/web-search/SKILL.md`（DSH 已自动发现）；
> - `@playwright/mcp` 已全局安装，并在 `cordis.patch.yml` 注册为 `mcp-playwright`（`--headless --browser msedge`，**不弹窗**）；
> - headless Edge + Bing 搜索已实测可用（headless 启动、返回 10 条结果）。
> **剩余最后一步：重启 DSH**，让 `mcp__playwright__*` MCP 工具注入会话工具集。重启后 agent 即可用 `mcp__playwright__browser_navigate` 走 Bing 搜索。
>
> **关于 DuckDuckGo（第一方案）：** `dsh-web-search-duckduckgo-bundle` 已安装、`searchProvider` 已指向 `duckduckgo`，但**大陆网络下 DuckDuckGo 被阻断（连不上）**，实际不可用。保留配置，若日后有代理/别国网络可在 patch 里给 duckduckgo 配 `proxy` 启用；如需回滚它：`dsh plugin --profile web remove @deepseek-ai/dsh-web-search-duckduckgo-bundle` + 清掉 `cordis.patch.yml` 里 `searchProvider` 覆盖。

> 适用场景：DSH 用 **opencodego 中转**（非 DeepSeek 官方 API）运行时，官方 `web_search` 报"余额不足 / 不可用"。
> 原因：DSH 内置搜索 provider 是 `@deepseek-ai/dsh-web-search-deepseek`，它通过 **DeepSeek 官方 Anthropic 兼容端点**（`api.deepseek.com/anthropic/v1`）发起带 `web_search` 工具的原生模型调用。opencodego 中转提供模型，但**不提供官方 web-search 服务的额度**，所以这条通道死亡。
> 解决：接入第三方、不依赖官方 API 的搜索 provider（如 DuckDuckGo / 浏览器搜索插件）。
> 编制：2026-08-14。**以下操作需要在【有外网】的 DSH 运行环境执行**（本文写的机器/沙箱无外网，只能给出准确步骤，不能替你安装）。

---

## 一、原理：DSH 的搜索 seam

DSH 的 **`ctx.web`** 是统一的 web 能力层（search + fetch），通过 **provider 注册表**管理：

| 包 | 作用 |
|---|---|
| `@deepseek-ai/dsh-web` | seam 本身：provider 注册表、选择策略、`search()`/`fetch()` |
| `@deepseek-ai/dsh-web-search-deepseek` | 默认搜索 provider（走官方 API）→ opencodego 下不可用 |
| **`qwased/dsh-web-search-duckduckgo`** | 第三方搜索 provider（DuckDuckGo，不依赖官方 API） |
| **`qwased/dsh-web-search-browser`** | 第三方搜索 provider（浏览器引擎） |
| `@deepseek-ai/dsh-tool-web` | 模型侧 `web_search` / `web_fetch` 工具，调用 `ctx.web` |

**Provider 选择规则**（`ctx.web` auto-select / 显式配置）：
- 显式配置 provider id：`searchProvider` 配置项，或环境变量 `$DSH_WEB_SEARCH_PROVIDER`；
- 未配置且恰好一个可用 provider → 自动选中它；
- 多个 → `WEB_PROVIDER_AMBIGUOUS`；无 → `WEB_PROVIDER_UNAVAILABLE`。

当前只有 deepseek 一个 provider → 被自动选中 → 调用官方端点 → opencodego 下失败。

**接入 DuckDuckGo 的目标**：把 duckduckgo 包注册进 `ctx.web` 并设为 `searchProvider`，让 `web_search` 改走 DuckDuckGo。

---

## 二、接入步骤（在有外网的 DSH 环境执行）

### 前置
- DSH 已安装并能正常运行（opencodego 已配好）。
- 机器有外网（可 `git clone` / `pnpm add`）。
- 两个第三方包源码：`https://github.com/qwased/dsh-web-search-duckduckgo`、`https://github.com/qwased/dsh-web-search-browser`（先从 GitHub 获取本地或发布到私源）。

### 步骤 1：安装插件到 DSH profile
在 DSH 的 web profile 里安装这两个包（二选一，或都装）：

```sh
# 若发布到了 npm / 有本地包
dsh plugin --profile web add dsh-web-search-duckduckgo dsh-web-search-browser

# 或手动放入 profile 的 node_modules
# 把两个仓库 clone 下来，按各自 README 的安装方式加入 profile
```

> 第三方包通常未发布到官方 npm，可能需要 `git clone` 后用 `pnpm link` / 本地路径添加，或发到自己的私有 registry。以仓库 README 为准。

### 步骤 2：在 `cordis.patch.yml` 注册 provider
编辑 `~/.dsh/profiles/web/cordis.patch.yml`（当前为空 `[]`），加入 provider 注册 entry。参照内置 deepseek 的写法（`- id / name / config`），把 duckduckgo 挂上：

```yaml
# 追加到 profile：注册 DuckDuckGo 搜索 provider
- id: web-search-duckduckgo
  name: dsh-web-search-duckduckgo
  config:
    # 按插件的 config schema 填写（例如是否需代理、超时等，见其 README）
```

> 若想同时保留 deepseek 并在出网时回落，可在测试前先**禁用默认 deepseek provider**，避免自动选中它：在 patch 里给 `web-search-deepseek` 加 `disabled: true`，或直接显式指定 provider（见步骤 3）。

### 步骤 3：指定 search provider（关键）
在 patch 或环境里把 `searchProvider` 设为 duckduckgo，让选择策略指向它（否则多个 provider 会 `AMBIGUOUS`）：

```yaml
# 方式 A：写在 cordis.patch.yml 的 web 配置里
- id: web
  name: '@deepseek-ai/dsh-web'
  config:
    searchProvider: duckduckgo   # provider id，以插件实际注册的 id 为准
```

```sh
# 方式 B：环境变量（等价）
set DSH_WEB_SEARCH_PROVIDER=duckduckgo
```

> ⚠️ provider id 要用插件**运行时注册的 id**（`registerSearchProvider({ id: ... })` 里的值）。以 `dsh-web-search-duckduckgo` 源码/README 里声明的 id 为准，可能不是包名。

### 步骤 4：重启 DSH
改完 profile 配置后需 **重启 DSH web**（`dsh web` / 重启进程），让新 provider 加载并生效。

### 步骤 5：验证
在会话里调用 `web_search`，观察：
- 不再报"余额不足 / 网络错误"；
- 返回 DuckDuckGo 的 `sources[]`（url/title/snippet）。

若仍失败，看 DSH 宿主日志里的 `WebError` 码：
- `WEB_PROVIDER_CONFIGURED_MISSING` → provider id 写错
- `WEB_PROVIDER_CONFIGURED_UNAVAILABLE` → provider 已注册但 `available()` 为 false（缺凭证/配置）
- `WEB_PROVIDER_AMBIGUOUS` → 没指定 searchProvider，且不止一个可用 provider
- `WEB_PROVIDER_UNAVAILABLE` → 没有任何可用 provider

---

## 三、备选方案

| 方案 | 说明 | 适合 |
|---|---|---|
| **A. DuckDuckGo 插件**（推荐） | 免费、不依赖官方 API | opencodego 用户 |
| **B. Browser 搜索插件** | 走浏览器引擎，可能更全 | 有浏览器环境的机器 |
| **C. 给 DeepSeek 官方搜索充值** | 保留 `dsh-web-search-deepseek`，开通官方 web_search 额度 | 官方 API 用户（你不是） |
| **D. 换 Exa / Perplexity provider** | DSH 官方还内置 `dsh-web-search-exa`、`dsh-web-search-perplexity`，它们走各自官方端点，opencodego 下也可用（需对应 API Key） | 有 Exa/Perplexity 账号 |

> 方案 D 提示：DSH 官方包清单里有 `dsh-web-search-exa` 和 `dsh-web-search-perplexity`（我已在 seam 文档确认）。如果这两个包已随 DSH 发布（`@deepseek-ai/dsh-web-search-exa` 等），只需在 patch 里启用它们 + 配对应 API Key + 设 `searchProvider`，可能比装第三方 DuckDuckGo 更省事——前提是你有 Exa/Perplexity 的 key。

---

## 四、本环境为什么装不了（诚实说明）

撰写本文时，我的运行沙箱**完全没有外网 TCP 出站**（连 `8.8.8.8:443`、`github.com`、`duckduckgo.com` 全部不可达），且我无法操作 DSH 宿主进程的插件加载/重启。因此：
- 无法替你下载 `qwased` 的两个仓库；
- 无法替你 `dsh plugin` 安装；
- 无法热切换当前会话的 `web_search` 路由。

**请在有外网的 DSH 环境按本文执行**，或告诉我你那边能否出网，我们可以一步步排查。

---

*⚠️ 本指南基于 DSH 0.1.0-rc.6 的 `ctx.web` seam 文档（`@deepseek-ai/dsh-web`）与 `dsh-web-search-deepseek` 实现撰写；第三方插件的确切 pkg name / provider id / config schema 以 `qwased` 仓库的 README 为准。*
