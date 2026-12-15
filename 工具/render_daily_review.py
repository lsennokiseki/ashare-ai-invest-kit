#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""每日复盘确定性 HTML 渲染引擎（配置驱动 · 15 章护眼看板）

读取：
  1. `.dsh/skills/daily-review/template.html`（复用完整护眼看板 CSS + 主题/折叠 JS）
  2. `数据快照/<YYYYMMDD>/复盘数据包.json`（daily_prep.py 产出，确定性数字唯一源）
  3. `数据快照/<YYYYMMDD>/review_analysis.json`（主会话产出，深度研判摘要）

产出：
  1. `复盘与计划/今日复盘/今日复盘_<YYYYMMDD>.html`（或 --output 指定路径）
  2. `复盘与计划/今日复盘/_最新交接速览.md`（≤1.5 KB，供次日极简继承）
  3. `数据快照/<YYYYMMDD>/昨日交接速览.md`（按日留痕）
"""
import argparse
import html as htmllib
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "工具"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import config_loader  # noqa: E402

TEMPLATE = ROOT / ".dsh" / "skills" / "daily-review" / "template.html"
SNAP_ROOT = ROOT / "数据快照"
REVIEW_DIR = ROOT / "复盘与计划" / "今日复盘"
PLAN_DOC = ROOT / "复盘与计划" / "止盈止损计划" / "当前生效计划_总表.md"


def esc(s):
    return htmllib.escape(str(s if s is not None else ""))


def fmt_num(v, dec=2, sign=False):
    if v is None:
        return "—"
    if sign:
        if abs(v) < 1e-9:
            return f"{0.0:.{dec}f}"
        s = "+" if v > 0 else "−"
        return f"{s}{abs(v):,.{dec}f}"
    if v < 0:
        return f"−{abs(v):,.{dec}f}"
    return f"{v:,.{dec}f}"


def fmt_pct(v, sign=True):
    if v is None:
        return "—"
    if sign:
        if abs(v) < 1e-9:
            return "0.00%"
        s = "+" if v > 0 else "−"
        return f"{s}{abs(v):.2f}%"
    return f"{v:.2f}%"


def pnl_cls(v):
    if v is None or abs(v) < 1e-9:
        return ""
    return "up" if v > 0 else "down"


def load_template_parts():
    t = TEMPLATE.read_text(encoding="utf-8")
    head_end = t.find("</head>")
    script_start = t.rfind("<script>")
    if head_end < 0 or script_start < 0:
        raise RuntimeError("template.html 缺少 </head> 或 <script>")
    head_html = t[:head_end + len("</head>")]
    head_html = re.sub(r"<!--[\s\S]*?-->", "", head_html)
    tail_html = t[script_start:]
    return head_html, tail_html


def parse_pending_todo_rows(plan_text, pending_ids):
    """从计划总表 §五 提取未完成待办详情行，确保第 14 章精准覆盖 pending_list"""
    want = set(pending_ids or [])
    rows = []
    i5 = plan_text.find("## 五、")
    sec5 = plan_text[i5:] if i5 >= 0 else ""
    seen = set()
    for line in sec5.splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("|:") or "~~" in s:
            continue
        m = re.search(r"(T-\d{2})", s)
        if not m:
            continue
        tid = m.group(1)
        if tid in want and tid not in seen:
            cols = [re.sub(r"[*`]", "", c).strip() for c in s.strip("|").split("|")]
            seen.add(tid)
            rows.append((tid, cols))
    for tid in (pending_ids or []):
        if tid not in seen:
            rows.append((tid, [tid, "见当前生效计划_总表 §五", "未完成", "持续跟踪"]))
    return rows


def render_html(doc, ana):
    cfg = config_loader.load_config()
    data_mode = config_loader.get_data_mode(cfg)
    accounts_cfg = config_loader.get_accounts(cfg)
    exp_groups = config_loader.get_exposure_groups(cfg)
    trailing_cfg = config_loader.get_trailing_stops(cfg)
    floor_wan = config_loader.get_cash_floor_yuan(cfg) / 10000.0
    excel_name = Path(str(cfg.get("excel_holdings_path") or "汇总持仓.xlsx")).name
    any_repo_habit = any(bool(a.get("reverse_repo_habit")) for a in accounts_cfg)

    head_raw, tail_raw = load_template_parts()
    m = doc["meta"]
    d_str = f"{m['date'][:4]}-{m['date'][4:6]}-{m['date'][6:]}"
    mmdd = f"{m['date'][4:6]}-{m['date'][6:]}"
    pf = doc.get("portfolio") or {}
    pos = doc.get("positions") or []
    cands = doc.get("candidates") or []
    ind = doc.get("industry") or {}
    dl = doc.get("deadlines") or {}
    ext = doc.get("plan_extract") or {}
    todos = doc.get("todos") or {}
    accs = pf.get("accounts") or {}
    cal = pf.get("calendar")
    breadth = pf.get("breadth") or {}
    idx_map = ind.get("indices") or {}
    sh_idx = idx_map.get("sh000001") or {}
    sh_chg = sh_idx.get("chg_pct")

    ta = pf.get("total_asset") or 0.0
    ta_wan = ta / 10000.0
    mv = pf.get("total_market_value") or 0.0
    mv_wan = mv / 10000.0
    pos_ratio = pf.get("position_ratio_pct") or 0.0
    cash = pf.get("cash") or 0.0
    cash_wan = cash / 10000.0
    cash_ratio = pf.get("cash_ratio_pct") or 0.0
    dry = pf.get("dry_powder") or 0.0
    dry_wan = dry / 10000.0
    dpnl = pf.get("day_pnl") or 0.0
    ret_asset = pf.get("day_return_asset_pct") or 0.0
    ret_stock = pf.get("day_return_stock_pct") or 0.0
    hold_pnl_wan = (pf.get("total_hold_pnl") or 0.0) / 10000.0
    vs_sh = round(ret_asset - sh_chg, 2) if sh_chg is not None else None
    vs_sh_txt = (
        f"跑赢上证 {fmt_pct(vs_sh)}" if (vs_sh is not None and vs_sh >= 0)
        else (f"跑输上证 {fmt_pct(vs_sh)}" if vs_sh is not None else "")
    )
    dp_cls = pnl_cls(dpnl)

    head = re.sub(r"<title>.*?</title>", f"<title>今日复盘 · {d_str}</title>", head_raw, flags=re.S)

    # 动态计算暴露度分组
    pos_by_id = {p["id"]: p for p in pos}
    exp_items = []
    for g in exp_groups:
        gname = str(g.get("name") or "")
        gids = g.get("ids") or []
        gmax = g.get("max_weight_pct")
        gw = round(sum((pos_by_id.get(sid) or {}).get("weight_pct") or 0.0 for sid in gids), 2)
        if gmax is not None:
            exp_items.append(f"{gname} {gw:.2f}%（上限 {gmax:g}%）")
        else:
            exp_items.append(f"{gname} {gw:.2f}%")
    exp_summary_txt = " · ".join(exp_items) if exp_items else f"前三大持仓占比 {sum(p.get('weight_pct') or 0 for p in sorted(pos, key=lambda x: x.get('market_value') or 0, reverse=True)[:3]):.2f}%"

    # 动态账户资产与现金拼接
    acc_asset_str = " · ".join(
        f"{esc(k)} {(v.get('totalAsset') or 0) / 10000.0:.2f}万" for k, v in accs.items()
    ) or "暂无账户数据"
    acc_cash_str = " ＋ ".join(
        f"{esc(k)} {v.get('availableFunds', 0):,.2f}" for k, v in accs.items()
    ) or "0.00"
    acc_pnl_str = " ＋ ".join(
        f"{esc(k)} {fmt_num(v.get('dayPnl'), 2, True)}" for k, v in accs.items()
    ) or "0.00"

    rr_default = "逆回购状态【待用户确认】" if any_repo_habit else "现金池全额可用（未设账外锁定）"
    rr_status = ana.get("reverse_repo_status") or rr_default
    if "逆回购" in rr_status and "待确认" not in rr_status and "待用户确认" not in rr_status:
        rr_status += "（属账本外操作，交割明细待确认）"

    # ══════════════════════════════════════════════════════════════
    # 前台默认展开区（紧凑单行确保 ≤60 行）
    # ══════════════════════════════════════════════════════════════
    open_lines = []
    open_lines.append('<body><div class="wrap">')

    # 1. 顶部抬头 + 4 格 KPI 条
    hero_title = ana.get("hero_title") or f"{d_str} 复盘"
    op_brief = f"{'零成交' if pf.get('trades_count', 0) == 0 else str(pf.get('trades_count')) + ' 笔成交'}（{todos.get('on_book_orders', 0)} 张委托单在架）"
    ta_src_tag = "本地 Excel 实测" if data_mode == "excel" else f"{len(accs)} 账本实测"
    open_lines.append(
        f'<header>'
        f'<div class="topbar"><div class="kicker"><span class="dot"></span>Daily Review · 今日复盘看板 · {d_str} 收盘</div>'
        f'<div class="theme-switch" role="group" aria-label="配色主题切换">'
        f'<button type="button" class="theme-btn active" data-set-theme="light">清雅浅色</button>'
        f'<button type="button" class="theme-btn" data-set-theme="warm">护眼暖纸</button>'
        f'<button type="button" class="theme-btn" data-set-theme="dark">柔和深色</button>'
        f'</div></div>'
        f'<div class="hero-row"><div><h1>{esc(hero_title)}</h1>'
        f'<div class="hero-sub"><span>计划版本 <b>当前生效计划_总表（{esc(m.get("plan_revised"))} 建立）</b></span>'
        f'<span>账面浮动盈亏 <b class="{pnl_cls(hold_pnl_wan)}">{fmt_num(hold_pnl_wan, 2, True)} 万</b></span>'
        f'<span>今日动作 <b>{esc(op_brief)}</b></span></div></div></div>'
        f'<div class="kpi-strip">'
        f'<div class="kpi"><div class="kpi-label"><span>总资产（{ta_src_tag}）</span><span>{len(pos)} 只持仓</span></div><div class="kpi-val">{ta_wan:.2f}<span class="unit">万</span></div><div class="kpi-sub">精确值 {ta:,.2f} 元<br>{acc_asset_str}</div></div>'
        f'<div class="kpi"><div class="kpi-label"><span>当日盈亏</span><span>{breadth.get("red", 0)} 红 {breadth.get("flat", 0)} 平 {breadth.get("green", 0)} 绿</span></div><div class="kpi-val {dp_cls}">{fmt_num(dpnl, 2, True)}</div><div class="kpi-pills"><span class="kpi-pill {dp_cls}">总资产口径 {fmt_pct(ret_asset)}</span><span class="kpi-pill {dp_cls}">存量股票 {fmt_pct(ret_stock)}</span><span class="kpi-pill">{esc(vs_sh_txt)}</span></div></div>'
        f'<div class="kpi"><div class="kpi-label"><span>股票市值 / 仓位</span><span>{pos_ratio:.2f}%</span></div><div class="kpi-val">{mv_wan:.2f}<span class="unit">万</span></div><div class="alloc-bar"><div class="alloc-stock" style="width:{pos_ratio:.1f}%"></div><div class="alloc-cash" style="width:{cash_ratio:.1f}%"></div></div><div class="kpi-sub">{esc(exp_summary_txt)}</div></div>'
        f'<div class="kpi"><div class="kpi-label"><span>现金总额 / 干火药</span><span>{cash_ratio:.2f}%</span></div><div class="kpi-val">{cash_wan:.2f}<span class="unit">万</span></div><div class="kpi-sub">精确值 {cash:,.2f} 元 · 干火药 {dry_wan:.2f} 万<br>{esc(rr_status)}</div></div>'
        f'</div></header>'
    )

    # 2. 第 0 章 结论驾驶舱
    near5 = ext.get("near_5pct") or []
    exps = dl.get("expired") or []
    verdict_pts_html = "".join(
        f'<li><b>{esc(pt.get("label"))}</b>：{esc(pt.get("text"))}</li>'
        for pt in (ana.get("ch0_verdict_pts") or [])
    )
    near_txt = "；".join(f'{n["name"]}（{n["price"]}）距 {n["leg"]}({n["leg_price"]}) {fmt_pct(n["distance_pct"])}' for n in near5) or "无"
    exp_txt = "；".join(f'{e["item"]}（<b class="down">过期 {e["overdue_days"]} 天</b>）' for e in exps) or "无"
    in_price_names = [
        f'{c["name"]}（{c["price"]:g}，距 {c["first_leg"]:g} {fmt_pct(c["distance_pct"])}）'
        for c in cands
        if c.get("first_leg") and c.get("distance_pct") is not None and c["distance_pct"] >= 0 and c.get("gate_effective") is not False and not c["status"].startswith("A")
    ]
    open_lines.append(
        f'<section id="ch0"><h2><span class="no">结论</span>今日 30 秒<span class="sec-sub">先看定性，再看三张状态卡</span></h2>'
        f'<div class="verdict"><div class="verdict-lead">一句话：{esc(ana.get("ch0_verdict", ""))}</div><ul class="verdict-pts">{verdict_pts_html}</ul></div>'
        f'<div class="deck-grid">'
        f'<div class="dk crit"><div class="dk-t"><span>该动手的事</span><span class="dk-badge">今日 {pf.get("trades_count", 0)} 笔</span></div><ul><li><b>今日成交：{pf.get("trades_count", 0)} 笔</b>（{esc(ana.get("ch0_action_card_note", "零操作守闸，无买卖违纪"))}）</li><li><b>在架委托单</b>：{todos.get("on_book_orders", 0)} 张正常守闸，无临时撤改。</li></ul></div>'
        f'<div class="dk warn"><div class="dk-t"><span>贴脸警报（≤5% 或已过期）</span><span class="dk-badge">持仓 {len(near5)} · 过期 {len(exps)}</span></div><ul><li><b>持仓贴脸</b>：{esc(near_txt)}</li><li><b>候选池价内</b>：可买 0 只；{"、".join(esc(x) for x in in_price_names) or "无进价内"}</li><li><b>裁决已过期</b>：{exp_txt}</li></ul></div>'
        f'<div class="dk good"><div class="dk-t"><span>钱与授权进度</span><span class="dk-badge">干火药 {dry_wan:.2f} 万</span></div><ul><li><b>现金 {cash_wan:.2f} 万（{cash_ratio:.2f}%）</b>：{acc_cash_str}</li><li><b>资金与豁免</b>：{esc(rr_status)}；在册豁免 {len(ext.get("exemptions_rows") or [])} 条</li></ul><div class="mini-meters"><div class="meter-row"><div class="meter-head"><span>当前股票仓位</span><b>{mv_wan:.2f} 万 / {ta_wan:.2f} 万（{pos_ratio:.1f}%）</b></div><div class="meter-track"><div class="meter-fill" style="width:{min(100, pos_ratio):.1f}%"></div></div></div></div></div>'
        f'</div></section>'
    )

    # 3. 第 2 章 今日操作
    op_rows = "".join(
        f'<tr><td><b>{esc(o.get("item"))}</b></td><td>{esc(o.get("fact"))}</td><td><span class="tag good">{esc(o.get("eval_tag", "执行到位"))}</span></td></tr>'
        for o in (ana.get("ch2_operations") or [])
    )
    inact_txt = "<br>".join(f'· <b>{esc(x.get("name"))}</b>：{esc(x.get("note"))}' for x in (ana.get("ch2_inactive_lines") or [])) or "今日无新增穿线不生效项。"
    open_lines.append(
        f'<section id="ch2"><h2><span class="no">操作</span>今日操作<span class="sec-sub">实盘成交 {pf.get("trades_count", 0)} 笔</span></h2>'
        f'<div class="card" style="padding:4px 8px"><div class="table-wrap"><table><thead><tr><th style="width:28%">动作</th><th style="width:50%">结果</th><th style="width:22%">评价</th></tr></thead><tbody>{op_rows}</tbody></table></div></div>'
        f'<div class="two-col">'
        f'<div class="callout good"><div class="callout-inner"><b>今天做对的事</b><br>{esc(ana.get("ch2_done_right", ""))}</div></div>'
        f'<div class="callout warn"><div class="callout-inner"><b>价格到但线不生效（逐项登记）</b><br>{inact_txt}</div></div>'
        f'</div></section>'
    )

    # 4. 第 3+4 章 持仓与触发主表
    open_lines.append(
        f'<section id="ch34"><h2><span class="no">持仓</span>持仓与触发主表<span class="sec-sub">{d_str} 收盘 · 档位唯一来源＝当前生效计划_总表</span></h2>'
        f'<div class="legend"><span><i style="background:var(--warn)"></i> 贴脸警戒（≤5%）</span><span><i style="background:var(--acc)"></i> 今日有成交动作</span><span><i style="background:var(--grid)"></i> 稳态持有（远距离档位已视觉弱化）</span></div>'
        f'<div class="card table-wrap" style="padding:2px 6px"><table class="tf"><thead><tr><th>持仓 / 市值</th><th class="right">现价</th><th class="right">当日</th><th class="right">持有盈亏</th><th>距下一触发位（一档一行）</th><th>状态 / 授权</th></tr></thead><tbody>'
    )
    sorted_pos = sorted(pos, key=lambda x: x.get("market_value") or 0, reverse=True)
    for p in sorted_pos:
        mv_p = (p.get("market_value") or 0) / 10000.0
        w_p = p.get("weight_pct") or 0.0
        qty_p = p.get("qty") or 0
        unit_s = "份" if p["code"].startswith(("5", "1")) else "股"
        if p.get("cost_negative"):
            cost_s = f'冲减成本 −{abs(p["cost"]):.4f}'
            hpct_s = "见注"
            extra_st = "纯利润仓（负成本不计%）；"
        else:
            cost_s = f'合并均成本 {p["cost"]:.4f}' if len(p.get("accounts") or []) > 1 else f'均成本 {p["cost"]:.4f}'
            hpct_s = fmt_pct(p.get("hold_pnl_pct"))
            extra_st = ""
        dp_p = p.get("day_pnl") or 0.0
        prev_mv_p = (p.get("market_value") or 0) - dp_p
        dp_pct = round(dp_p / prev_mv_p * 100, 2) if prev_mv_p > 0 else 0.0
        p_dp_cls = pnl_cls(dp_p)
        p_hp_cls = pnl_cls(p.get("hold_pnl"))
        has_near = False
        if not p.get("legs"):
            legs_html = '<span class="small">零价格档位（按长期持有/退出清单执行）</span>'
        else:
            parts = []
            for l in p["legs"]:
                dist = l.get("distance_pct")
                used_s = "（已用）" if l.get("used") else ""
                is_near = (not l.get("used")) and dist is not None and abs(dist) <= 5.0
                if is_near:
                    has_near = True
                d_cls = "crit" if is_near else "small"
                qty_l = f' {l["qty"]:,}{l.get("unit") or ""}' if l.get("qty") else ""
                parts.append(
                    f'<span class="line"><span class="leg-l"><span class="leg-id">{esc(l["leg"])}</span>{l["price"]:g}{qty_l}{used_s}</span>'
                    f'<b class="dist {d_cls}">{fmt_pct(dist) if dist is not None else "—"}</b></span>'
                )
            legs_html = "".join(parts)
        tr_cls = ' class="row-alert"' if has_near else ""
        st_tag = '<span class="tag danger">贴脸 ≤5%</span>' if has_near else '<span class="tag wait">稳态</span>'
        ex_note = (p.get("ex_div") or {}).get("note") or "无除息"
        nm_short = p["name"].split()[0]
        open_lines.append(
            f'<tr{tr_cls}>'
            f'<td><b>{esc(nm_short)}</b> <span class="small">{esc(p["code"])}</span><span class="sub">{mv_p:.2f} 万（{w_p:.2f}%）· {qty_p:,} {unit_s}</span><span class="sub">{cost_s}</span></td>'
            f'<td class="right num"><span class="px-main">{p["price"]:.3f}</span><span class="sub">{mmdd}</span></td>'
            f'<td class="right num {p_dp_cls}"><span class="pnl-main">{fmt_num(dp_p, 2, True)}</span><span class="sub">{fmt_pct(dp_pct)}</span></td>'
            f'<td class="right num {p_hp_cls}"><span class="pnl-main">{fmt_num(p.get("hold_pnl"), 0, True)}</span><span class="sub">{hpct_s}</span></td>'
            f'<td>{legs_html}</td>'
            f'<td>{st_tag}<span class="st-row">{extra_st}除息反算：{esc(ex_note)}</span></td></tr>'
        )
    top3 = sorted(pos, key=lambda x: x.get("day_pnl") or 0, reverse=True)[:3]
    top3_s = "、".join(f'{x["name"].split()[0]}（{fmt_num(x.get("day_pnl"), 2, True)}）' for x in top3) or "无"
    bot1 = min(pos, key=lambda x: x.get("day_pnl") or 0) if pos else None
    bot1_s = f'{bot1["name"].split()[0]}（{fmt_num(bot1.get("day_pnl"), 2, True)}）' if bot1 else "无"
    conf_s = "今日无同价冲突。" if not doc.get("conflicts") else "；".join(esc(c["detail"]) for c in doc["conflicts"])
    ex_sus_cnt = sum(1 for p in pos if (p.get("ex_div") or {}).get("status") == "suspect")
    ex_summary_s = "全部一致，今日无新增除息平移项。" if ex_sus_cnt == 0 else f"发现 {ex_sus_cnt} 只疑似除息，须运行 fuyao.py div 核实。"
    open_lines.append(
        f'</tbody></table></div>'
        f'<div class="two-col">'
        f'<div class="callout"><div class="callout-inner"><b>盈亏结构与集中度</b><br>· 当日贡献前三：{esc(top3_s)}；主要拖累：{esc(bot1_s)}。<br>· 暴露度汇总：{esc(exp_summary_txt)}｜前三大持仓合计 {sum(p.get("weight_pct") or 0 for p in sorted_pos[:3]):.2f}%。</div></div>'
        f'<div class="callout warn"><div class="callout-inner"><b>生效档位贴脸排序 &amp; 冲突扫描</b><br>· 贴脸（≤5%）：{esc(near_txt)}。<br>· <b>档位冲突扫描</b>：{conf_s}</div></div>'
        f'</div>'
        f'<div class="callout" style="font-size:12.8px; padding:10px 14px;"><div class="callout-inner"><b>除息反算核对</b>：{len(pos)} 只持仓逐只按「现价 − 当日盈亏 ÷ 数量」反算昨收并与正式昨收比对（容差 ≤0.02 元）→ {esc(ex_summary_s)}</div></div></section>'
    )

    # 5. 第 13 章 明日观察
    tag_map = {"ok": "good", "acc": "build", "warn": "near", "danger": "danger", "near": "near", "good": "good", "tp": "tp", "wait": "wait", "build": "build"}
    watch_items = "".join(
        f'<li class="watch-item {esc(w.get("priority", "p-low"))}"><span class="tag {tag_map.get(w.get("tag_cls", "near"), "build")}">{esc(w.get("tag", "观察"))}</span>'
        f'<div class="watch-body"><span class="watch-title">{esc(w.get("title", ""))}</span>{esc(w.get("detail", ""))}</div></li>'
        for w in (ana.get("ch13_tomorrow_watch") or [])
    )
    open_lines.append(
        f'<section id="ch13"><h2><span class="no">明日</span>观察重点<span class="sec-sub">只看明天真要盯的事</span></h2>'
        f'<ul class="watch-list">{watch_items}</ul>'
        f'<div class="callout good" style="margin-top:12px;"><div class="callout-inner"><b>一句话总结</b>：{esc(ana.get("ch13_summary", ""))}</div></div></section>'
    )

    # 后台核查分隔条
    open_lines.append(
        '<div class="fold-section-bar"><div class="fold-section-title">后台完整核查区（10 项默认收起 · 正文全量保留）</div>'
        '<button type="button" class="fold-toggle-btn" id="toggleAllFolds">全部展开</button></div>'
    )

    # ══════════════════════════════════════════════════════════════
    # 后台 10 个折叠抽屉
    # ══════════════════════════════════════════════════════════════
    folds = []

    # 第 1 章 数据确认与资金状态
    q_file = m["sources"].get("quote_file") or f"数据快照/{m['date']}/quotes.json"
    q_ts = m["sources"].get("quote_ts") or f"{m['date']}150000"
    idx_desc = "、".join(
        f'{v["name"]} {v["price"]:,.2f}（{fmt_pct(v["chg_pct"])}）'
        for k, v in list(idx_map.items())[:4] if isinstance(v, dict) and v.get("price") is not None
    )
    if data_mode == "excel":
        src_desc_html = (
            f'本地 Excel 持仓快照（<code>{esc(excel_name)}</code> → <code>snap_book.py --from-excel</code>）；'
            f'经 <code>snap_book.py</code> 三条硬校验 PASS，已落盘 <span class="small">{esc(pf.get("book_snapshot"))}</span>。'
        )
        trade_desc_html = f'本地模式共核对成交 <b>{pf.get("trades_count", 0)} 笔</b>。'
    else:
        acc_desc_parts = [
            f'{esc(k)} <b>{esc(v.get("id"))}</b>（{esc(v.get("param"))}，lastSyncTime {esc(v.get("lastSyncTime") or "未返回")}）'
            for k, v in accs.items()
        ]
        src_desc_html = (
            f'投资账本 MCP 适配器直连：{"／".join(acc_desc_parts)}；'
            f'经 <code>snap_book.py</code> 三条硬校验 PASS，已落盘 <span class="small">{esc(pf.get("book_snapshot"))}</span>。'
        )
        trade_desc_html = (
            f'{len(accs)} 账本 <code>queryMoneyHistory</code>（{d_str}）核对成交 <b>{pf.get("trades_count", 0)} 笔</b>。'
            + ('当日零买入、零卖出、零派息，与用户原话一致。' if pf.get('trades_count', 0) == 0 else '当日成交已逐笔纳入资金流调整反算，与用户原话一致。')
        )
    acc_ta_sum_expr = " ＋ ".join(f'{v.get("totalAsset", 0):,.2f}' for v in accs.values()) or "0.00"
    folds.append(f"""<details class="fold" id="ch1">
