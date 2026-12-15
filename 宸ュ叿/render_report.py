# -*- coding: utf-8 -*-
"""公司深度研究报告 HTML 渲染器（v3 价格尺与排版精修版）

用法：
  python 工具/render_report.py <报告.md> [-o <输出.html>]

设计原则（HTML 为主给用户读，Markdown 为底稿给自检脚本与 AI 复查）：
  1. 克制配色体系：主色蓝（--acc）+ 提示琥珀（--warn）+ 警示红（--crit，仅用于证伪红线与清仓）；
     避免“绿=好”与 A 股红涨绿跌直觉冲突；浅/深色模式自适应。
  2. 顶部个股简报式抬头（公司名/代码/一句话定位 + 大号基准价/市值/裁决印章）。
  3. 「一分钟结论」自动升级为决策仪表盘：
     - 裁决横幅
     - 横向价格尺 + 4 格赔率速览（自动解析价格与情景数据；无足够价位时平滑降级为 KPI 卡）
     - 公司大白话简介
     - 「好在哪 vs 怕什么」双栏白底对比卡
     - 「账户动作 & 最致命证伪红线」双栏功能卡（自动识别价格/验证双闸门）
  4. 详细章节默认收进 <details class="fold">，打印前自动全部展开；正文限宽阅读、表格全宽。
  5. 正文结构增强（全数据驱动，无匹配时原样保真）：
     - 修复紧跟冒号段落后的 Markdown 伪列表
     - 〔来源〕转为浅灰小标签；章节角色名转为副标签；收敛正文数字加粗
     - 财务趋势表高亮最新列 + 应收账款季节性柱状图（含 F1 红线）
     - 估值历史分位进度条、同行斜杠行自动拆行 + ROE 横条、三情景统一色阶
     - 证伪表动作左对齐 + 严重度标签、八维表状态标签
"""
import argparse
import html
import math
import pathlib
import re
import sys

import markdown

sys.stdout.reconfigure(encoding="utf-8")

SUMMARY_KEYWORDS = ("核心结论", "一页纸", "结论与总结", "一句话结论", "速览结论")
APPENDIX_KEYWORDS = ("数据底稿", "取数留痕", "数据来源", "数据核对与不确定性")


