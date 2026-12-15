# 贡献指南（Contributing Guide）

欢迎为 `ashare-ai-invest-kit` 提交 Bug 修复、新免费数据源适配器、或对复盘看板与 12-Agent 提示词进行改进。

## 一、贡献前必读（隐私与安全红线）

为了避免不小心把个人实盘信息推送到公开仓库，提交任何 Pull Request 前请务必确认：

1. **严禁提交私有配置与实盘快照**：
   - `workspace_config.json`
   - `.agents/mcp_config.json`、`mcp_config.json`、`.dsh/skills/ifind-finance-data/config/mcp_config.json`
   - `数据快照/`、`复盘与计划/账本快照/`、`复盘与计划/今日复盘/*.html`
   上述路径均已写入 `.gitignore`，切勿使用 `git add -f` 强制追踪。
2. **禁止硬编码个人数据**：
   - 新增或修改脚本时，账户列表、现金底线、行业分组、Lint 阈值必须全部通过 `工具/config_loader.py` 读取，不得写死券商名、账本 ID、个人路径或特定实盘持仓代码。
3. **禁止引入第三方受版权保护原文**：
   - 请仅贡献原创方法论总结或公开官方数据接口逻辑，不要在仓库内提交付费课程讲义或第三方受版权保护的全文转写稿。

## 二、提交前必跑验收门禁

在仓库根目录依次运行以下全部检查，确保 **全部退出码为 `0`（0 FAIL）**：

```bash
python 工具/privacy_audit.py
python 工具/plan_lint.py
python 工具/agents_lint.py
python 工具/review_lint.py examples/今日复盘_示例.html
```

如果修改了 Python 脚本，请额外运行语法编译检查：

```bash
python -m py_compile 工具/config_loader.py 工具/privacy_audit.py 工具/plan_lint.py 工具/review_lint.py 工具/agents_lint.py 工具/render_daily_review.py 工具/render_report.py 工具/取数/snap_book.py 工具/取数/daily_prep.py 工具/取数/daily_prep_ext.py
```

## 三、提交信息约定

建议采用简洁的 Conventional Commits 风格：
- `feat: ...` 新增功能或数据源适配
- `fix: ...` 修复解析、渲染或校验缺陷
- `docs: ...` 文档与方法论完善
- `chore: ...` 工程脚手架、配置或清理改动