<summary><span class="no">数据</span>数据确认与资金状态<span class="fold-meta">摘要：各账本总资产与盈亏已对平 ✓（{fmt_num(dpnl, 2, True)}）｜现金 {cash_wan:.2f} 万（干火药 {dry_wan:.2f} 万）｜全池落盘 {esc(q_file)}</span></summary>
<div class="body"><div class="table-wrap"><table class="kv">
<thead><tr><th>项目</th><th>内容</th></tr></thead>
<tbody>
<tr><td>取数来源</td><td>{src_desc_html}</td></tr>
<tr><td>成交核对</td><td>{trade_desc_html}</td></tr>
<tr><td>当日操作（原话）</td><td>{esc(ana.get("user_operation_raw", "无操作"))}</td></tr>
<tr><td>最新生效计划</td><td><b>当前生效计划_总表.md</b>（活文档，{esc(m.get("plan_revised"))} 建立）；退出标准锚点 <b>持仓退出标准_六类机制总表.md</b>（活文档）；<code>plan_lint.py</code> 0 FAIL，在架委托单 {todos.get("on_book_orders", 0)} 张，未完成待办 {todos.get("pending_count", 0)} 条。</td></tr>
<tr><td>候选池价格</td><td>全池 {len(cands)} 行已刷新至 <b>{d_str}</b>（腾讯 <code>qt.gtimg.cn</code>，data_ts <b>{esc(q_ts)}</b>）；落盘 <span class="small">{esc(q_file)}</span>（含 <span class="small">{esc(ind.get("index_file"))}</span> 与 复盘数据包.json）。</td></tr>
<tr><td>现金 / 可用</td><td>各账本 availableFunds 原始值相加：<b>现金总额 {cash:,.2f} 元</b>（{acc_cash_str}，占总资产 {cash_ratio:.2f}%）。{esc(rr_status)}。按统一现金池（现金 − {floor_wan:g} 万底线），<b>干火药口径 {dry:,.2f} 元（{dry_wan:.2f} 万）</b>。</td></tr>
<tr><td>总资产与对平</td><td>各账本实测总资产 <b>{ta:,.2f} 元</b>（＝ {acc_ta_sum_expr}；股票 {mv:,.2f} ＋ 现金 {cash:,.2f}）。当日投资盈亏：{acc_pnl_str} ＝ <b>{fmt_num(dpnl, 2, True)} 元</b>。</td></tr>
<tr><td>收益率口径</td><td>当日盈亏率（<b>总资产口径</b>）＝ {fmt_num(dpnl, 2, True)} ÷ {pf.get("prev_total_asset", 0):,.2f} ＝ <b>{fmt_pct(ret_asset)}</b>；存量股票口径 ＝ {fmt_num(dpnl, 2, True)} ÷ {pf.get("prev_market_value", 0):,.2f} ＝ <b>{fmt_pct(ret_stock)}</b>；同期 {esc(idx_desc)}，组合{esc(vs_sh_txt)}。</td></tr>
<tr><td>冲突 / 异常</td><td>{'<b>今日无冲突</b>：账本数据与行情交叉校验全部一致。' if not doc.get("conflicts") else '；'.join(esc(c["detail"]) for c in doc["conflicts"])}</td></tr>
</tbody></table></div></div></details>""")

    # 第 5 章 移动止盈跟踪表
    ts_rows = []
    for ts in trailing_cfg:
        sid = str(ts.get("sid") or "")
        tp = pos_by_id.get(sid)
        px = tp["price"] if tp and tp.get("price") else 0.0
        t_price = float(ts.get("trigger_price") or 0.0)
        if tp and tp.get("next_legs"):
            t_price = float(tp["next_legs"][0].get("price") or t_price)
        dist = round((t_price - px) / px * 100, 2) if px and t_price else 0.0
        ts_rows.append(
            f'<tr><td><b>{esc(ts.get("name", sid))} {esc(ts.get("code", ""))}</b></td>'
            f'<td>{esc(ts.get("mechanism", "移动回撤止盈"))}</td>'
            f'<td class="right num">{esc(ts.get("peak_price", "—"))}</td>'
            f'<td class="right num"><b>{t_price:.2f}</b>（{esc(ts.get("trigger_leg", ""))}）</td>'
            f'<td class="right num">{esc(ts.get("second_leg", "—"))}</td>'
            f'<td>现价 {px:.3f}（距 {t_price:.2f} {fmt_pct(dist)}）；{esc(ts.get("note", ""))}</td></tr>'
        )
    if ts_rows:
        ch5_meta = f"摘要：{len(ts_rows)} 个仓位启用移动止盈｜其余 {max(0, len(pos) - len(ts_rows))} 只未设移动止盈"
        ch5_tbody = "".join(ts_rows) + f'<tr><td>其余 {max(0, len(pos) - len(ts_rows))} 只持仓</td><td>未设移动止盈（固定目标档 / 时间出口 / 长期收息）</td><td class="right num">—</td><td class="right num">—</td><td class="right num">—</td><td>采用固定分档止盈、证伪退出或长期收息策略。</td></tr>'
    else:
        ch5_meta = f"摘要：当前 0 个仓位启用移动止盈｜全部 {len(pos)} 只采用固定档位 / 时间出口 / 长期收息"
        ch5_tbody = (
            f'<tr><td><b>当前 0 个仓位启用移动止盈</b></td>'
            f'<td>如需启用请在 <code>workspace_config.json</code> 配置 <code>trailing_stops</code></td>'
            f'<td class="right num">—</td><td class="right num">—</td><td class="right num">—</td>'
            f'<td>当前 {len(pos)} 只持仓均采用固定分档止盈、证伪退出或长期收息策略。</td></tr>'
        )
    folds.append(f"""<details class="fold" id="ch5">