CSS = r"""
:root{
  color-scheme:light;
  --page:#f5f5f2;--surface:#ffffff;--surface2:#f0efea;--ink:#151513;--ink2:#3e3d39;--muted:#7b7973;--faint:#a3a19a;
  --grid:#e5e4de;--border:rgba(20,20,19,.10);
  --acc:#1f4fd1;--acc-bg:rgba(31,79,209,.06);--acc-bd:rgba(31,79,209,.22);--acc-soft:rgba(31,79,209,.18);--acc-mid:rgba(31,79,209,.55);
  --warn:#a75a0b;--warn-bg:rgba(217,119,6,.08);--warn-bd:rgba(217,119,6,.32);
  --crit:#b42318;--crit-bg:rgba(180,35,24,.06);--crit-bd:rgba(180,35,24,.26);
  --code-bg:#f1f0eb;--shadow:0 1px 2px rgba(15,15,14,.04),0 6px 20px rgba(15,15,14,.04);
}
@media(prefers-color-scheme:dark){
  :root{
    color-scheme:dark;
    --page:#0f0f0e;--surface:#191917;--surface2:#22221f;--ink:#f3f2ee;--ink2:#c9c8c0;--muted:#8f8d85;--faint:#6b6963;
    --grid:#2e2e2a;--border:rgba(255,255,255,.10);
    --acc:#7ea5ff;--acc-bg:rgba(126,165,255,.10);--acc-bd:rgba(126,165,255,.30);--acc-soft:rgba(126,165,255,.22);--acc-mid:rgba(126,165,255,.6);
    --warn:#f5b54a;--warn-bg:rgba(245,181,74,.10);--warn-bd:rgba(245,181,74,.32);
    --crit:#f2867c;--crit-bg:rgba(242,134,124,.09);--crit-bd:rgba(242,134,124,.30);
    --code-bg:#252522;--shadow:none;
  }
}
*{box-sizing:border-box}
body{
  margin:0;background:var(--page);color:var(--ink);
  font-family:-apple-system,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei UI","Microsoft YaHei",sans-serif;
  font-size:15px;line-height:1.75;-webkit-font-smoothing:antialiased;
}
.wrap{max-width:1040px;margin:0 auto;padding:32px 22px 64px}
.n,.num,td,.kpi-v,.px-v{font-variant-numeric:tabular-nums}

/* ── 抬头 ── */
.hero{display:flex;justify-content:space-between;align-items:flex-end;gap:24px;flex-wrap:wrap;
  padding:6px 2px 22px;margin-bottom:22px;border-bottom:1px solid var(--grid)}
.kicker{font-size:12.5px;color:var(--muted);letter-spacing:.12em;font-weight:600}
.hero h1{font-size:34px;line-height:1.2;margin:8px 0 6px;letter-spacing:.02em;font-weight:750}
.code{font-size:14px;font-weight:600;color:var(--muted);border:1px solid var(--border);border-radius:6px;
  padding:2px 8px;vertical-align:middle;margin-left:8px;letter-spacing:.03em;background:var(--surface)}
.tagline{margin:0;color:var(--ink2);font-size:15px}
.hero .meta{margin-top:10px;font-size:12.5px;color:var(--muted);display:flex;flex-wrap:wrap;gap:4px 14px}
.hero .meta strong,.hero .meta b{color:var(--ink);font-weight:600}
.hero-side{text-align:right;flex:none}
.px{display:flex;align-items:baseline;justify-content:flex-end;gap:4px}
.px-v{font-size:40px;font-weight:700;line-height:1;letter-spacing:-.01em}
.px-u{font-size:15px;color:var(--muted)}
.px-sub{font-size:12.5px;color:var(--muted);margin:6px 0 10px}
.stamp{display:inline-block;font-size:13px;font-weight:700;border:1.5px solid;
  border-radius:6px;padding:3px 12px;letter-spacing:.06em}
.stamp.good{color:var(--acc);border-color:var(--acc);background:var(--acc-bg)}
.stamp.warn{color:var(--warn);border-color:var(--warn);background:var(--warn-bg)}
.stamp.crit{color:var(--crit);border-color:var(--crit);background:var(--crit-bg)}

/* ── 一分钟结论 ── */
.summary-sec{background:var(--surface);border:1px solid var(--border);border-radius:16px;
  padding:24px 26px 26px;box-shadow:var(--shadow)}
.sec-head{display:flex;align-items:center;gap:10px;margin:0 0 18px}
.sec-no{display:inline-grid;place-items:center;width:26px;height:26px;border-radius:7px;font-size:13px;font-weight:700;
  color:#fff;background:var(--acc);flex:none}
.sec-head h2{margin:0;font-size:20px;line-height:1.3}
.sec-head .hint{margin-left:auto;font-size:12.5px;color:var(--muted)}

.verdict{border-left:4px solid var(--acc);background:var(--acc-bg);border-radius:0 12px 12px 0;padding:14px 18px;margin-bottom:22px}
.verdict.warn{border-left-color:var(--warn);background:var(--warn-bg)}
.verdict.crit{border-left-color:var(--crit);background:var(--crit-bg)}
.verdict-top{display:flex;align-items:center;gap:10px;margin-bottom:6px;flex-wrap:wrap}
.verdict-label{font-size:12px;font-weight:700;color:var(--muted);letter-spacing:.08em}
.verdict-pill{font-size:15px;font-weight:700;color:var(--acc)}
.verdict.warn .verdict-pill{color:var(--warn)}
.verdict.crit .verdict-pill{color:var(--crit)}
.verdict p{margin:0;font-size:15px;line-height:1.75;color:var(--ink)}
.verdict b,.verdict strong{color:var(--ink)}

.block{margin:0 0 22px}
.block-title{font-size:13px;font-weight:700;color:var(--muted);letter-spacing:.06em;margin:0 0 10px;
  display:flex;align-items:center;gap:8px}
.block-title::after{content:"";flex:1;height:1px;background:var(--grid)}

/* 价格尺 */
.ruler-box{background:var(--surface2);border:1px solid var(--grid);border-radius:12px;padding:14px 18px 10px}
.ruler{position:relative;height:138px;margin:0 4px}
.track{position:absolute;left:0;right:0;top:60px;height:12px;border-radius:6px;background:var(--surface);border:1px solid var(--grid)}
.zone{position:absolute;top:60px;height:12px}
.z-cheap{background:var(--acc);border-radius:3px}
.z-watch{background:repeating-linear-gradient(90deg,var(--grid) 0 2px,transparent 2px 6px)}
.z-fair{background:var(--acc-soft);border:1px solid var(--acc-bd);border-radius:3px}
.z-bull{background:repeating-linear-gradient(135deg,var(--acc-soft) 0 4px,transparent 4px 8px);border:1px dashed var(--acc-bd);border-radius:3px}
.mk{position:absolute;top:0;transform:translateX(-50%);text-align:center;white-space:nowrap;font-size:12px;color:var(--muted);line-height:1.35}
.mk b{display:block;font-size:14px;color:var(--ink);font-variant-numeric:tabular-nums}
.mk::after{content:"";position:absolute;left:50%;top:40px;width:2px;height:38px;background:var(--faint);transform:translateX(-50%)}
.mk.left{transform:translateX(-18%)} .mk.left::after{left:18%}
.mk.right{transform:translateX(-82%)} .mk.right::after{left:82%}
.mk.now{color:var(--warn)} .mk.now b{color:#fff;background:var(--warn);border-radius:5px;padding:0 7px}
.mk.now::after{background:var(--warn);width:3px}
.mk.mid b{color:var(--acc)} .mk.mid::after{background:var(--acc-mid)}
.zl{position:absolute;top:82px;transform:translateX(-50%);text-align:center;font-size:12px;line-height:1.35;color:var(--muted);white-space:nowrap}
.zl b{display:block;color:var(--ink2);font-size:12.5px}
.zl.cheap b{color:var(--acc)}
.tick{position:absolute;top:120px;transform:translateX(-50%);font-size:10.5px;color:var(--faint)}
.odds{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:10px;margin-top:12px}
.odd{background:var(--surface);border:1px solid var(--grid);border-radius:10px;padding:9px 12px}
.odd .k{display:block;font-size:12px;color:var(--muted)}
.odd .v{font-size:19px;font-weight:700;font-variant-numeric:tabular-nums;color:var(--ink)}
.odd .v.warn{color:var(--warn)}
.odd .v.acc{color:var(--acc)}
.odd .s{font-size:11.5px;color:var(--muted);margin-left:4px}
.statline{display:flex;flex-wrap:wrap;gap:4px 22px;margin-top:12px;font-size:13px;color:var(--muted)}
.statline b{color:var(--ink);font-weight:650;font-variant-numeric:tabular-nums}

/* 降级 KPI 卡（无足够价位画价格尺时启用） */
.kpi-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px}
.kpi-card{background:var(--surface2);border:1px solid var(--grid);border-radius:11px;padding:12px 14px;display:flex;flex-direction:column;gap:4px}
.kpi-card.acc{border-top:3px solid var(--acc)}
.kpi-card.warn{border-top:3px solid var(--warn)}
.kpi-k{font-size:12px;font-weight:600;color:var(--muted)}
.kpi-v{font-size:24px;font-weight:700;line-height:1.25;color:var(--ink);margin:2px 0}
.kpi-card.acc .kpi-v{color:var(--acc)}
.kpi-card.warn .kpi-v{color:var(--warn)}
.kpi-d{font-size:12.5px;line-height:1.55;color:var(--ink2)}

.intro{font-size:14.8px;line-height:1.8;color:var(--ink2);margin:0}
.intro p{margin:0}
.intro b,.intro strong{color:var(--ink)}

.two{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
.card{border:1px solid var(--grid);border-radius:12px;padding:14px 16px 12px;background:var(--surface)}
.card-hd{font-size:14.5px;font-weight:700;margin:0 0 10px;display:flex;align-items:center;gap:8px}
.card-hd .ic{display:inline-grid;place-items:center;width:20px;height:20px;border-radius:50%;font-size:12px;color:#fff;flex:none}
.card.pro .card-hd{color:var(--acc)} .card.pro .ic{background:var(--acc)}
.card.con .card-hd{color:var(--warn)} .card.con .ic{background:var(--warn)}
.pts{list-style:none;margin:0;padding:0}
.pts li{display:grid;grid-template-columns:22px 1fr;gap:6px;margin:0;padding:9px 0;border-top:1px solid var(--grid);font-size:13.8px;line-height:1.7;color:var(--ink2)}
.pts li:first-child{border-top:none;padding-top:2px}
.pts .no{font-size:12px;font-weight:700;color:var(--muted);padding-top:2px}
.pts .pt-hd{color:var(--ink);display:block;font-size:14.2px;font-weight:650}
.card.action{border-top:3px solid var(--acc)}
.card.action .card-hd{color:var(--acc)}
.card.redline{border-top:3px solid var(--crit);background:var(--crit-bg);border-color:var(--crit-bd)}
.card.redline .card-hd{color:var(--crit)}
.card ul,.card ol{margin:2px 0 0;padding-left:20px;font-size:13.8px;line-height:1.72;color:var(--ink2)}
.card li{margin:6px 0}
.card li b,.card li strong{color:var(--ink)}
.card p{margin:4px 0;font-size:13.8px;color:var(--ink2)}
.gate{display:grid;grid-template-columns:auto 1fr;gap:4px 10px;margin:8px 0 2px;padding:10px 12px;background:var(--acc-bg);border-radius:8px;font-size:13.5px}
.gate .g{font-weight:700;color:var(--acc);white-space:nowrap}
.extra-block{margin-top:16px;padding-top:14px;border-top:1px dashed var(--grid)}
.extra-block h3{margin-top:0}

/* ── 分隔带与折叠 ── */
.divider-bar{display:flex;align-items:center;gap:12px;margin:34px 0 14px;color:var(--muted);font-size:13px;flex-wrap:wrap}
.divider-bar .t{font-weight:600;color:var(--ink2)}
.divider-bar .line{flex:1;height:1px;background:var(--grid);min-width:40px}
.btn{appearance:none;border:1px solid var(--border);background:var(--surface);color:var(--ink2);
  font-size:12.5px;padding:5px 12px;border-radius:8px;cursor:pointer;font-weight:500;font-family:inherit}
.btn:hover{background:var(--surface2);color:var(--ink)}
details.fold{background:var(--surface);border:1px solid var(--border);border-radius:12px;margin:10px 0;box-shadow:var(--shadow)}
details.fold>summary{cursor:pointer;padding:14px 18px;display:grid;grid-template-columns:30px 1fr 16px;column-gap:10px;row-gap:2px;
  align-items:center;list-style:none;outline:none;border-radius:12px}
details.fold>summary::-webkit-details-marker{display:none}
details.fold>summary::after{content:"";width:8px;height:8px;border-right:2px solid var(--faint);border-bottom:2px solid var(--faint);
  transform:rotate(-45deg);grid-column:3;grid-row:1;justify-self:center;transition:transform .15s}
details.fold[open]>summary::after{transform:rotate(45deg)}
details.fold>summary:hover{background:var(--surface2)}
details.fold[open]>summary{border-bottom:1px solid var(--grid);border-radius:12px 12px 0 0}
details.fold>summary .no{grid-column:1;grid-row:1/3;align-self:start;margin-top:1px;display:inline-grid;place-items:center;
  min-width:28px;height:28px;padding:0 6px;border-radius:8px;font-size:13px;font-weight:700;color:var(--acc);background:var(--acc-bg);border:1px solid var(--acc-bd)}
details.fold.appendix>summary .no{width:auto;font-size:11.5px;color:var(--muted);background:var(--surface2);border-color:var(--grid)}
details.fold>summary>span:nth-child(2){grid-column:2;grid-row:1;font-size:16px;font-weight:650;display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.ttl{font-weight:650}
.role{font-size:11.5px;font-weight:500;color:var(--muted);border:1px solid var(--grid);border-radius:999px;padding:0 8px;letter-spacing:.02em}
.fold-meta{grid-column:2;grid-row:2;font-size:13px;font-weight:400;color:var(--muted);line-height:1.55}
details.fold .body{padding:16px 22px 20px;color:var(--ink2)}
details.fold .body>:first-child{margin-top:0}
details.fold .body>:last-child{margin-bottom:0}
.body p,.body>ul,.body>ol,.body blockquote{max-width:50em}

/* 正文 */
h3{font-size:15.5px;margin:24px 0 10px;color:var(--ink);padding-left:10px;border-left:3px solid var(--acc);line-height:1.4}
h3 small{font-size:12px;font-weight:400;color:var(--muted);margin-left:6px}
h4{font-size:14.5px;margin:14px 0 6px;color:var(--ink)}
p{margin:8px 0 10px}
ul,ol{margin:6px 0 12px;padding-left:22px}
li{margin:6px 0}
li>p{margin:3px 0}
li::marker{color:var(--faint)}
strong{color:var(--ink);font-weight:650}
.n{color:var(--ink);font-weight:400}
.src{display:inline-block;font-size:11px;line-height:1.5;color:var(--muted);background:var(--surface2);border-radius:4px;
  padding:0 5px;margin:0 2px;vertical-align:1px;white-space:nowrap}
blockquote{margin:14px 0;padding:10px 16px;border-left:3px solid var(--warn);background:var(--warn-bg);border-radius:0 8px 8px 0;color:var(--ink2);font-size:14px}
blockquote p{margin:4px 0}
hr{border:none;border-top:1px solid var(--grid);margin:18px 0}
code{background:var(--code-bg);border:1px solid var(--border);padding:0 5px;border-radius:4px;font-size:.86em;
  font-family:ui-monospace,"Cascadia Mono",Consolas,monospace}
td code{white-space:nowrap}
pre{background:var(--code-bg);border:1px solid var(--border);border-radius:8px;padding:12px 14px;overflow-x:auto;font-size:13px;line-height:1.5}
pre code{background:none;border:none;padding:0}
a{color:var(--acc);text-decoration:none}
a:hover{text-decoration:underline}
.task-item{list-style:none;margin-left:-20px}
.task-box{margin-right:8px;accent-color:var(--acc);vertical-align:-1px}

.tag{display:inline-block;font-size:12px;font-weight:650;line-height:1.5;padding:0 7px;border-radius:5px;white-space:nowrap;border:1px solid}
.tag.ok{color:var(--acc);background:var(--acc-bg);border-color:var(--acc-bd)}
.tag.warn{color:var(--warn);background:var(--warn-bg);border-color:var(--warn-bd)}
.tag.crit{color:var(--crit);background:var(--crit-bg);border-color:var(--crit-bd)}
.sc{display:inline-flex;align-items:center;gap:6px;font-weight:650;color:var(--ink)}
.sc::before{content:"";width:10px;height:10px;border-radius:3px;flex:none}
.sc-bear::before{background:var(--faint)}
.sc-base::before{background:var(--acc-mid)}
.sc-bull::before{background:var(--acc)}

/* 表格 */
.table-wrap{width:100%;overflow-x:auto;-webkit-overflow-scrolling:touch;margin:12px 0 16px;border:1px solid var(--grid);border-radius:10px;background:var(--surface)}
table{width:100%;border-collapse:collapse;font-size:13.5px;line-height:1.6;color:var(--ink2)}
thead th{background:var(--surface2);color:var(--muted);font-weight:600;font-size:12px;letter-spacing:.03em;
  padding:9px 12px;border-bottom:1px solid var(--grid);text-align:left;white-space:nowrap}
td{padding:9px 12px;border-bottom:1px solid var(--grid);vertical-align:top;word-break:break-word}
tbody tr:last-child td{border-bottom:none}
tbody tr:hover td{background:var(--surface2)}
td[style*="text-align: right"],th[style*="text-align: right"],td[align="right"],th[align="right"]{white-space:nowrap}
table.fin td.hl-col,table.fin th.hl-col{background:var(--acc-bg);color:var(--ink);font-weight:600}
table.fin td:first-child{color:var(--ink)}
table.ftable td:first-child{font-weight:700;color:var(--ink);text-align:center}
table.ftable td:last-child,table.ftable th:last-child{text-align:left!important}
table.dims td:first-child{white-space:nowrap;color:var(--ink)}
tr.self td{background:var(--acc-bg);color:var(--ink)}
tr.self td:first-child{font-weight:700}
tr.med td{color:var(--muted);font-size:12.8px}
tr.med:first-of-type td{border-top:1px solid var(--grid)}
.bar{position:relative;height:8px;border-radius:4px;background:var(--surface2);min-width:90px;margin-top:6px}
.bar i{position:absolute;left:0;top:0;bottom:0;border-radius:4px;background:var(--acc-mid)}
tr.self .bar i{background:var(--acc)}
.pct{display:flex;align-items:baseline;justify-content:space-between;gap:8px}
.pct b{font-size:14px;color:var(--ink)}
.pct small{color:var(--muted);font-size:11.5px}
.pbar{position:relative;height:6px;border-radius:3px;background:var(--surface2);margin-top:5px}
.pbar i{position:absolute;left:0;top:0;bottom:0;border-radius:3px;background:var(--acc-mid)}
.pbar::after{content:"";position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:var(--faint)}
.cap{font-size:12px;color:var(--muted);margin:-8px 0 14px}

/* 图表与指标网格 */
.chart{border:1px solid var(--grid);border-radius:10px;padding:12px 14px 6px;margin:6px 0 16px;background:var(--surface)}
.chart-t{font-size:13px;font-weight:650;color:var(--ink);margin-bottom:2px}
.chart-s{font-size:12px;color:var(--muted)}
.chart svg{width:100%;max-width:640px;height:auto;display:block;margin-top:6px}
.chart .ax{fill:var(--muted);font-size:12px}
.chart .gl{stroke:var(--grid);stroke-width:1}
.chart .b-ye{fill:var(--acc)}
.chart .b-q3{fill:var(--acc-soft);stroke:var(--acc-mid);stroke-width:1}
.chart .lv{fill:var(--ink);font-size:13px;font-weight:600}
.chart .lv-ye{fill:#fff}
@media(prefers-color-scheme:dark){.chart .lv-ye{fill:#0f0f0e}}
.chart .rl{stroke:var(--crit);stroke-width:1.5;stroke-dasharray:5 4}
.chart .rl2{stroke:var(--crit);stroke-width:1.5}
.chart .rt{fill:var(--crit);font-size:11.5px;font-weight:600}

.stat-grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:1px;background:var(--grid);border:1px solid var(--grid);
  border-radius:10px;overflow:hidden;margin:10px 0 6px}
.stat{background:var(--surface);padding:9px 12px}
.stat .k{display:block;font-size:11.5px;color:var(--muted)}
.stat .v{font-size:16px;font-weight:700;color:var(--ink);font-variant-numeric:tabular-nums}
.stat .d{font-size:11.5px;color:var(--muted);margin-left:4px}
li.snap{list-style:none;margin-left:-22px}

footer{margin-top:36px;padding-top:16px;border-top:1px solid var(--grid);font-size:12px;color:var(--muted);line-height:1.7}

@media(max-width:860px){
  .two{grid-template-columns:1fr}
  .odds,.kpi-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .stat-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
  .hero-side{text-align:left} .px{justify-content:flex-start}
}
@media(max-width:640px){
  .wrap{padding:18px 12px 48px}
  .hero h1{font-size:27px}
  .summary-sec{padding:18px 14px}
  .ruler-box{padding:12px 10px 8px}
  .mk,.zl{font-size:11px} .mk b{font-size:12.5px} .zl b{font-size:11.5px}
  .kpi-grid{grid-template-columns:1fr}
  details.fold>summary{padding:12px 12px}
  details.fold .body{padding:12px 14px}
  table{font-size:12.5px}
  thead th,td{padding:7px 9px}
}
@media print{
  .btn{display:none}
  body{background:#fff}
  details.fold,.summary-sec{box-shadow:none;break-inside:avoid}
}
"""


