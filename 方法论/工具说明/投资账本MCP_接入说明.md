# 投资账本 MCP 接入说明（可选进阶适配器）

> **说明**：本仓库默认采用 **零门槛 Excel 模式（`data_mode: "excel"`）**，无需配置本文件即可完整运行每日复盘。仅当您希望直连同花顺投资账本 MCP 自动同步个人实盘账本时，参考本指南配置并将 `workspace_config.json` 的 `data_mode` 切换为 `"mcp"`。

---

## 一、这套连接是怎么搭的

服务端 `https://tzzb.10jqka.com.cn/mcp` 要求 **OAuth 2.1** 授权（直接请求会返回 401 + `WWW-Authenticate: Bearer` 质询头）。
客户端自带的 MCP 插件通常只支持 `stdio` 和静态 headers 的 streamable-http，**没有内置 OAuth 流程**——实际做法是加一层本地桥接：

```
AI 客户端 MCP 插件(stdio) → tzzb-bridge.mjs → HTTPS + Bearer → tzzb.10jqka.com.cn/mcp
```

`tzzb-bridge.mjs` 负责三件事，配置一次长期有效：

1. 注入 `Authorization: Bearer <access_token>`；
2. `access_token` 临近过期时用 `refresh_token` 自动续期（服务端令牌有效期约 299 秒）；
3. 服务端会话被丢弃（返回 404 `Session not found`）时自动重建会话并重放请求。

## 二、文件位置约定

> 请将桥接脚本与 OAuth 凭证放在用户主目录 `~/.dsh/tzzb/`（即 `<YOUR_HOME>/.dsh/tzzb/`）下，**严禁放入本仓库目录或提交至 Git**。

| 文件 | 作用 |
|---|---|
| `<YOUR_HOME>/.dsh/profiles/desktop/cordis.patch.yml`（或 `.agents/mcp_config.json`） | 客户端持久化配置，参考仓库内 `.agents/mcp_config.example.json` |
| `<YOUR_HOME>/.dsh/tzzb/tzzb-oauth.json` | OAuth 客户端注册信息 + access_token / refresh_token（权限 600） |
| `<YOUR_HOME>/.dsh/tzzb/tzzb-bridge.mjs` | stdio ⇄ HTTPS 桥接，含自动续期与会话重建 |
| `<YOUR_HOME>/.dsh/tzzb/tzzb-auth.mjs` | 授权脚本（重跑即可重新授权，会复用已注册的 client_id） |
| `<YOUR_HOME>/.dsh/tzzb/tzzb-probe.mjs` | 自检：握手 + 列出工具 + 调一个工具 |
| `<YOUR_HOME>/.dsh/tzzb/tzzb-bridge.log` | 桥接运行日志（续期、会话重建记录） |

配置示例（参考 `.agents/mcp_config.example.json`）：

```json
{
  "mcpServers": {
    "tzzb": {
      "command": "node",
      "args": ["<YOUR_HOME>/.dsh/tzzb/tzzb-bridge.mjs"],
      "cwd": "<YOUR_HOME>/.dsh/tzzb",
      "timeoutSeconds": 135
    }
  }
}
```

## 三、工具名

服务端提供 15 个只读工具（授权 scope 为 `tools.read`，只能查询、不能下单或写入）：

- `promptAccountSelection` —— 列账户 ID 与类型（`manualId` / `fundKey` / `fundId` / `custId`）
- `queryStockPosition` —— 股票持仓与账户级资产
- `queryPnlSummary`、`queryDayProfitSummary`、`queryMonthCalendarSummary`、`queryDayCalendarSummary`
- `queryMoneyHistory`、`queryStockMarketRemark`、`queryClearedPosition`
- `queryFundAccount`、`queryFundHoldingReturns`、`queryFundSummaryHistory`、`queryFundConfirmNav`、`queryFundFeeRate`
- `queryAssetChangeSummary`

## 四、什么情况下要重新授权

- `refresh_token` 失效（长期不用、账号改密、服务端清理）：桥接日志出现 `refresh failed` 或工具调用报错。处理：重跑 `node <YOUR_HOME>/.dsh/tzzb/tzzb-auth.mjs`，在浏览器点授权即可。
- 换了账户：同上，重新授权一遍。

## 五、复盘取数 SOP

### 5.1 多账本配置驱动

不同券商账户在投资账本中可能对应不同分组（如普通手工账本 `manualId`、同步券商账本 `fundKey`）。请在个人 `workspace_config.json` 的 `accounts` 数组中逐一登记，脚本会动态读取并逐账本相加：

```json
"accounts": [
  {
    "code": "ACC1",
    "name": "主券商账户",
    "id_type": "manualId",
    "account_id": "0000001",
    "has_day_profit_api": true
  },
  {
    "code": "ACC2",
    "name": "辅助账户",
    "id_type": "fundKey",
    "account_id": "0000002",
    "has_day_profit_api": false
  }
]
```

### 5.2 每次复盘的调用顺序

1. `promptAccountSelection` → 账本清单 ＋ `lastSyncTime`（**只登记，不作阻断**）；
2. `queryStockPosition`（逐账本）→ 持仓明细 ＋ 账户级资产；
3. `queryDayProfitSummary`（逐账本，`date=当日`）→ 当日逐品种盈亏；
4. `queryMoneyHistory`（逐账本，起止日＝当日）→ 当日成交／派息；
5. `queryPnlSummary`（逐账本）→ 区间盈亏 ＋ 每日净值与当日盈亏；
6. `queryDayCalendarSummary`／`queryMonthCalendarSummary` → 周/月/年累计。

### 5.3 返回结构要点（避坑指南）

- **`queryDayProfitSummary`** → `{ profitlossCode: { columns, rows } }`。`rows` 是值数组的数组，且 `profitloss` 会出现科学计数法字符串（如 `-3.6E+2`），需先转浮点再求和。
  - **已知特性**：部分 `fundKey` 类同步账户该接口逐只当日盈亏恒为 0（`has_day_profit_api: false`）。替代算法（**资金流调整**）：
    `当日盈亏 = 今日市值 − 上一交易日市值 − 当日净流入（买入金额 − 卖出金额）`
    反算合计须与 `queryPnlSummary` 的 `dailyProfitLoss` 对平（容差 ≤ 0.5 元）。
- **`queryStockPosition`** → 账户级 `availableFunds／totalMarketValue／totalAsset／totalLiability／positionRatio` ＋ `holdings[]`。
- **总资产唯一口径**：`queryStockPosition.totalAsset`（含现金），禁止用「市值 ÷ 仓位占比」反算。
- **周/月/年累计**：严禁直接引用持仓行里的 `weekProfit`/`monthProfit`/`yearProfit`，一律由日历接口逐日/逐月累加。
- **`availableFunds` 与逆回购**：若账户存在国债逆回购等账本外操作，须在复盘数据确认栏明确标注「待确认」。

## 六、授权寿命与保活

- `access_token` 有效期约 300 秒，由 `tzzb-bridge.mjs` 自动续期；
- `refresh_token` 每次刷新轮换；若长时间未用可能导致失效，可配置每日定时刷新脚本（如 `tzzb-keepalive.mjs`）或到期后重跑 `node <YOUR_HOME>/.dsh/tzzb/tzzb-auth.mjs` 重新授权；
- 每次复盘落盘 `复盘与计划/账本快照/账本快照_YYYYMMDD.json`（通过 `工具/取数/snap_book.py` 自动生成并执行三条硬校验），以保证次日资金流反算链不断档。