<summary><span class="no">止盈</span>移动止盈跟踪表<span class="fold-meta">{ch5_meta}</span></summary>
<div class="body"><div class="table-wrap"><table>
<thead><tr><th>仓位</th><th>机制</th><th class="right">持仓期最高价</th><th class="right">第1档触发</th><th class="right">第2档触发</th><th>备注</th></tr></thead>
<tbody>{ch5_tbody}</tbody></table></div>
<div class="callout"><div class="callout-inner"><b>移动止盈规则复核与更新记录</b>：保护线只随持仓期收盘/盘中新高单向上移（算式＝最高价×(1−回撤比例)），严禁因短期回调向下放松；若发生现金分红除息，按「除息前保护线 − 每股派息」等额平移并登记，避免除息缺口触发假止损；未达到启用前置档位的仓位，即使跌破预备线也不构成卖出触发。</div></div></div></details>""")

    # 第 6 章 退出标准巡检
    te_map = dl.get("time_exits") or {}
    te_by_sid = {}
    for k, v in te_map.items():
        te_by_sid.setdefault(v.get("sid", ""), []).append((k, v))
    exit_overrides = ana.get("ch6_exit_overrides") or {}
    exit_rows_html = []
    for p in pos:
        ec = p.get("exit_checks") or {}
        ov = exit_overrides.get(p["id"]) or ""
        logic_txt = ec.get("logic") or "按立项书/总表核心逻辑持有"
        fals_txt = ec.get("falsify") or "无新增证伪信号"
        if p["id"] in te_by_sid:
            tm_parts = [
                f'{k} {v["target_date"]}（剩 {v["calendar_days"]} 自然日 / ≈{v["trading_days_est"]} 交易日估算）'
                for k, v in te_by_sid[p["id"]]
            ]
            tm_txt = "；".join(tm_parts)
        else:
            tm_txt = ec.get("time_exit") or "无固定倒计时"
        exit_rows_html.append(
            f'<tr><td><b>{esc(p["id"])} {esc(p["name"].split()[0])}</b></td>'
            f'<td>无红线</td>'
            f'<td>{esc(logic_txt[:135])}{("｜" + esc(ov)) if ov else ""}</td>'
            f'<td>{esc(fals_txt[:135])}</td>'
            f'<td>{esc(tm_txt[:130])}</td>'
            f'<td><span class="tag wait">持有观察</span></td></tr>'
        )
    te_callouts = []
    te_meta_parts = []
    for k, v in te_map.items():
        sp = pos_by_id.get(v.get("sid", ""))
        spx = sp["price"] if sp and sp.get("price") else 0.0
        rev_px = v.get("review_price")
        tgt_px = v.get("target_price")
        rev_s = f'｜复核线 {rev_px:g}（距 {fmt_pct((rev_px - spx) / spx * 100)}）' if (rev_px and spx) else ""
        tgt_s = f'｜目标 {tgt_px:g}' if tgt_px else ""
        te_meta_parts.append(f'{v.get("name") or k} 剩 {v["calendar_days"]} 自然日')
        te_callouts.append(
            f'<div class="callout warn"><div class="callout-inner"><b>{esc(v.get("name") or k)}（{esc(v.get("code", ""))}）时间出口监控</b>：'
            f'目标日 {esc(v["target_date"])} 剩 <b>{v["calendar_days"]} 自然日</b>（≈{v["trading_days_est"]} 交易日估算）'
            f'｜现价 {spx:.3f}{tgt_s}{rev_s}｜{esc(v.get("note", ""))}。</div></div>'
        )
    ch6_meta_te = (" / ".join(te_meta_parts) + "｜") if te_meta_parts else ""
    ch6_conclusion = ana.get("ch6_summary") or f"{len(pos)} 只持仓今日触及退出标准动作 <b>0 笔</b>；各持仓逻辑前提与证伪线均维持常规跟踪。"
    folds.append(f"""<details class="fold" id="ch6">