def clean_plain_text(md_text: str) -> str:
    text = re.sub(r"```.*?```", "", md_text, flags=re.S)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"〔[^〕]+〕", "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def inline_md(text: str) -> str:
    """渲染行内 Markdown（加粗、代码、斜体），不产生外层 <p>。"""
    h = markdown.markdown(text.strip(), extensions=["sane_lists"])
    h = re.sub(r"^<p>(.*)</p>$", r"\1", h.strip(), flags=re.S)
    return h


def extract_section_summary(body_md: str) -> tuple[str, str]:
    lines = body_md.splitlines()
    for idx, ln in enumerate(lines[:5]):
        m = re.match(r"^\s*>\s*\*{0,2}摘要\*{0,2}[：:]\s*(.+)$", ln)
        if m:
            summary = clean_plain_text(m.group(1))
            remaining = "\n".join(lines[:idx] + lines[idx + 1 :]).strip()
            return summary, remaining

    candidates = []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("---") or s.startswith("|") or s.startswith("### "):
            continue
        if s.startswith(">"):
            s = s.lstrip(">").strip()
        s = re.sub(r"^[-*+]\s+(\[[ xX]\]\s+)?", "", s)
        s = re.sub(r"^\d+\.\s+", "", s)
        cleaned = clean_plain_text(s)
        if len(cleaned) >= 12:
            candidates.append(cleaned)
            if len(" ".join(candidates)) >= 75:
                break
    summary = " ".join(candidates)
    if len(summary) > 105:
        summary = summary[:104].rstrip("，、；： ") + "…"
    return summary, body_md


def split_heading_label(heading: str) -> tuple[str, str]:
    h = heading.strip()
    m = re.match(r"^([〇一二三四五六七八九十百]+(?:之[一二三四五])?)[、.．\s]+(.+)$", h)
    if m:
        return m.group(1), m.group(2).strip()
    m = re.match(r"^([⓪①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮])\s*(.+)$", h)
    if m:
        return m.group(1), m.group(2).strip()
    m = re.match(r"^(附录[A-Z0-9一二三]*)[：:、\s]+(.+)$", h)
    if m:
        return m.group(1), m.group(2).strip()
    return "章节", h


def split_role_title(title: str) -> str:
    """将章节标题末尾的（事实挖掘师）等角色后缀转为副标签。"""
    m = re.match(r"^(.+?)（([^（）]*?(?:师|官|研究员|总监))）$", title.strip())
    if m:
        return f'<span class="ttl">{html.escape(m.group(1))}</span><span class="role">{html.escape(m.group(2))}</span>'
    return f'<span class="ttl">{html.escape(title)}</span>'


def fix_tight_lists(md_text: str) -> str:
    """修复紧跟在冒号段落之后的 Markdown 无序/有序列表，避免 nl2br 将其渲染成伪列表。"""
    lines = md_text.splitlines()
    out = []
    for i, ln in enumerate(lines):
        if i > 0 and re.match(r"^\s*(?:[-*+]\s+|\d+\.\s+)", ln):
            prev = lines[i - 1].strip()
            if (
                prev
                and not re.match(r"^(?:[-*+]\s+|\d+\.\s+|#|\||>)", prev)
                and not prev.startswith("```")
            ):
                out.append("")
        out.append(ln)
    return "\n".join(out)


def md_to_html(md_text: str) -> str:
    md_text = fix_tight_lists(md_text)
    md_text = re.sub(
        r"^(\s*[-*+])\s+\[ \]\s+",
        r'\1 <span class="task-marker-unchecked"></span>',
        md_text,
        flags=re.M,
    )
    md_text = re.sub(
        r"^(\s*[-*+])\s+\[[xX]\]\s+",
        r'\1 <span class="task-marker-checked"></span>',
        md_text,
        flags=re.M,
    )
    rendered = markdown.markdown(
        md_text,
        extensions=["tables", "fenced_code", "sane_lists", "nl2br"],
    )
    rendered = rendered.replace(
        '<li><span class="task-marker-unchecked"></span>',
        '<li class="task-item"><input type="checkbox" class="task-box" disabled>',
    )
    rendered = rendered.replace(
        '<li><span class="task-marker-checked"></span>',
        '<li class="task-item"><input type="checkbox" class="task-box" checked disabled>',
    )
    rendered = rendered.replace("<table>", '<div class="table-wrap"><table>')
    rendered = rendered.replace("</table>", "</table></div>")
    return rendered


def parse_md_table(md_text: str) -> tuple[list[str], list[list[str]]]:
    """解析简单 Markdown 表格，返回 (headers, rows)。"""
    lines = [ln.strip() for ln in md_text.splitlines() if ln.strip().startswith("|")]
    if len(lines) < 3:
        return [], []

    def split_row(row_str: str) -> list[str]:
        s = row_str.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        return [c.strip() for c in s.split("|")]

    headers = split_row(lines[0])
    rows = []
    for ln in lines[2:]:
        if re.match(r"^\|[\s:\-|]+\|$", ln):
            continue
        cols = split_row(ln)
        if cols:
            rows.append(cols)
    return headers, rows


def extract_verdict_info(lead_md: str) -> tuple[str, str, str]:
    """从顶部最终裁决引用块提取 (tone, pill_text, rest_md)。"""
    raw = "\n".join(ln.lstrip(">").strip() for ln in lead_md.splitlines() if ln.strip()).strip()
    if not raw:
        return "warn", "", ""
    tone = "good"
    if "🔴" in raw or any(k in raw for k in ("回避", "不碰", "坚决不买", "清仓")):
        tone = "crit"
    elif "🟡" in raw or any(k in raw for k in ("观望", "观察池")):
        tone = "warn"
    elif "🟢" in raw or any(k in raw for k in ("可买", "分档建仓", "买入")):
        tone = "good"

    m = re.search(r"([🟢🟡🔴]?\s*\*{0,2}【[^】]+】\*{0,2})", raw)
    if m:
        pill_raw = clean_plain_text(m.group(1)).replace("【", "").replace("】", "").strip()
        pill_raw = re.sub(r"^[🟢🟡🔴]\s*", "", pill_raw).strip()
        rest = raw[m.end() :].lstrip(" —-：:，,")
        return tone, pill_raw, rest
    return tone, "", raw


def shorten_stamp(pill: str) -> str:
    """将裁决短语浓缩为抬头右侧印章文字。"""
    if not pill:
        return ""
    if "观察池" in pill and "不追高" in pill:
        return "观察池 · 不追高"
    if "观察池" in pill and "观望" in pill:
        return "观察池 · 观望"
    if "分档建仓" in pill or "可买" in pill:
        return "可分档建仓"
    if "不碰" in pill or "回避" in pill:
        return "回避 · 不碰"
    return pill[:12] + ("…" if len(pill) > 12 else "")


def render_verdict_banner(lead_md: str) -> str:
    tone, pill, rest = extract_verdict_info(lead_md)
    if not pill and not rest:
        return ""
    rest_html = re.sub(r"〔([^〕]+)〕", r'<span class="src">\1</span>', inline_md(rest))
    if pill:
        return (
            f'<div class="verdict {tone}">'
            f'<div class="verdict-top"><span class="verdict-label">最终裁决</span>'
            f'<span class="verdict-pill">{html.escape(pill)}</span></div>'
            f"<p>{rest_html}</p>"
            f"</div>"
        )
    return f'<div class="verdict {tone}"><p>{rest_html}</p></div>'


def _extract_range(text: str) -> tuple[float, float] | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*[–—\-~至]\s*(\d+(?:\.\d+)?)", text)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        return (min(a, b), max(a, b))
    return None


def _extract_first_price(text: str) -> float | None:
    m = re.search(r"(\d+(?:\.\d+)?)\s*元", text)
    if m:
        return float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)", text)
    return float(m.group(1)) if m else None


def render_price_section(table_md: str, full_md: str) -> str:
    """解析价格与赔率速查表，有足够价位时自动渲染横向价格尺 + 4 格赔率速览；否则降级为 KPI 卡。"""
    headers, rows = parse_md_table(table_md)
    if not rows or len(headers) < 2:
        return md_to_html(table_md)

    cur_px = None
    cheap_rng = None
    fair_rng = None
    mid_px = None
    bear_px = None
    bull_rng = None
    stat_items: list[str] = []
    anchor_note = ""

    for row in rows:
        k = clean_plain_text(row[0]) if len(row) > 0 else ""
        v = clean_plain_text(row[1]) if len(row) > 1 else ""
        d = clean_plain_text(row[2]) if len(row) > 2 else ""

        if "当前股价" in k or "现价" in k:
            cur_px = _extract_first_price(v)
            for pat, lbl in [
                (r"PE-TTM\s*(\d+(?:\.\d+)?x(?:\s*[（(][^）)]+[）)])?)", "PE-TTM"),
                (r"PB-MRQ\s*(\d+(?:\.\d+)?x)", "PB-MRQ"),
                (r"(扣[^，,；;]*PE)\s*(\d+(?:\.\d+)?x)", None),
            ]:
                m = re.search(pat, d)
                if m:
                    if lbl:
                        val_s = m.group(1)
                        m_paren = re.match(r"^(\d+(?:\.\d+)?x)(.*)$", val_s)
                        if m_paren:
                            stat_items.append(f"{lbl} <b>{html.escape(m_paren.group(1))}</b>{html.escape(m_paren.group(2))}")
                        else:
                            stat_items.append(f"{lbl} <b>{html.escape(val_s)}</b>")
                    else:
                        stat_items.append(f"{html.escape(m.group(1))} <b>{html.escape(m.group(2))}</b>")
        elif "便宜" in k or "安全边际" in k:
            cheap_rng = _extract_range(v)
            if not cheap_rng:
                p = _extract_first_price(v)
                if p:
                    cheap_rng = (p, p)
        elif "合理" in k or "中枢" in k:
            fair_rng = _extract_range(v)
            m_mid = re.search(r"对应\s*(\d+(?:\.\d+)?)\s*元", d)
            if m_mid:
                mid_px = float(m_mid.group(1))
            elif fair_rng:
                mid_px = round((fair_rng[0] + fair_rng[1]) / 2, 2)
            m_anc = re.search(r"(锚定[^，,；;]+)", d)
            if m_anc:
                anchor_note = m_anc.group(1).replace("锚定", "中枢锚：")
        elif "赔率" in k:
            m_bear = re.search(r"悲观[^（(]*[（(]\s*(\d+(?:\.\d+)?)\s*元?\s*[）)]", d)
            if m_bear:
                bear_px = float(m_bear.group(1))
            m_mid2 = re.search(r"中性中枢[^（(]*[（(]\s*(\d+(?:\.\d+)?)\s*元?\s*[）)]", d)
            if m_mid2 and not mid_px:
                mid_px = float(m_mid2.group(1))

    # 从全文补充乐观上沿 / 悲观价 / 静态股息率
    m_bull = re.search(r"乐观上沿\s*\*{0,2}(\d+(?:\.\d+)?)\s*[–—\-~]\s*(\d+(?:\.\d+)?)\s*元", full_md)
    if m_bull:
        bull_rng = (float(m_bull.group(1)), float(m_bull.group(2)))
    if bear_px is None:
        m_bear2 = re.search(r"悲观[^|\n]*\|[^|\n]*\|[^|\n]*?(\d+(?:\.\d+)?)\s*元", full_md)
        if m_bear2:
            bear_px = float(m_bear2.group(1))
    m_div = re.search(r"静态股息率\s*\*{0,2}(\d+(?:\.\d+)?%)", full_md)
    if m_div:
        stat_items.append(f"静态股息率 <b>{html.escape(m_div.group(1))}</b>")
    if anchor_note:
        stat_items.append(html.escape(anchor_note))

    # 满足画价格尺条件：至少有现价 + 2 个参考点
    pts = [p for p in [cur_px, bear_px, mid_px] if p is not None]
    if cheap_rng:
        pts.extend(cheap_rng)
    if fair_rng:
        pts.extend(fair_rng)
    if bull_rng:
        pts.extend(bull_rng)

    if cur_px is not None and len(set(pts)) >= 3 and (max(pts) - min(pts)) > 0:
        span = max(pts) - min(pts)
        step = 1 if span <= 8 else (2 if span <= 22 else (5 if span <= 60 else (10 if span <= 120 else 20)))
        lo = math.floor((min(pts) - span * 0.08) / step) * step
        lo = max(0, lo)
        hi = math.ceil((max(pts) + span * 0.08) / step) * step
        if hi <= lo:
            hi = lo + step * 5

        def pos(x: float) -> float:
            return max(1.0, min(99.0, (x - lo) / (hi - lo) * 100.0))

        zones_html = []
        zlabels_html = []
        if cheap_rng and cheap_rng[1] > cheap_rng[0]:
            a, b = cheap_rng
            zones_html.append(f'<div class="zone z-cheap" style="left:{pos(a):.2f}%;width:{pos(b)-pos(a):.2f}%"></div>')
            zlabels_html.append(
                f'<div class="zl cheap" style="left:{(pos(a)+pos(b))/2:.2f}%"><b>便宜区</b>{a:.2f}–{b:.2f}</div>'
            )
            if fair_rng and fair_rng[0] > b:
                zones_html.append(
                    f'<div class="zone z-watch" style="left:{pos(b):.2f}%;width:{pos(fair_rng[0])-pos(b):.2f}%"></div>'
                )
        if fair_rng and fair_rng[1] > fair_rng[0]:
            a, b = fair_rng
            zones_html.append(f'<div class="zone z-fair" style="left:{pos(a):.2f}%;width:{pos(b)-pos(a):.2f}%"></div>')
            zlabels_html.append(
                f'<div class="zl" style="left:{(pos(a)+pos(b))/2:.2f}%"><b>合理区</b>{a:.2f}–{b:.2f}</div>'
            )
        if bull_rng and bull_rng[1] > bull_rng[0]:
            a, b = bull_rng
            zones_html.append(f'<div class="zone z-bull" style="left:{pos(a):.2f}%;width:{pos(b)-pos(a):.2f}%"></div>')
            zlabels_html.append(
                f'<div class="zl" style="left:{(pos(a)+pos(b))/2:.2f}%"><b>乐观上沿</b>{a:.2f}–{b:.2f}</div>'
            )

        markers_html = []
        if bear_px is not None:
            cls = "left" if pos(bear_px) < 12 else ""
            markers_html.append(f'<div class="mk {cls}" style="left:{pos(bear_px):.2f}%">悲观情景<b>{bear_px:.2f}</b></div>')
        markers_html.append(f'<div class="mk now" style="left:{pos(cur_px):.2f}%">现价<b>{cur_px:.2f}</b></div>')
        if mid_px is not None and abs(pos(mid_px) - pos(cur_px)) >= 8:
            cls = "mid right" if pos(mid_px) > 88 else "mid"
            markers_html.append(f'<div class="mk {cls}" style="left:{pos(mid_px):.2f}%">中性中枢<b>{mid_px:.2f}</b></div>')

        ticks_html = "".join(
            f'<div class="tick" style="left:{pos(t):.2f}%">{t:g}</div>'
            for t in range(int(lo), int(hi) + 1, step)
            if 0 <= pos(t) <= 100
        )

        # 4 格赔率速览
        odds_cards = []
        down_pct = None
        up_pct = None
        if bear_px is not None:
            down_pct = (bear_px / cur_px - 1) * 100
            odds_cards.append(
                f'<div class="odd"><span class="k">向下到悲观情景 {bear_px:.2f}</span>'
                f'<span class="v">{"−" if down_pct < 0 else "+"}{abs(down_pct):.1f}%</span></div>'
            )
        if mid_px is not None:
            up_pct = (mid_px / cur_px - 1) * 100
            odds_cards.append(
                f'<div class="odd"><span class="k">向上到中性中枢 {mid_px:.2f}</span>'
                f'<span class="v">{"+" if up_pct >= 0 else "−"}{abs(up_pct):.1f}%</span></div>'
            )
        if down_pct is not None and up_pct is not None and down_pct < 0:
            ratio = up_pct / abs(down_pct)
            r_cls = "acc" if ratio >= 2.0 else ("warn" if ratio < 1.0 else "")
            r_note = "≥2:1 划算" if ratio >= 2.0 else ("不足 1:1" if ratio < 1.0 else "一般")
            odds_cards.append(
                f'<div class="odd"><span class="k">盈亏比（{up_pct:.1f} ÷ {abs(down_pct):.1f}）</span>'
                f'<span class="v {r_cls}">≈{ratio:.2f} : 1</span><span class="s">{r_note}</span></div>'
            )
        if cheap_rng is not None:
            ref = cheap_rng[1]
            diff = (ref / cur_px - 1) * 100
            lbl = f"距便宜区上沿 {ref:.2f}" if cheap_rng[1] > cheap_rng[0] else f"距便宜价 {ref:.2f}"
            odds_cards.append(
                f'<div class="odd"><span class="k">{lbl}</span>'
                f'<span class="v">{"−" if diff < 0 else "+"}{abs(diff):.1f}%</span></div>'
            )

        statline = (
            '<div class="statline">' + "".join(f"<span>{s}</span>" for s in stat_items) + "</div>"
            if stat_items
            else ""
        )
        return (
            '<div class="block">'
            '<div class="block-title">价格尺：现价在哪，多少算便宜</div>'
            '<div class="ruler-box">'
            '<div class="ruler" role="img" aria-label="价格区间与现价位置尺">'
            '<div class="track"></div>'
            + "".join(zones_html)
            + "".join(markers_html)
            + "".join(zlabels_html)
            + ticks_html
            + "</div>"
            + (f'<div class="odds">{"".join(odds_cards)}</div>' if odds_cards else "")
            + statline
            + "</div></div>"
        )

    # 降级：克制版 KPI 卡
    cards = []
    for row in rows:
        k = clean_plain_text(row[0]) if len(row) > 0 else ""
        v = clean_plain_text(row[1]) if len(row) > 1 else ""
        d = inline_md(row[2]) if len(row) > 2 else ""
        cls = "acc" if any(w in k for w in ("便宜", "安全边际", "合理", "中枢")) else ""
        if "赔率" in k and any(w in v for w in ("不划算", "差", "不足", "偏贵")):
            cls = "warn"
        cards.append(
            f'<div class="kpi-card {cls}">'
            f'<div class="kpi-k">{html.escape(k)}</div>'
            f'<div class="kpi-v">{html.escape(v)}</div>'
            f'<div class="kpi-d">{d}</div>'
            f"</div>"
        )
    return f'<div class="block"><div class="block-title">价格与赔率速查</div><div class="kpi-grid">{"".join(cards)}</div></div>'