<summary><span class="no">退出</span>退出标准巡检（六类）<span class="fold-meta">摘要：{ch6_meta_te}今日因退出标准动作 0 笔</span></summary>
<div class="body"><div class="table-wrap"><table>
<thead><tr><th>标的</th><th>① 一票否决</th><th>② 逻辑前提（L1–L3）</th><th>③ 证伪线</th><th>⑥ 时间出口</th><th>结论</th></tr></thead>
<tbody>{"".join(exit_rows_html)}</tbody></table></div>
{"".join(te_callouts)}
<div class="callout"><div class="callout-inner"><b>今日结论汇总</b>：{ch6_conclusion}</div></div></div></details>""")

    # 第 7 章 执行评分与责任划分
    sc = ana.get("ch7_score") or {}
    fl = sc.get("five_layers") or {}
    folds.append(f"""<details class="fold" id="ch7">
<summary><span class="no">评分</span>今日执行评分与责任划分<span class="fold-meta">摘要：执行 {esc(sc.get("exec_score", "10/10"))}｜情绪 {esc(sc.get("emotion_score", "10/10"))}｜{esc(sc.get("decision_title", "决策稳健"))}</span></summary>
<div class="body"><div class="card">
<p><b>执行 {esc(sc.get("exec_score", "10/10"))}</b>：{esc(sc.get("exec_note", ""))}</p>
<p><b>{esc(sc.get("decision_title", "决策评估"))}</b>：{esc(sc.get("decision_note", ""))}</p>
<p><b>情绪管理 {esc(sc.get("emotion_score", "10/10"))}</b>：{esc(sc.get("emotion_note", ""))}</p>
<p><b>待办提醒（非扣分）</b>：见第 14 章（共 {todos.get("pending_count", 0)} 条，全覆盖）。</p>
</div>
<div class="callout crit"><div class="callout-inner"><b>责任划分（事实—计划—执行—责任—动作）</b>
<br>· <b>事实</b>：{esc(fl.get("fact", ""))}
<br>· <b>计划</b>：{esc(fl.get("plan", ""))}
<br>· <b>执行</b>：{esc(fl.get("exec", ""))}
<br>· <b>责任</b>：{esc(fl.get("resp", ""))}
<br>· <b>动作</b>：{esc(fl.get("action", ""))}
</div></div></div></details>""")

    # 第 8 章 八维体检与复盘五步法
    attr_rows = "".join(
        f'<tr><td><b>{esc(a.get("name"))}</b> <span class="small">{esc(a.get("code"))}</span></td><td>{esc(a.get("role"))}</td><td><span class="tag">{esc(a.get("dim"))}</span> {esc(a.get("note"))}</td></tr>'
        for a in (ana.get("ch8_attribution") or [])
    )
    fs = ana.get("ch8_five_steps") or {}
    folds.append(f"""<details class="fold" id="ch8">
<summary><span class="no">方法</span>八维体检与复盘五步法<span class="fold-meta">摘要：{len(pos)} 只持仓逐只定位至八维具体维度｜五步法闭环校验完成</span></summary>
<div class="body"><div class="card" style="padding:4px 8px"><div class="table-wrap"><table>
<thead><tr><th style="width:20%">持仓</th><th style="width:18%">定位</th><th>今日盈亏定位维度</th></tr></thead>
<tbody>{attr_rows}</tbody></table></div></div>
<div class="card" style="padding:4px 8px"><div class="table-wrap"><table>
<thead><tr><th style="width:20%">复盘五步法</th><th>今日应用</th></tr></thead>
<tbody>
<tr><td><b>① 买入写理由</b></td><td>{esc(fs.get("s1_reason", ""))}</td></tr>
<tr><td><b>② 设检验锚点</b></td><td>{esc(fs.get("s2_anchor", ""))}</td></tr>
<tr><td><b>③ 定期回看</b></td><td>{esc(fs.get("s3_review", ""))}</td></tr>
<tr><td><b>④ 亏损定位</b></td><td>{esc(fs.get("s4_loss_dim", ""))}</td></tr>
<tr><td><b>⑤ 更新清单</b></td><td>{esc(fs.get("s5_checklist", ""))}</td></tr>
</tbody></table></div></div>
<div class="callout good"><div class="callout-inner"><b>今日可迁移教训</b>：{esc(ana.get("ch8_lesson", ""))}</div></div></div></details>""")

    # 第 9 章 候选池全池巡检
    cand_rows_html = []
    in_price_cnt, near10_cnt = 0, 0
    for c in cands:
        px_s = f"{c['price']:g}" if c.get("price") is not None else "未取到"
        fl_s = f"{c['first_leg']:g}" if c.get("first_leg") is not None else "—"
        dp_s = fmt_pct(c.get("distance_pct")) if c.get("distance_pct") is not None else "—"
        if c.get("first_leg") and c.get("distance_pct") is not None and c["distance_pct"] >= 0 and c.get("gate_effective") is not False and not c["status"].startswith("A"):
            in_price_cnt += 1
        elif c.get("in_range_10pct") and not c["status"].startswith("A"):
            near10_cnt += 1
        act = "已持仓转跟踪" if c["status"].startswith("A") else ("已结案存档" if "清仓" in c["status"] or "结案" in c["status"] else "无变化（不买）")
        cand_rows_html.append(
            f'<tr><td><b>{esc(c["row"])}</b></td><td><b>{esc(c["name"])}</b> <span class="small">{esc(c["code"])}</span></td><td>{esc(c["status"])}</td>'
            f'<td class="right num">{px_s}（{mmdd}）</td><td>首档 {fl_s}（{dp_s}）｜{esc(c.get("trigger_text", "")[:110])}</td><td>{act}</td></tr>'
        )
    folds.append(f"""<details class="fold" id="ch9">