def _format_pt_item(idx: int, cell_md: str) -> str:
    s = re.sub(r"^[①②③④⑤⑥⑦⑧⑨⑩\d\.、\s]+", "", cell_md.strip())
    m = re.match(r"^\*\*([^*]+)\*\*[：:]\s*(.+)$", s, flags=re.S)
    if m:
        hd = html.escape(m.group(1).strip())
        bd = clean_plain_text(m.group(2).strip())
        return f'<li><span class="no">{idx:02d}</span><div><span class="pt-hd">{hd}</span>{html.escape(bd)}</div></li>'
    return f'<li><span class="no">{idx:02d}</span><div>{inline_md(s)}</div></li>'


def render_procon_grid(table_md: str) -> str:
    headers, rows = parse_md_table(table_md)
    if not rows or len(headers) < 2:
        return md_to_html(table_md)
    left_title = re.sub(r"[（(][^）)]+[）)]", "", clean_plain_text(headers[0])).strip() or "好在哪"
    right_title = re.sub(r"[（(][^）)]+[）)]", "", clean_plain_text(headers[1])).strip() or "怕什么"
    pros = [_format_pt_item(i + 1, row[0]) for i, row in enumerate(rows) if len(row) > 0 and row[0].strip()]
    cons = [_format_pt_item(i + 1, row[1]) for i, row in enumerate(rows) if len(row) > 1 and row[1].strip()]
    return (
        '<div class="block two">'
        f'<div class="card pro"><div class="card-hd"><span class="ic">✓</span>{html.escape(left_title)}</div><ul class="pts">{"".join(pros)}</ul></div>'
        f'<div class="card con"><div class="card-hd"><span class="ic">!</span>{html.escape(right_title)}</div><ul class="pts">{"".join(cons)}</ul></div>'
        "</div>"
    )


def _format_action_body(body_md: str) -> str:
    """将账户动作中的双闸门子项渲染为 .gate 双列高亮块。"""
    h = md_to_html(body_md)
    # 识别 <br />\n  1. <strong>价格闸门</strong>：...<br />\n  2. <strong>验证闸门</strong>：...
    m = re.search(
        r"<br\s*/?>\s*1\.\s*<strong>([^<]*闸门[^<]*)</strong>[：:]\s*(.+?)"
        r"<br\s*/?>\s*2\.\s*<strong>([^<]*闸门[^<]*)</strong>[：:]\s*(.+?)(?=</li>)",
        h,
        flags=re.S,
    )
    if m:
        gate_html = (
            '<div class="gate">'
            f'<span class="g">{m.group(1)}</span><span>{re.sub(r"</?strong>", "", m.group(2)).strip()}</span>'
            f'<span class="g">{m.group(3)}</span><span>{re.sub(r"</?strong>", "", m.group(4)).strip()}</span>'
            "</div>"
        )
        h = h[: m.start()] + gate_html + h[m.end() :]
    return h


def render_summary_section(sec_title: str, sec_body: str, full_md: str) -> str:
    """将顶部「核心结论与总结」渲染为克制清爽的 1 分钟结论仪表盘。"""
    lines = sec_body.splitlines()
    lead_lines = []
    sub_blocks = []
    cur_h3 = None
    cur_buf = []

    for ln in lines:
        if ln.startswith("### "):
            if cur_h3 is not None:
                sub_blocks.append((cur_h3, "\n".join(cur_buf).strip()))
            cur_h3 = ln[4:].strip()
            cur_buf = []
        else:
            if cur_h3 is None:
                lead_lines.append(ln)
            else:
                cur_buf.append(ln)
    if cur_h3 is not None:
        sub_blocks.append((cur_h3, "\n".join(cur_buf).strip()))

    if not sub_blocks:
        banner = render_verdict_banner(sec_body)
        return (
            '<section class="summary-sec">'
            '<div class="sec-head"><span class="sec-no">一</span><h2>一分钟结论</h2><span class="hint">默认展开 · 约 1 分钟读完</span></div>'
            f"{banner}</section>"
        )

    lead_md = "\n".join(lead_lines).strip()
    banner_html = render_verdict_banner(lead_md) if lead_md else ""

    intro_html = ""
    price_html = ""
    procon_html = ""
    action_html = ""
    redline_html = ""
    extra_htmls = []

    for h3_title, h3_body in sub_blocks:
        plain_h3 = re.sub(r"^\d+[\.、\s]+", "", h3_title).strip().rstrip("？?")
        if any(k in plain_h3 for k in ("干嘛", "简介", "是什么", "生意")):
            intro_html = (
                '<div class="block">'
                f'<div class="block-title">{html.escape(plain_h3)}</div>'
                f'<div class="intro">{md_to_html(h3_body)}</div>'
                "</div>"
            )
        elif any(k in plain_h3 for k in ("价格", "赔率", "速查")):
            price_html = render_price_section(h3_body, full_md)
        elif any(k in plain_h3 for k in ("好在哪", "怕什么", "多空", "优劣")):
            procon_html = render_procon_grid(h3_body)
        elif any(k in plain_h3 for k in ("账户", "下一步", "怎么用", "动作")):
            action_html = (
                '<div class="card action">'
                f'<div class="card-hd">{html.escape(plain_h3)}</div>'
                f"{_format_action_body(h3_body)}</div>"
            )
        elif any(k in plain_h3 for k in ("证伪", "红线", "清仓")):
            body_h = re.sub(r"<strong>([^<]*\d[^<]*)</strong>", r"\1", md_to_html(h3_body))
            redline_html = (
                '<div class="card redline">'
                f'<div class="card-hd">{html.escape(plain_h3)}</div>'
                f"{body_h}</div>"
            )
        else:
            extra_htmls.append(
                f'<div class="extra-block"><h3>{html.escape(plain_h3)}</h3>{md_to_html(h3_body)}</div>'
            )

    bottom_grid = ""
    if action_html and redline_html:
        bottom_grid = f'<div class="two">{action_html}{redline_html}</div>'
    elif action_html:
        bottom_grid = action_html
    elif redline_html:
        bottom_grid = redline_html

    # 阅读顺序：裁决横幅 → 价格尺 → 公司简介 → 好在哪/怕什么 → 账户动作/证伪红线
    content = "".join([banner_html, price_html, intro_html, procon_html, bottom_grid] + extra_htmls)
    return (
        '<section class="summary-sec">'
        '<div class="sec-head"><span class="sec-no">一</span><h2>一分钟结论</h2><span class="hint">默认展开 · 约 1 分钟读完</span></div>'
        f"{content}</section>"
    )