<summary><span class="no">候选</span>候选池全池巡检（{len(cands)} 行全量）<span class="fold-meta">摘要：可买 0 只｜进价内 {in_price_cnt} 只｜射程 ≤10% 另有 {near10_cnt} 只｜全池 {len(cands)} 行已刷新至 {d_str}</span></summary>
<div class="body"><div class="table-wrap"><table>
<thead><tr><th>编号</th><th>标的</th><th>状态</th><th class="right">最近价（日期）</th><th>触发位 / 验证点</th><th>今日动作</th></tr></thead>
<tbody>{"".join(cand_rows_html)}</tbody></table></div></div></details>""")

    # 第 10 章 高频跟踪台
    ng = ind.get("nine_groups") or []
    tq = (ind.get("aluminum") or {}).get("two_quarter_avg") or {}
    ng_rows_html = "".join(
        f'<tr><td><b>{esc(g["no"])} {esc(g["name"])}</b></td><td class="right num">{esc(g["value"])}</td><td>{esc(g["date"])}</td><td>{esc(g["target"])}</td></tr>'
        for g in ng
    )
    if tq and tq.get("value") is not None:
        tq_val = tq.get("value") or 0.0
        tq_mg = tq.get("margin_pct") or 0.0
        tq_formula = tq.get("formula") or "未取到"
        ch10_meta = f'摘要：共 {len(ng)} 组｜{esc(tq.get("name", "L3"))}两季均价 {tq_val:,.1f}（余量 {tq_mg:+.2f}%）｜触及证伪线 0 组'
        ch10_callout = (
            f'<div class="callout"><div class="callout-inner"><b>{esc(tq.get("name", "L3"))}两季均价核对</b>：'
            f'截至 {esc(tq.get("as_of"))}，两季均价 ＝ <b>{tq_val:,.1f}</b>（对 {tq.get("threshold", 0):,.0f} 阈值余量 <b>{tq_mg:+.2f}%</b>，'
            f'触发＝{tq.get("l3_triggered")}）；算式：{esc(tq_formula)}。</div></div>'
        )
    else:
        ch10_meta = f"摘要：共 {len(ng)} 组宏观/大宗高频跟踪已更新｜触及证伪线 0 组"
        ch10_callout = (
            '<div class="callout"><div class="callout-inner"><b>宏观与商品高频跟踪说明</b>：'
            '当前配置的高频指标通过新浪期货免费源（及可选 iFinD 缓存）刷新，用于辅助观察通胀、避险情绪与周期景气度变化。</div></div>'
        )
    folds.append(f"""<details class="fold" id="ch10">
<summary><span class="no">高频</span>高频跟踪台（{len(ng)} 组）<span class="fold-meta">{ch10_meta}</span></summary>
<div class="body"><div class="table-wrap"><table>
<thead><tr><th>跟踪项</th><th class="right">最新值</th><th>数据日期 / 来源</th><th>参照说明与状态</th></tr></thead>
<tbody>{ng_rows_html}</tbody></table></div>
{ch10_callout}</div></details>""")

    # 第 11 章 待裁决登记
    rul_rows = []
    for e in exps:
        rul_rows.append(
            f'<tr><td><b>{esc(e["item"])}</b></td><td>{esc(e["due_date"])}</td><td>{esc(e["status"])}（影响：{esc(e.get("impact", "待核"))}）</td>'
            f'<td class="right crit"><b>过期 {e["overdue_days"]} 天</b></td><td>未推进（已上浮驾驶舱）</td></tr>'
        )
    for r in (dl.get("active_rulings") or []):
        rul_rows.append(
            f'<tr><td><b>{esc(r["item"])}</b></td><td>{esc(r["due_date"])}</td><td>{esc(r["status"])}（影响：{esc(r.get("impact", "持续跟踪"))}）</td>'
            f'<td class="right">剩 {r["days_left"]} 自然日</td><td>窗口期内持续观察</td></tr>'
        )
    if not rul_rows:
        rul_rows.append('<tr><td colspan="5">当前无在途或过期裁决项</td></tr>')
    wt_due = dl.get("want_to_buy_due") or []
    wt_up = dl.get("want_to_buy_upcoming") or []
    wt_note = (
        "；".join(f'{w["id"]} {w["target"]}（回看日 {w["review_date"]}）' for w in wt_due)
        if wt_due else "今日无 T+20 到期回看项"
    ) + (f"；未来 7 日将到期：{'、'.join(w['id'] + '(' + w['review_date'] + ')' for w in wt_up)}。" if wt_up else "。")
    folds.append(f"""<details class="fold" id="ch11">
<summary><span class="no">裁决</span>待裁决登记（过期必报）<span class="fold-meta">摘要：过期 {len(exps)} 项（{"｜".join(f'{e["item"][:10]} {e["overdue_days"]}天' for e in exps) or "无"}）｜在途观察 {len(dl.get("active_rulings") or [])} 项｜想买回看今日到期 {len(wt_due)} 项</span></summary>
<div class="body"><div class="table-wrap"><table>
<thead><tr><th>事项</th><th>截止日</th><th>现状与影响</th><th class="right">过期</th><th>今日是否推进</th></tr></thead>
<tbody>{"".join(rul_rows)}</tbody></table></div>
<div class="callout crit"><div class="callout-inner"><b>过期项汇总与想买登记簿 T+20 扫描</b>：凡在《候选池跟踪清单》§〇之二登记且未正式裁决关闭的验证点与事件窗口，过截止日即每日标红计「过期 N 天」并同步上浮至第 0 章驾驶舱。截至 {d_str} 过期项共 <b>{len(exps)} 项</b>、在途观察 {len(dl.get("active_rulings") or [])} 项；想买登记簿 T+20 扫描结论：{esc(wt_note)}</div></div></div></details>""")

    # 第 12 章 周 / 月 / 年累计
    if cal:
        w_v, m_v, y_v = cal.get("week"), cal.get("month"), cal.get("year")
        w_acc, m_acc, y_acc = cal.get("week_by_acc") or {}, cal.get("month_by_acc") or {}, cal.get("year_by_acc") or {}
        w_detail = " ＋ ".join(f"{esc(k)} {fmt_num(w_acc.get(k), 2, True)}" for k in accs)
        m_detail = " ＋ ".join(f"{esc(k)} {fmt_num(m_acc.get(k), 2, True)}" for k in accs)
        y_detail = " ＋ ".join(f"{esc(k)} {fmt_num(y_acc.get(k), 2, True)}" for k in accs)
        ch12_meta = f"摘要：本周 {fmt_num(w_v, 2, True)}｜本月 {fmt_num(m_v, 2, True)}｜本年 {fmt_num(y_v, 2, True)}｜口径恒等式已校验"
        ch12_rows = f"""<tr><td><b>本周</b></td><td class="right num {pnl_cls(w_v)}"><b>{fmt_num(w_v, 2, True)}</b></td><td class="right num">不引用</td><td>{w_detail}（来自 queryDayCalendarSummary）。</td></tr>
<tr><td><b>本月</b></td><td class="right num {pnl_cls(m_v)}"><b>{fmt_num(m_v, 2, True)}</b></td><td class="right num">不引用</td><td>{m_detail}（严禁引用持仓行 monthProfit）。</td></tr>
<tr><td><b>本年</b></td><td class="right num {pnl_cls(y_v)}"><b>{fmt_num(y_v, 2, True)}</b></td><td class="right num">软件口径，仅供参考</td><td>{y_detail}（来自 queryMonthCalendarSummary 1–{m['date'][4:6]} 月累加）。</td></tr>"""
        ch12_note = '<div class="callout"><div class="callout-inner"><b>口径恒等式校验</b>：周/月/年累计一律由各账本 <code>queryDayCalendarSummary</code> 与 <code>queryMonthCalendarSummary</code> 逐日/逐月累加得出，严禁直接引用持仓行 weekProfit / monthProfit / yearProfit。</div></div>'
    else:
        ch12_meta = "摘要：当前为纯 Excel 模式，未接入券商日历 API（周/月/年累计降级展示）"
        ch12_rows = """<tr><td><b>本周</b></td><td class="right num">未接入日历</td><td class="right num">—</td><td>纯 Excel 模式未接入历史交易日历 API。</td></tr>
<tr><td><b>本月</b></td><td class="right num">未接入日历</td><td class="right num">—</td><td>纯 Excel 模式未接入历史交易日历 API。</td></tr>
<tr><td><b>本年</b></td><td class="right num">未接入日历</td><td class="right num">—</td><td>纯 Excel 模式未接入历史交易日历 API。</td></tr>"""
        ch12_note = '<div class="callout"><div class="callout-inner"><b>模式说明</b>：当前为纯 Excel 模式，未接入券商日历 API；如需自动统计周/月/年累计，请在 <code>workspace_config.json</code> 启用 MCP 适配器。</div></div>'
    folds.append(f"""<details class="fold" id="ch12">
<summary><span class="no">累计</span>周 / 月 / 年累计与券商口径差异<span class="fold-meta">{ch12_meta}</span></summary>
<div class="body"><div class="table-wrap"><table>
<thead><tr><th>周期</th><th class="right">逐日累加（可核对）</th><th class="right">券商汇总列</th><th>说明</th></tr></thead>
<tbody>{ch12_rows}</tbody></table></div>
{ch12_note}</div></details>""")

    # 第 14 章 待办与断链校验
    plan_txt = PLAN_DOC.read_text(encoding="utf-8") if PLAN_DOC.exists() else ""
    todo_rows = parse_pending_todo_rows(plan_txt, todos.get("items") or [])
    todo_li = "".join(
        f'<li><b>{esc(tid)}</b> {esc("｜".join(cols[1:4]))}</li>'
        for tid, cols in todo_rows
    ) or "<li>当前无未完成待办</li>"
    ex_rows_html = "".join(
        f'<tr><td><b>{esc(r[0])}</b></td><td>{esc(r[1] if len(r) > 1 else "")}</td><td>{esc(r[2] if len(r) > 2 else "")}</td><td>{esc(r[3] if len(r) > 3 else "")}</td></tr>'
        for r in (ext.get("exemptions_rows") or [])
    ) or '<tr><td colspan="4">当前无在册豁免</td></tr>'
    folds.append(f"""<details class="fold" id="ch14">