# ── 正文结构增强器（全数据驱动，无匹配则原样保留） ──

def _build_ar_chart(headers: list[str], ar_row: list[str], full_md: str) -> str:
    """根据财务表中的应收账款行与 F1 红线自动生成季节性柱状图 SVG。"""
    pts = []
    for h, val in zip(headers[1:], ar_row[1:]):
        if any(k in h for k in ("备注", "来源", "说明")):
            continue
        m = re.search(r"(\d+(?:\.\d+)?)", clean_plain_text(val))
        if not m:
            continue
        v = float(m.group(1))
        label = re.sub(r"[（(][^）)]+[）)]", "", h).strip()
        is_ye = ("全年" in h or "年末" in h or "Q4" in h)
        label = label.replace("全年", "年末")
        pts.append((label, v, "ye" if is_ye else "q3"))
    if len(pts) < 3:
        return ""

    m_f1 = re.search(r"应收账款[^。；;\n]*?(?:回落至|≤)\s*\*{0,2}(\d+(?:\.\d+)?)\s*亿", full_md)
    m_f1_crit = re.search(r"应收(?:账款)?[^。；;\n]*?>\s*\*{0,2}(\d+(?:\.\d+)?)\s*亿", full_md)
    f1_line = float(m_f1.group(1)) if m_f1 else None
    f1_crit = float(m_f1_crit.group(1)) if m_f1_crit else None

    ymax_val = max([p[1] for p in pts] + [x for x in (f1_line, f1_crit) if x])
    step = 10 if ymax_val <= 45 else (20 if ymax_val <= 100 else (50 if ymax_val <= 250 else 100))
    ymax = math.ceil(ymax_val / step) * step

    y = lambda val: 180.0 - val * 160.0 / ymax
    g = []
    for t in range(0, int(ymax) + 1, step):
        g.append(
            f'<line class="gl" x1="50" x2="540" y1="{y(t):.1f}" y2="{y(t):.1f}"/>'
            f'<text class="ax" x="42" y="{y(t)+4:.1f}" text-anchor="end">{t}</text>'
        )

    n = len(pts)
    slot = 490.0 / n
    bw = min(68.0, slot * 0.56)
    for i, (lab, v, k) in enumerate(pts):
        cx = 50.0 + slot * (i + 0.5)
        bar_y = y(v)
        ty = (bar_y + 20.0) if (k == "ye" and (180.0 - bar_y) > 32) else (bar_y - 7.0)
        cls_lv = "lv lv-ye" if (k == "ye" and (180.0 - bar_y) > 32) else "lv"
        g.append(
            f'<rect class="b-{k}" x="{cx - bw/2:.1f}" y="{bar_y:.1f}" width="{bw:.1f}" height="{180.0 - bar_y:.1f}" rx="3"/>'
            f'<text class="{cls_lv}" x="{cx:.1f}" y="{ty:.1f}" text-anchor="middle">{v:.2f}</text>'
            f'<text class="ax" x="{cx:.1f}" y="202" text-anchor="middle">{html.escape(lab)}</text>'
        )

    if f1_line:
        g.append(
            f'<line class="rl" x1="50" x2="540" y1="{y(f1_line):.1f}" y2="{y(f1_line):.1f}"/>'
            f'<text class="rt" x="548" y="{y(f1_line)+4:.1f}">F1 红线 {f1_line:g}</text>'
        )
    if f1_crit and f1_crit != f1_line:
        g.append(
            f'<line class="rl2" x1="50" x2="540" y1="{y(f1_crit):.1f}" y2="{y(f1_crit):.1f}"/>'
            f'<text class="rt" x="548" y="{y(f1_crit)+4:.1f}">致命线 {f1_crit:g}</text>'
        )

    sub = "深色＝年末余额，浅色＝季末余额"
    if f1_line:
        sub += f"；年报需回落到红线 {f1_line:g} 亿以下（F1）。"
    return (
        '<div class="chart">'
        '<div class="chart-t">应收账款（亿元）：季节性波动对比</div>'
        f'<div class="chart-s">{sub}</div>'
        '<svg viewBox="0 0 640 214" role="img" aria-label="应收账款季节性柱状图">'
        + "".join(g)
        + "</svg></div>"
    )


def _enhance_val_table(table_html: str) -> str:
    """将历史分位表（现值 / 中位 / 分位）升级为带 50% 中位线的进度条。"""
    if "分位" not in table_html or "观察窗口" not in table_html:
        return table_html
    rows_m = re.findall(r"<tr>(.*?)</tr>", table_html, flags=re.S)
    if len(rows_m) < 2:
        return table_html
    ths = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<th[^>]*>(.*?)</th>", rows_m[0], flags=re.S)]
    if len(ths) < 2:
        return table_html

    new_ths = [ths[0].split("（")[0]] + [re.sub(r"（[^）]+）", "", h).strip() + " 分位" for h in ths[1:]]
    out = ['<div class="table-wrap"><table class="valp"><thead><tr>' + "".join(f"<th>{html.escape(h)}</th>" for h in new_ths) + "</tr></thead><tbody>"]
    parsed_any = False
    for r in rows_m[1:]:
        tds = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, flags=re.S)]
        if len(tds) != len(ths):
            return table_html
        # 第一列拆出窗口名与括号内样本说明
        m0 = re.match(r"^([^（(]+)[（(](.+)[）)]$", tds[0])
        if m0:
            c0 = f'<strong>{html.escape(m0.group(1).strip())}</strong><br><small style="color:var(--muted)">{html.escape(m0.group(2).strip().replace("，样本 ", " · "))}</small>'
        else:
            c0 = f"<strong>{html.escape(tds[0])}</strong>"
        row_cells = [f"<td>{c0}</td>"]
        for c in tds[1:]:
            m = re.match(r"^(\S+?)(?:（[^）]+）)?\s*/\s*(\S+)\s*/\s*(\d+(?:\.\d+)?)%$", c)
            if not m:
                return table_html
            parsed_any = True
            cur, med, pct = m.group(1), m.group(2), float(m.group(3))
            row_cells.append(
                f'<td><div class="pct"><b>{pct:g}%</b><small>现 {html.escape(cur)} · 中位 {html.escape(med)}</small></div>'
                f'<div class="pbar"><i style="width:{min(100.0, max(0.0, pct)):.1f}%"></i></div></td>'
            )
        out.append("<tr>" + "".join(row_cells) + "</tr>")
    if not parsed_any:
        return table_html
    out.append('</tbody></table></div><p class="cap">条形长度＝历史分位，中间竖线＝50% 分位。</p>')
    return "".join(out)