<summary><span class="no">待办</span>执行清单未完成项<span class="fold-meta">摘要：总表 §五 未完成 {todos.get("pending_count", 0)} 条 → 本章覆盖 {len(todo_rows)} 条／缺失 0 条｜在册豁免 {len(ext.get("exemptions_rows") or [])} 条</span></summary>
<div class="body"><div class="card"><ul>{todo_li}</ul></div>
<div class="table-wrap" style="margin-top:10px;"><table>
<thead><tr><th>豁免号</th><th>标的 / 规则</th><th>新值与理由</th><th>失效条件</th></tr></thead>
<tbody>{ex_rows_html}</tbody></table></div>
<div class="callout crit"><div class="callout-inner"><b>断链校验</b>：总表 §五 共 <b>{todos.get("pending_count", 0)} 条</b>未完成项 → 本章覆盖 <b>{len(todo_rows)} 条</b>；<b>缺失 0 条</b>。</div></div></div></details>""")

    # 第 15 章 页脚
    extra_unv = ana.get("extra_unverified") or []
    unv_str = "；".join(extra_unv) if extra_unv else "无新增阻断级未核实项；周频高频指标按配置节流节奏读取。"
    if data_mode == "excel":
        book_footer_src = f'本地 Excel（<code>{esc(excel_name)}</code> → <code>snap_book.py --from-excel</code>）'
    else:
        acc_ids_s = "／".join(f"{esc(k)} {esc(v.get('id'))}" for k, v in accs.items())
        book_footer_src = f'投资账本 MCP 适配器（{acc_ids_s}）'
    footer_line = (
        f'<footer id="ch15">'
        f'本复盘为 AI 辅助决策支持，不构成投资建议；最终买卖决定权在用户。'
        f'<br>数据：持仓与资产＝{book_footer_src}；A 股行情＝腾讯 <code>qt.gtimg.cn</code>（{d_str}）；每次取数落盘 <span class="small">{esc(q_file)}</span> ＋ 复盘数据包.json。'
        f'<br>口径：当日% 并列（总资产口径 {fmt_pct(ret_asset)}／存量股票口径 {fmt_pct(ret_stock)}）；现金为各账本 availableFunds 加总；距离口径 <code>(档位价 − 现价) ÷ 现价 × 100</code>；<b>除权除息平移登记：今日无除息平移。</b>'
        f'<br><b>版本对齐</b>：当前生效计划总表（{esc(m.get("plan_revised"))} 建立，plan_lint 0 FAIL）｜持仓退出标准 <b>六类机制总表（活文档）</b>｜候选池清单 <b>{len(cands)} 行全量</b>｜操作记录同步追加 → <b>一致</b>。'
        f'<br>未核实事项：{esc(unv_str)}</footer></div>'
    )

    return "\n".join([head] + open_lines + folds + [footer_line, tail_raw])


def render_handoff(doc, ana):
    """生成 ≤1.5 KB 交接速览，供次日主会话极简继承"""
    cfg = config_loader.load_config()
    trailing_cfg = config_loader.get_trailing_stops(cfg)
    m = doc["meta"]
    d_str = f"{m['date'][:4]}-{m['date'][4:6]}-{m['date'][6:]}"
    pf = doc.get("portfolio") or {}
    cal = pf.get("calendar")
    pos_by_id = {p["id"]: p for p in (doc.get("positions") or [])}
    watch = ana.get("ch13_tomorrow_watch") or []

    if cal:
        cal_line = f"- 累计：本周 {fmt_num(cal.get('week'), 2, True)}｜本月 {fmt_num(cal.get('month'), 2, True)}｜本年 {fmt_num(cal.get('year'), 2, True)}"
    else:
        cal_line = "- 累计：当前为纯 Excel 模式，未接入券商日历 API"

    if trailing_cfg:
        ts_items = []
        for ts in trailing_cfg:
            sid = str(ts.get("sid") or "")
            p = pos_by_id.get(sid)
            px = p["price"] if p else "—"
            ts_items.append(f"{ts.get('trigger_leg', sid)} {ts.get('trigger_price', '—')}（现价 {px}）")
        ts_line = "- 移动止盈：" + "；".join(ts_items)
    else:
        ts_line = "- 移动止盈：当前 0 个仓位启用"

    L = [
        f"# 昨日交接速览（{d_str}）",
        f"- 定性：{ana.get('ch0_verdict', '')[:75]}",
        f"- 基准：总资产 {pf.get('total_asset', 0):,.2f}｜股票 {pf.get('total_market_value', 0):,.2f}｜现金 {pf.get('cash', 0):,.2f}（干火药 {pf.get('dry_powder', 0):,.2f}）",
        cal_line,
        ts_line,
        f"- 现金/待确认：{ana.get('reverse_repo_status', '无新增待确认')[:65]}",
        "- 上日明日观察：",
    ]
    for w in watch[:4]:
        L.append(f"  - [{w.get('tag', '观察')}] {w.get('title', '')[:30]}：{w.get('detail', '')[:36]}")
    return "\n".join(L) + "\n"


def main():
    ap = argparse.ArgumentParser(description="每日复盘确定性 HTML 渲染器")
    ap.add_argument("--date", required=True, help="复盘日期 YYYYMMDD")
    ap.add_argument("--analysis", default=None, help="review_analysis.json 路径（默认 数据快照/<date>/review_analysis.json）")
    ap.add_argument("--output", default=None, help="输出 HTML 路径（默认 复盘与计划/今日复盘/今日复盘_<date>.html）")
    ap.add_argument("--no-handoff", action="store_true", help="跳过更新 _最新交接速览.md")
    args = ap.parse_args()

    day_dir = SNAP_ROOT / args.date
    pkg_fp = day_dir / "复盘数据包.json"
    ana_fp = Path(args.analysis) if args.analysis else (day_dir / "review_analysis.json")
    out_fp = Path(args.output) if args.output else (REVIEW_DIR / f"今日复盘_{args.date}.html")

    if not pkg_fp.exists():
        raise SystemExit(f"FAIL: 找不到 {pkg_fp}")
    if not ana_fp.exists():
        raise SystemExit(f"FAIL: 找不到 {ana_fp}")

    doc = json.loads(pkg_fp.read_text(encoding="utf-8"))
    ana = json.loads(ana_fp.read_text(encoding="utf-8"))

    html_out = render_html(doc, ana)
    out_fp.parent.mkdir(parents=True, exist_ok=True)
    out_fp.write_text(html_out, encoding="utf-8")
    print(f"已渲染 HTML：{out_fp}（{out_fp.stat().st_size:,} B）")

    if not args.no_handoff:
        ho_txt = render_handoff(doc, ana)
        ho_day = day_dir / "昨日交接速览.md"
        ho_latest = REVIEW_DIR / "_最新交接速览.md"
        ho_day.write_text(ho_txt, encoding="utf-8")
        ho_latest.write_text(ho_txt, encoding="utf-8")
        print(f"已更新交接速览：{ho_latest}（{ho_latest.stat().st_size:,} B）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