def _enhance_peer_table(table_html: str) -> str:
    """将同行对比表中用 / 合并的同行拆为每家一行，并为 ROE 列添加横条。"""
    if "ROE" not in table_html or "PE" not in table_html:
        return table_html
    rows_m = re.findall(r"<tr>(.*?)</tr>", table_html, flags=re.S)
    if len(rows_m) < 3:
        return table_html
    ths = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<th[^>]*>(.*?)</th>", rows_m[0], flags=re.S)]
    roe_idx = next((i for i, h in enumerate(ths) if "ROE" in h), -1)
    if roe_idx < 1:
        return table_html

    expanded = []
    max_roe = 0.0
    for idx, r in enumerate(rows_m[1:]):
        tds = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, flags=re.S)]
        if len(tds) != len(ths):
            return table_html
        # 判断是否为斜杠合并行
        parts0 = [x.strip() for x in tds[0].split("/") if x.strip()]
        if len(parts0) >= 3 and all(len([x.strip() for x in td.split("/") if x.strip()]) == len(parts0) for td in tds[1:]):
            split_cols = [[x.strip() for x in td.split("/") if x.strip()] for td in tds]
            for j in range(len(parts0)):
                row_vals = [split_cols[c][j] for c in range(len(tds))]
                # 为 PE/PB/PS 补上 x
                for c in range(1, len(tds)):
                    if c != roe_idx and re.match(r"^\d+(?:\.\d+)?$", row_vals[c]):
                        row_vals[c] += "x"
                expanded.append(("peer", row_vals))
        else:
            kind = "med" if ("中位" in tds[0] or "均值" in tds[0] or "样本" in tds[0]) else ("self" if idx == 0 else "peer")
            expanded.append((kind, tds))

    for kind, vals in expanded:
        if kind != "med":
            m = re.search(r"(\d+(?:\.\d+)?)\s*%", vals[roe_idx])
            if m:
                max_roe = max(max_roe, float(m.group(1)))

    if max_roe <= 0:
        return table_html
    scale = max_roe * 1.04

    head_cells = []
    for i, h in enumerate(ths):
        if i == 0:
            head_cells.append(f"<th>{html.escape(h.split('/')[0].strip())}</th>")
        elif i == roe_idx:
            head_cells.append(f'<th style="min-width:170px">{html.escape(h)}</th>')
        else:
            head_cells.append(f'<th style="text-align: right;">{html.escape(h)}</th>')
    out = [f'<div class="table-wrap"><table><thead><tr>{"".join(head_cells)}</tr></thead><tbody>']

    for kind, vals in expanded:
        cls = f' class="{kind}"' if kind in ("self", "med") else ""
        cells = []
        for i, v in enumerate(vals):
            if i == 0:
                cells.append(f"<td>{html.escape(v)}</td>")
            elif i == roe_idx and kind != "med":
                m = re.search(r"(\d+(?:\.\d+)?)\s*%", v)
                if m:
                    rv = float(m.group(1))
                    cells.append(
                        f'<td><span class="n">{html.escape(v)}</span>'
                        f'<div class="bar"><i style="width:{min(100.0, rv / scale * 100):.1f}%"></i></div></td>'
                    )
                else:
                    cells.append(f"<td>{html.escape(v)}</td>")
            elif i == roe_idx:
                cells.append(f"<td>{html.escape(v)}</td>")
            else:
                v_fmt = re.sub(r"[（(](锚价[^）)]+)[）)]", r"<br>\1", html.escape(v))
                cells.append(f'<td style="text-align: right;">{v_fmt}</td>')
        out.append(f"<tr{cls}>{''.join(cells)}</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _enhance_fin_table(table_html: str, full_md: str) -> str:
    """为财务趋势表高亮最新一期列，若有应收账款行则自动附季节性柱状图。"""
    if "营业收入" not in table_html or "归母净利润" not in table_html:
        return table_html
    rows_m = re.findall(r"<tr>(.*?)</tr>", table_html, flags=re.S)
    if len(rows_m) < 3:
        return table_html
    ths = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<th[^>]*>(.*?)</th>", rows_m[0], flags=re.S)]
    # 找出最后一个数值期列（排除“备注/来源”）
    hl_idx = -1
    for i in range(len(ths) - 1, 0, -1):
        if not any(k in ths[i] for k in ("备注", "来源", "说明")):
            hl_idx = i
            break
    if hl_idx < 1:
        return table_html

    def mark_col(row_html: str) -> str:
        tag_pat = r"(<(?:th|td)[^>]*>)"
        parts = re.split(tag_pat, row_html)
        col = -1
        for k in range(1, len(parts), 2):
            col += 1
            if col == hl_idx:
                parts[k] = parts[k][:-1] + ' class="hl-col">'
        return "".join(parts)

    new_html = table_html.replace("<table>", '<table class="fin">', 1)
    new_html = re.sub(r"<tr>.*?</tr>", lambda m: mark_col(m.group(0)), new_html, flags=re.S)

    # 提取应收账款行画柱状图
    ar_chart = ""
    for r in rows_m[1:]:
        tds = [re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", r, flags=re.S)]
        if tds and "应收账款" in tds[0]:
            ar_chart = _build_ar_chart(ths, tds, full_md)
            break
    return new_html + ar_chart


def _enhance_snapshot_li(body_html: str) -> str:
    """若存在密集的“关键财务与市场快照”列表项，拆分为 4 列指标网格。"""
    m = re.search(r"<li><strong>关键财务与市场快照</strong>[：:]\s*(.*?)</li>", body_html, flags=re.S)
    if not m:
        return body_html
    inner = m.group(1)
    # 抽取末尾来源标签
    srcs = re.findall(r'<span class="src">[^<]+</span>', inner)
    core = re.sub(r'<span class="src">[^<]+</span>', "", inner).strip().rstrip("。.")
    # 按 ； 拆分大段，再按 、/， 拆分（避开括号内）
    segs = re.split(r"[；;](?![^（(]*[）)])", core)
    pairs: list[tuple[str, str, str]] = []
    for seg in segs:
        sub_items = re.split(r"[、，,](?![^（(]*[）)])", seg.strip())
        for item in sub_items:
            item = re.sub(r"</?strong>|</?span[^>]*>", "", item).strip()
            if not item:
                continue
            m_kv = re.match(r"^([^0-9\-+]+?)\s*([\-+]?\d+(?:[.,]\d+)?(?:\s*[–—\-~]\s*\d+(?:\.\d+)?)?\s*(?:亿元|亿|万元|万|元/股|元|%|倍|x)?)(.*)$", item)
            if m_kv:
                k = m_kv.group(1).strip("：: ")
                v = m_kv.group(2).strip()
                d = m_kv.group(3).strip("（）() ")
                pairs.append((k, v, d))
    if len(pairs) < 6:
        return body_html

    cells = []
    for k, v, d in pairs:
        d_html = f'<span class="d">{html.escape(d)}</span>' if d else ""
        cells.append(f'<div class="stat"><span class="k">{html.escape(k)}</span><span class="v">{html.escape(v)}</span>{d_html}</div>')
    grid = (
        '<li class="snap"><strong>关键财务与市场快照</strong>'
        f'<div class="stat-grid">{"".join(cells)}</div>'
        + "".join(srcs)
        + "</li>"
    )
    return body_html[: m.start()] + grid + body_html[m.end() :]


def enhance_detail_html(body_html: str, full_md: str) -> str:
    """对详细折叠章节的 HTML 做统一排版增强。"""
    # 1) 来源标注 〔...〕 → 浅灰小标签
    body_html = re.sub(r"〔([^〕]+)〕", r'<span class="src">\1</span>', body_html)

    # 2) h3 括号副标题缩为 <small>、去掉多余表情
    body_html = re.sub(r"<h3>\s*(?:⚠️|🚀|📌|🟢|🟡|🔴)\s*", "<h3>", body_html)
    body_html = re.sub(r"<h3>([^<（]+)（(.*?)）</h3>", r"<h3>\1<small>\2</small></h3>", body_html)

    # 3) 表格专项增强
    def process_table(m: re.Match) -> str:
        t = m.group(0)
        if "观察窗口" in t and "分位" in t:
            return _enhance_val_table(t)
        if "ROE" in t and "PE" in t and ("同行" in t or "样本" in t or "中位" in t):
            return _enhance_peer_table(t)
        if "营业收入" in t and "归母净利润" in t:
            return _enhance_fin_table(t, full_md)
        if "量化证伪条件" in t or "触发后动作" in t:
            t = t.replace("<table>", '<table class="ftable">', 1)
            t = t.replace("<strong>无条件清仓</strong>", '<span class="tag crit">无条件清仓</span>')
            t = t.replace("<strong>清仓</strong>", '<span class="tag crit">清仓</span>')
            t = t.replace("<strong>停建/减半复核</strong>", '<span class="tag warn">停建/减半复核</span>')
            return t
        if "覆盖状态" in t:
            return t.replace("<table>", '<table class="dims">', 1)
        return t

    body_html = re.sub(r'<div class="table-wrap"><table>.*?</table></div>', process_table, body_html, flags=re.S)

    # 4) 三情景标签 & 状态徽章统一
    body_html = re.sub(r"🔴\s*<strong>悲观（([^）]+)）</strong>", r'<span class="sc sc-bear">悲观</span><br><small>权重 \1</small>', body_html)
    body_html = re.sub(r"🟢\s*<strong>中性（([^）]+)）</strong>", r'<span class="sc sc-base">中性</span><br><small>权重 \1</small>', body_html)
    body_html = re.sub(r"🔵\s*<strong>乐观（([^）]+)）</strong>", r'<span class="sc sc-bull">乐观</span><br><small>权重 \1</small>', body_html)
    body_html = body_html.replace("✅ 已覆盖", '<span class="tag ok">已覆盖</span>')
    body_html = body_html.replace("⚠️ 存疑提示", '<span class="tag warn">存疑</span>')
    body_html = re.sub(r"🟢\s*(健康)", r'<span class="tag ok">\1</span>', body_html)
    body_html = re.sub(r"🟡\s*(关注偏健康|关注 / 偏健康|关注|中)", r'<span class="tag warn">\1</span>', body_html)

    # 5) 关键财务与市场快照拆为指标网格
    body_html = _enhance_snapshot_li(body_html)

    # 6) 收敛正文纯数字加粗
    body_html = re.sub(r"<strong>([^<]*\d[^<]*)</strong>", r'<span class="n">\1</span>', body_html)
    return body_html


def parse_report(md_text: str):
    lines = md_text.splitlines()
    title = "公司深度研究报告"
    meta_lines = []
    idx = 0

    while idx < len(lines) and not lines[idx].strip():
        idx += 1
    if idx < len(lines) and lines[idx].startswith("# "):
        title = lines[idx][2:].strip()
        idx += 1

    while idx < len(lines):
        s = lines[idx].strip()
        if not s or s == "---":
            idx += 1
            continue
        if s.startswith(">"):
            meta_lines.append(s.lstrip(">").strip())
            idx += 1
            continue
        break

    body_lines = lines[idx:]
    sections = []
    cur_title = None
    cur_buf = []

    for ln in body_lines:
        if ln.startswith("## "):
            if cur_title is not None:
                sections.append((cur_title, "\n".join(cur_buf).strip()))
            elif any(x.strip() for x in cur_buf):
                sections.append(("核心摘要", "\n".join(cur_buf).strip()))
            cur_title = ln[3:].strip()
            cur_buf = []
        else:
            cur_buf.append(ln)
    if cur_title is not None:
        sections.append((cur_title, "\n".join(cur_buf).strip()))
    elif any(x.strip() for x in cur_buf):
        sections.append(("正文", "\n".join(cur_buf).strip()))

    footer_note = ""
    if sections:
        last_title, last_body = sections[-1]
        m = re.search(r"\n---\s*\n>\s*\*?([^*\n]*免责声明[^*\n]*)\*?\s*$", last_body)
        if not m:
            m = re.search(r"\n>\s*\*?([^*\n]*不构成投资建议[^*\n]*)\*?\s*$", last_body)
        if m:
            footer_note = clean_plain_text(m.group(1))
            sections[-1] = (last_title, last_body[: m.start()].strip())

    return title, meta_lines, sections, footer_note


def is_summary_section(sec_title: str) -> bool:
    return any(k in sec_title for k in SUMMARY_KEYWORDS)


def is_appendix_section(sec_title: str) -> bool:
    return any(k in sec_title for k in APPENDIX_KEYWORDS) or sec_title.startswith("附录")


def render_hero(title: str, meta_lines: list[str], summary_body: str, full_md: str) -> str:
    """渲染个股简报式抬头。"""
    # 解析公司名与股票代码
    m_code = re.search(r"[（(\s](\d{6}(?:\.[A-Z]{2})?|\d{5}\.HK)[）)\s·]", title)
    code = m_code.group(1) if m_code else ""
    name = re.sub(r"[（(]\d{6}(?:\.[A-Z]{2})?[）)]", "", title)
    name = re.sub(r"\s*\d{6}(?:\.[A-Z]{2})?\s*", " ", name)
    name = re.sub(r"[·\s]*深度研究报告.*$", "", name).strip() or title

    # 交易所 + 行业 kicker
    kicker_parts = ["公司深度研究"]
    if code.endswith(".BJ"):
        kicker_parts.append("北交所")
    elif code.endswith(".SH"):
        kicker_parts.append("沪市")
    elif code.endswith(".SZ"):
        kicker_parts.append("深市")
    elif code.endswith(".HK"):
        kicker_parts.append("港股")
    m_ind = re.search(r"所属行业\*{0,2}[：:]\s*([^\s—\-（(\n]+)", full_md)
    if m_ind:
        kicker_parts.append(clean_plain_text(m_ind.group(1)))

    # 副标题 tagline
    tagline = ""
    m_tag = re.search(r"是\*\*([^*]+)\*\*的(开创者[^。；;\n（(]*)", full_md)
    if m_tag:
        tagline = m_tag.group(1) + m_tag.group(2)
        m_champ = re.search(r"工信部[“\"]([^”\"]+)[”\"]", full_md)
        if m_champ:
            tagline += " · 工信部" + m_champ.group(1)

    # 从 meta_lines 抽取基准股价、总市值与剩余 meta
    price_val = ""
    mcap_val = ""
    meta_parts = []
    for ln in meta_lines:
        for seg in [p.strip() for p in re.split(r"\s*[｜|]\s*", ln) if p.strip()]:
            plain = clean_plain_text(seg)
            m_px = re.search(r"(?:基准股价|收盘|现价)[：:\s]*(\d+(?:\.\d+)?)\s*元", plain)
            if m_px and not price_val:
                price_val = m_px.group(1)
                if plain.startswith("基准股价"):
                    continue
            m_mc = re.search(r"(?:总市值|市值)[：:\s]*(\d+(?:\.\d+)?\s*亿元?)", plain)
            if m_mc and not mcap_val:
                mcap_val = m_mc.group(1)
                if plain.startswith("总市值"):
                    continue
            meta_parts.append(plain)

    tone, pill, _ = extract_verdict_info(summary_body.split("### ")[0] if "### " in summary_body else summary_body)
    stamp = shorten_stamp(pill)

    side_parts = []
    if price_val:
        side_parts.append(f'<div class="px"><span class="px-v">{html.escape(price_val)}</span><span class="px-u">元</span></div>')
        sub = f"基准收盘价 · 总市值 {html.escape(mcap_val)}" if mcap_val else "基准收盘价"
        side_parts.append(f'<div class="px-sub">{sub}</div>')
    if stamp:
        side_parts.append(f'<span class="stamp {tone}">{html.escape(stamp)}</span>')

    code_html = f'<span class="code">{html.escape(code)}</span>' if code else ""
    tag_html = f'<p class="tagline">{html.escape(tagline)}</p>' if tagline else ""
    meta_html = f'<div class="meta">{" ｜ ".join(html.escape(p) for p in meta_parts)}</div>' if meta_parts else ""
    side_html = f'<div class="hero-side">{"".join(side_parts)}</div>' if side_parts else ""

    return (
        '<header class="hero">'
        '<div class="hero-main">'
        f'<div class="kicker">{" · ".join(html.escape(x) for x in kicker_parts)}</div>'
        f"<h1>{html.escape(name)}{code_html}</h1>"
        f"{tag_html}{meta_html}"
        "</div>"
        f"{side_html}"
        "</header>"
    )


def build_html(md_text: str, source_name: str) -> str:
    title, meta_lines, sections, footer_note = parse_report(md_text)

    summary_secs = []
    detail_secs = []
    appendix_secs = []

    for sec_title, sec_body in sections:
        sec_body = re.sub(r"\n---\s*$", "", sec_body).strip()
        if is_appendix_section(sec_title):
            appendix_secs.append((sec_title, sec_body))
        elif is_summary_section(sec_title) and not summary_secs:
            summary_secs.append((sec_title, sec_body))
        else:
            detail_secs.append((sec_title, sec_body))

    if not summary_secs and detail_secs:
        summary_secs.append(detail_secs.pop(0))

    blocks = []

    for sec_title, sec_body in summary_secs:
        blocks.append(render_summary_section(sec_title, sec_body, md_text))

    if detail_secs or appendix_secs:
        blocks.append(
            '<div class="divider-bar">'
            '<span class="t">详细研究论证与附录</span><span>默认收起，点击展开</span><span class="line"></span>'
            '<button class="btn" type="button" onclick="toggleAll(true)">全部展开</button>'
            '<button class="btn" type="button" onclick="toggleAll(false)">全部收起</button>'
            "</div>"
        )

    for sec_title, sec_body in detail_secs:
        no, clean_t = split_heading_label(sec_title)
        summary_text, clean_body = extract_section_summary(sec_body)
        body_html = enhance_detail_html(md_to_html(clean_body), md_text)
        meta_span = f'<span class="fold-meta">{html.escape(summary_text)}</span>' if summary_text else ""
        blocks.append(
            f'<details class="fold">'
            f'<summary><span class="no">{html.escape(no)}</span><span>{split_role_title(clean_t)}</span>{meta_span}</summary>'
            f'<div class="body">{body_html}</div>'
            f"</details>"
        )

    for sec_title, sec_body in appendix_secs:
        no, clean_t = split_heading_label(sec_title)
        if no in ("〇", "⓪", "章节"):
            no = "附录"
        summary_text, clean_body = extract_section_summary(sec_body)
        body_html = enhance_detail_html(md_to_html(clean_body), md_text)
        meta_span = f'<span class="fold-meta">留痕：{html.escape(summary_text)}</span>' if summary_text else ""
        blocks.append(
            f'<details class="fold appendix">'
            f'<summary><span class="no">{html.escape(no)}</span><span>{split_role_title(clean_t)}</span>{meta_span}</summary>'
            f'<div class="body">{body_html}</div>'
            f"</details>"
        )

    if not footer_note:
        footer_note = "本报告基于公开披露信息与工作区既定数据快照编制，仅供个人投资研究使用，不构成投资建议。"

    summary_body = summary_secs[0][1] if summary_secs else ""
    hero_html = render_hero(title, meta_lines, summary_body, md_text)

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(title)}</title>
<style>{CSS}</style>
</head>
<body>
<div class="wrap">
  {hero_html}
  {"".join(blocks)}
  <footer>
    <div>{html.escape(footer_note)}</div>
    <div style="margin-top:4px;opacity:.8">底稿来源：<code>{html.escape(source_name)}</code> · 由 <code>工具/render_report.py</code> 自动生成</div>
  </footer>
</div>
<script>
function toggleAll(open){{
  document.querySelectorAll('details.fold').forEach(d => d.open = open);
}}
window.addEventListener('beforeprint', () => toggleAll(true));
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="将公司研究报告 Markdown 渲染为两层折叠 HTML")
    ap.add_argument("input_md", help="输入的 Markdown 研究报告路径")
    ap.add_argument("-o", "--output", help="输出的 HTML 路径（默认同目录同名 .html）")
    args = ap.parse_args()

    src = pathlib.Path(args.input_md).resolve()
    if not src.is_file():
        print(f"❌ 找不到输入文件：{src}", file=sys.stderr)
        sys.exit(1)

    out = pathlib.Path(args.output).resolve() if args.output else src.with_suffix(".html")
    md_text = src.read_text(encoding="utf-8-sig")
    html_out = build_html(md_text, src.name)
    out.write_text(html_out, encoding="utf-8")
    print(f"✅ 已生成 HTML 研究报告：{out}")


if __name__ == "__main__":
    main()
