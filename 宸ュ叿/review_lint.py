#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""复盘 HTML 自检器（配置驱动 · 17 项结构/数据/溯源门禁）

用途：每次生成 `复盘与计划/今日复盘/今日复盘_YYYYMMDD.html` 后运行，
      自动检查「结构合法性」「折叠完整性」「数字一致性」「快照溯源」。

用法：
    python 工具/review_lint.py 复盘与计划/今日复盘/今日复盘_20261214.html
    python 工具/review_lint.py <文件> --quiet       只输出 FAIL 行
    python 工具/review_lint.py <文件> --lenient     扩展检查只报 WARN、不拦退出码
    python 工具/review_lint.py <文件> --json        机器可读输出
    python 工具/review_lint.py <文件> --verbose     打印每一项比对的细节与跳过原因

退出码：0 = 全通过（允许 WARN）；1 = 有 FAIL（交付前必须清零）。
"""
import json
import re
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = ROOT / "工具"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import config_loader  # noqa: E402

CAND_POOL = ROOT / "复盘与计划" / "候选池跟踪清单.md"
SNAP_DIR = ROOT / "复盘与计划" / "账本快照"
PLAN_LINT = ROOT / "工具" / "plan_lint.py"
SNAPSHOT_SINCE = "20261113"
TWO_LAYER_SINCE = "20261121"
DASHBOARD_SINCE = "20261125"

sys.path.insert(0, str(ROOT / "工具" / "取数"))
try:
    import trading_calendar as tcal
except Exception:
    tcal = None

CHAPTER_KEYS = [
    ("第 0 章 结论驾驶舱", "今日 30 秒"),
    ("第 1 章 数据确认", "数据确认与资金状态"),
    ("第 2 章 今日操作", "今日操作"),
    ("第 3+4 章 持仓与触发主表", "持仓与触发主表"),
    ("第 5 章 移动止盈", "移动止盈"),
    ("第 6 章 退出标准巡检", "退出标准巡检"),
    ("第 7 章 执行评分", "执行评分"),
    ("第 8 章 八维／五步法", "八维"),
    ("第 9 章 候选池全池巡检", "候选池全池巡检"),
    ("第 10 章 高频跟踪台", "高频跟踪台"),
    ("第 11 章 待裁决登记", "待裁决登记"),
    ("第 12 章 周/月/年累计", "累计"),
    ("第 13 章 明日观察", "观察重点"),
    ("第 14 章 待办与断链", "执行清单未完成项"),
    ("第 15 章 页脚版本对齐", "版本对齐"),
    ("第 15 章 未核实事项", "未核实事项"),
]
FOLD_BLACK = ("详见", "见正文", "见下文", "见下", "后文", "同上")

DEFAULT_DENSITY = {
    "数据确认": 200,
    "移动止盈": 100,
    "退出标准": 250,
    "执行评分": 200,
    "八维": 350,
    "候选池": 250,
    "高频": 150,
    "待裁决": 150,
    "累计": 120,
    "待办": 120,
}


def rows_of(src):
    return re.findall(r"<tr[^>]*>(.*?)</tr>", src, re.S)


def cells_of(row):
    return [
        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", c)).strip()
        for c in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, re.S)
    ]


def plain(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def num(s):
    try:
        return float(str(s).replace(",", "").replace("−", "-").strip())
    except Exception:
        return None


def region(src, start_kw, end_kws):
    i = src.find(start_kw)
    if i < 0:
        return ""
    j = len(src)
    for kw in end_kws:
        k = src.find(kw, i + len(start_kw))
        if 0 < k < j:
            j = k
    return src[i:j]


def lint(path: Path, lenient=False, verbose=False):
    cfg = config_loader.load_config()
    th = config_loader.get_lint_thresholds(cfg)
    data_mode = config_loader.get_data_mode(cfg)
    accounts_cfg = config_loader.get_accounts(cfg)

    density_map = th.get("chapter_density") or DEFAULT_DENSITY
    DENSITY = list(density_map.items())
    FINAL_FLOOR = int(th.get("final_char_floor", 3500))
    MIN_CAND_ROWS = int(th.get("min_candidate_rows", 4))
    EXPECTED_HF_GROUPS = int(th.get("expected_hf_groups", 4))
    MIN_POOL_QUOTE_CNT = int(th.get("min_pool_quote_count", 3))
    MAX_OPEN_LINES = int(th.get("max_open_lines", 60))

    src = path.read_text(encoding="utf-8")
    fail, warn, soft = [], [], []
    notice = []
    stats = {}

    m_date0 = re.search(r"(20\d{6})", path.stem)
    file_date = m_date0.group(1) if m_date0 else None
    is_template = "样张" in path.stem
    is_hist = bool(file_date and file_date < TWO_LAYER_SINCE)
    is_delivery = not (is_template or is_hist)

    def route(msg):
        (soft if is_delivery else notice).append(msg)

    if file_date and file_date < TWO_LAYER_SINCE and "<details" not in src:
        return {
            "file": path.name,
            "lenient": lenient,
            "fail": [],
            "warn": [],
            "skipped": True,
            "skip_reason": f"{file_date} 早于两层呈现改革日 {TWO_LAYER_SINCE}、且无 <details> → 跳过",
            "stats": {"historical": True},
        }

    # 1) 表格列数
    tables = re.findall(r"<table[^>]*>.*?</table>", src, re.S)
    for t_i, tbl in enumerate(tables, 1):
        thead = re.search(r"<thead>(.*?)</thead>", tbl, re.S)
        if not thead:
            continue
        ncol = len(re.findall(r"<th\b", thead.group(1)))
        body = re.search(r"<tbody>(.*?)</tbody>", tbl, re.S)
        if not body:
            continue
        for r_i, row in enumerate(re.findall(r"<tr[^>]*>.*?</tr>", body.group(1), re.S), 1):
            span = 0
            for a in re.findall(r"<td\b([^>]*)>", row):
                m = re.search(r'colspan="(\d+)"', a)
                span += int(m.group(1)) if m else 1
            if span and span != ncol:
                fail.append(f"表{t_i} 第{r_i}行：表头 {ncol} 列 vs 数据 {span} 列")

    # 2) 嵌套 b ＋ 主表 .tf 第 5 列防 nowrap 撑爆
    if re.search(r"<b>[^<]*<b", src):
        fail.append("存在嵌套 <b>（浏览器会提前闭合，样式串位）")
    for tf_tbl in re.findall(r'<table[^>]*class="[^"]*\btf\b[^"]*"[^>]*>.*?</table>', src, re.S):
        for r_i, row in enumerate(re.findall(r"<tr[^>]*>.*?</tr>", tf_tbl, re.S), 1):
            tds = re.findall(r"<td\b([^>]*)>", row)
            if len(tds) >= 5 and re.search(r'class="[^"]*\bnum\b', tds[4]):
                route(
                    f"主表 .tf 第 {r_i} 行第 5 列误用 class=\"num\"（white-space:nowrap 会撑爆整表，改用 .line/.leg-id/.dist）"
                )
                break

    # 3) details 配对 / 嵌套 / 是否存在
    opens, closes = len(re.findall(r"<details", src)), len(re.findall(r"</details>", src))
    if opens == 0:
        fail.append("缺折叠抽屉（<details> 0 个）——两层呈现未落实")
    if opens != closes:
        fail.append(f"details 未配对：{opens} 开 / {closes} 闭")
    depth = 0
    for m in re.finditer(r"<details|</details>", src):
        depth += 1 if m.group(0) == "<details" else -1
        if depth > 1:
            fail.append("details 出现嵌套（一章一抽屉，不得嵌套）")
            break

    # 4) summary 摘要
    summaries = re.findall(r"<summary>(.*?)</summary>", src, re.S)
    missing = [i for i, s in enumerate(summaries, 1) if "fold-meta" not in s]
    if missing:
        fail.append(f"第 {missing} 个 summary 缺 fold-meta 结论摘要")

    # 4b) 折叠正文密度（配置驱动）
    for m in re.finditer(r"<details[^>]*>(.*?)</details>", src, re.S):
        block = m.group(1)
        sm = re.search(r"<summary>(.*?)</summary>", block, re.S)
        if not sm:
            continue
        head = plain(sm.group(1))
        body_n = len(re.sub(r"\s+", "", plain(block[sm.end():])))
        for kw, floor in DENSITY:
            if kw in head:
                if body_n < floor:
                    route(
                        f"折叠正文过薄：「{kw}」抽屉仅 {body_n} 字 < 下限 {floor} 字"
                        "（折叠是收起来，不是省掉；摘要写得再好也不能替正文）"
                    )
                break

    # 4c) 全文正文总字数（配置驱动）
    _bare = re.sub(r"<style.*?</style>|<script.*?</script>", "", src, flags=re.S)
    total_chars = len(re.sub(r"\s+", "", plain(_bare)))
    if total_chars < FINAL_FLOOR:
        route(f"正文总字数 {total_chars} < {FINAL_FLOOR:,}（低于下限，正文内容不足）")

    # 5) 驾驶舱
    if 'class="verdict"' not in src:
        fail.append("缺第 0 章驾驶舱（.verdict）")
    dk_cards = len(re.findall(r'<div class="dk[ "]', src))
    if dk_cards < 3:
        fail.append(f"驾驶舱卡片 {dk_cards} 张 < 3（该动手的事／贴脸警报／钱与授权）")

    # 6+7) 候选池行数 / 高频组数（配置驱动）
    all_rows = [cells_of(r) for r in rows_of(src)]
    cand_rows, hf_rows = 0, 0
    for tbl in tables:
        trs = [cells_of(r) for r in rows_of(tbl)]
        cand_rows = max(cand_rows, sum(1 for cs in trs if cs and re.match(r"^([AB]-\d+|—)", cs[0])))
    ch10_src = region(src, "高频跟踪台", ["</details>"])
    for tbl in re.findall(r"<table[^>]*>.*?</table>", ch10_src, re.S):
        trs = [cells_of(r) for r in rows_of(tbl)]
        hf_rows = max(
            hf_rows,
            sum(1 for cs in trs if cs and len(cs[0]) > 1 and cs[0][0] in "①②③④⑤⑥⑦⑧⑨⑩⑪⑫"),
        )
    if cand_rows < MIN_CAND_ROWS:
        fail.append(f"候选池 {cand_rows} 行 < {MIN_CAND_ROWS}（须全量保留候选池状态行）")
    if EXPECTED_HF_GROUPS > 0 and hf_rows != EXPECTED_HF_GROUPS:
        fail.append(f"高频跟踪台 {hf_rows} 组 ≠ {EXPECTED_HF_GROUPS}")

    # 8) 关键口径
    for key, label in [
        ("总资产口径", "收益率口径并列"),
        ("除息反算", "除息反算核对"),
        ("版本对齐", "页脚版本对齐"),
    ]:
        if key not in src:
            fail.append(f"缺「{label}」段落（关键词：{key}）")

    # 9) 驾驶舱 vs 正文数字一致
    comparisons = []

    def cmp(field, dock, body, tol, note=""):
        if dock is None or body is None:
            comparisons.append({"field": field, "status": "skipped", "dock": dock, "body": body, "note": note})
            return
        ok = abs(dock - body) <= tol
        comparisons.append(
            {"field": field, "status": "ok" if ok else "mismatch", "dock": dock, "body": body, "tol": tol, "note": note}
        )
        if not ok:
            soft.append(
                f"[9 驾驶舱vs正文] {field}：驾驶舱 {dock:g} vs 正文 {body:g}（容差 {tol:g}）→ {note or '不一致'}"
            )

    mv = re.search(r'<div class="verdict">(.*?)</div>', src, re.S)
    verdict_txt = plain(mv.group(1)) if mv else ""
    deck = ""
    i = src.find('<div class="deck-grid"')
    if i >= 0:
        j = src.find("</section>", i)
        deck = plain(src[i:j if j > 0 else len(src)])
    dock_txt = verdict_txt + " " + deck

    kv = {}
    for cs in all_rows:
        if len(cs) == 2 and all(cs) and len(cs[0]) <= 12:
            kv.setdefault(cs[0], cs[1])

    m_dock = re.search(r"现金\s*([\d.]+)\s*万", dock_txt)
    m_body = re.search(r"总额\s*([\d,]+\.\d+)", kv.get("现金 / 可用", "") or kv.get("现金", ""))
    dock_cash = float(m_dock.group(1)) if m_dock else None
    body_cash = num(m_body.group(1)) if m_body else None
    cmp(
        "现金（万）",
        dock_cash,
        round(body_cash / 10000, 2) if body_cash is not None else None,
        0.011,
        f"正文现金 {m_body.group(1) if m_body else '解析不到'} 元",
    )
    stats["body_cash_yuan"] = body_cash

    ta_txt = next((v for k, v in kv.items() if k.replace(" ", "") in ("总资产", "总资产与对平")), "")
    m_body_ta = re.search(r"([\d,]+\.\d{2})", ta_txt)
    body_ta = num(m_body_ta.group(1)) if m_body_ta else None
    m_dock_ta = (
        re.search(r"总资产[^0-9]{0,6}([\d.]+)\s*万", dock_txt)
        or re.search(r"总资产[^0-9]{0,6}([\d,]+\.\d{2})", dock_txt)
    )
    if m_dock_ta and "万" in m_dock_ta.group(0):
        dock_ta = float(m_dock_ta.group(1)) * 10000
    elif m_dock_ta:
        dock_ta = num(m_dock_ta.group(1))
    else:
        dock_ta = None
    cmp("总资产", dock_ta, body_ta, 1.0, "驾驶舱未写总资产时本项跳过")
    stats["body_ta"] = body_ta

    m_dock_pct = re.search(r"(跌|涨)\s*([\d.]+)\s*%", dock_txt)
    dock_pct = float(m_dock_pct.group(2)) if m_dock_pct else None
    m_body_pct = re.search(r"总资产口径[^%]{0,12}?([\d.]+)\s*%", src)
    body_pct = float(m_body_pct.group(1)) if m_body_pct else None
    cmp("当日%（总资产口径）", dock_pct, body_pct, 0.011, f"正文 {m_body_pct.group(1) if m_body_pct else '解析不到'}%")

    m_stock = re.search(r"股票\s*([\d,]+\.\d{2})", ta_txt)
    m_cash2 = re.search(r"现金\s*([\d,]+\.\d{2})", ta_txt)
    if body_ta and m_stock and m_cash2:
        calc = num(m_stock.group(1)) + num(m_cash2.group(1))
        ok = abs(calc - body_ta) <= 0.05
        comparisons.append({"field": "恒等式 总资产＝股票＋现金", "status": "ok" if ok else "mismatch", "dock": calc, "body": body_ta, "tol": 0.05})
        if not ok:
            soft.append(f"[9 驾驶舱vs正文] 恒等式不平：股票 {m_stock.group(1)} ＋ 现金 {m_cash2.group(1)} ＝ {calc:,.2f} ≠ {body_ta:,.2f}")
    else:
        comparisons.append({"field": "恒等式 总资产＝股票＋现金", "status": "skipped", "note": "总资产行未拆出股票/现金两个数"})
    stats["comparisons"] = comparisons
    stats["compared_ok"] = sum(1 for c in comparisons if c["status"] == "ok")

    # 10) 待办覆盖
    pending, pl_ok, pl_err = None, False, ""
    try:
        r = subprocess.run([sys.executable, str(PLAN_LINT), "--json"], capture_output=True, text=True, encoding="utf-8", timeout=60)
        pending = json.loads(r.stdout)["stats"]["pending_list"]
        pl_ok = True
    except Exception as exc:
        pl_err = f"{type(exc).__name__}: {exc}"
    ch14 = region(src, "执行清单未完成项", ["</details>"])
    html_todos = sorted(set(re.findall(r"T-\d+", ch14)))
    if pending is None:
        route(f"[10 待办覆盖] 取不到 plan_lint 的 pending_list（{pl_err}）→ 本项跳过")
    elif not ch14:
        route("[10 待办覆盖] 找不到第 14 章（「执行清单未完成项」）→ 本项跳过")
    else:
        lost = [t for t in pending if t not in html_todos]
        extra = [t for t in html_todos if t not in pending]
        if lost:
            route(f"[10 待办覆盖] 第 14 章缺 {len(lost)} 条（计划 §五 仍未关闭）：" + "、".join(lost))
        if extra:
            route(f"[10 待办覆盖] 第 14 章多出 {len(extra)} 条（已不在 pending）：" + "、".join(extra))
    stats["todos"] = {"plan_lint_ok": pl_ok, "pending": pending and len(pending), "html": len(html_todos), "html_list": html_todos}

    # 11) 候选池标的集合
    doc_codes, doc_name = {}, {}
    if CAND_POOL.exists():
        txt = CAND_POOL.read_text(encoding="utf-8")
        sec0 = region(txt, "## 〇、", ["## 〇之二"])
        for line in sec0.splitlines():
            if not line.strip().startswith("|"):
                continue
            cs = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cs) < 2:
                continue
            codes = re.findall(r"\b(\d{6})\b", cs[1])
            for c in codes:
                doc_codes[c] = True
                doc_name.setdefault(c, re.sub(r"\s*\d{6}.*$", "", cs[1])[:12])
    ch9 = region(src, "候选池全池巡检", ["</details>"])
    html_codes = set(re.findall(r"\b(\d{6})\b", ch9))
    if not doc_codes:
        soft.append("[11 候选池集合] 候选池清单 §〇 一个代码也没解析到 → 本项跳过")
    elif not ch9:
        soft.append("[11 候选池集合] 找不到第 9 章（「候选池全池巡检」）→ 本项跳过")
    else:
        lost = sorted(set(doc_codes) - html_codes)
        extra = sorted(html_codes - set(doc_codes))
        if lost:
            soft.append(f"[11 候选池集合] 第 9 章缺 {len(lost)} 只：" + "、".join(f"{c}（{doc_name.get(c, '?')}）" for c in lost))
        if extra:
            soft.append(f"[11 候选池集合] 第 9 章多出 {len(extra)} 只不在 §〇 表里：" + "、".join(extra))
    stats["candidates"] = {"doc": len(doc_codes), "html": len(html_codes)}

    # 12) fold-meta 禁空话
    bad_meta = []
    for s in summaries:
        m = re.search(r'<span class="fold-meta">(.*?)</span>', s, re.S)
        if not m:
            continue
        t = plain(m.group(1))
        hit = [w for w in FOLD_BLACK if w in t]
        if not hit and (t.strip() in ("略", "略。") or "（略）" in t or "(略)" in t):
            hit = ["略"]
        if hit:
            bad_meta.append((hit[0], t[:40]))
    for w, t in bad_meta:
        soft.append(f"[12 fold-meta 空话] 命中「{w}」：{t} → 摘要必须写结论与关键数字")
    stats["fold_meta_checked"] = len(summaries)

    # 13) 章节齐全
    missing_ch = [label for label, key in CHAPTER_KEYS if key not in src]
    for label in missing_ch:
        soft.append(f"[13 章节齐全] 缺 {label}（关键字串未出现）")
    stats["chapters_missing"] = missing_ch

    # 14) 账本快照存在／断档
    snap = {"date": None, "trading_day": None, "status": "?"}
    m_date = re.search(r"(20\d{6})", path.stem)
    if not m_date:
        snap["status"] = "文件名里没有 8 位日期 → 跳过"
    else:
        d = m_date.group(1)
        snap["date"] = d
        if d < SNAPSHOT_SINCE:
            snap["status"] = f"早于快照制度建立日 {SNAPSHOT_SINCE} → 跳过"
        elif tcal is None:
            snap["status"] = "日历模块不可用 → 跳过"
            notice.append("[14 快照断档] trading_calendar 不可用，快照检查降级为提示（不判 FAIL）")
        else:
            td = tcal.is_trading_day(d)
            snap["trading_day"] = td
            if td is False:
                snap["status"] = "当日非交易日 → 不需要快照，跳过"
            elif td is None:
                wd = tcal._d(d)
                snap["status"] = f"日历未覆盖（weekday={wd.strftime('%A')}）→ 只提示，不判 FAIL"
                notice.append(f"[14 快照断档] {d} 超出交易日历观测区间，快照检查降级为提示（不判 FAIL）")
            else:
                prev = tcal.prev_trading_day(d)
                need = [(f"账本快照_{d}.json", "当日"), (f"账本快照_{prev:%Y%m%d}.json", f"上一交易日（{prev:%Y-%m-%d}）")]
                lost = [f"{nm}（{lab}）" for nm, lab in need if not (SNAP_DIR / nm).exists()]
                snap["prev"] = f"{prev:%Y%m%d}"
                if lost:
                    snap["status"] = "断档"
                    soft.append(f"[14 快照断档] 缺 " + "、".join(lost) + " → 当日盈亏反算链断档")
                else:
                    snap["status"] = "当日＋上一交易日均有快照"
    stats["snapshot"] = snap

    # 15) 默认展开区行数 ≤ max_open_lines
    body = re.sub(r"(?s)<style.*?</style>", "", src)
    body = re.sub(r"(?s)<script.*?</script>", "", body)
    body = re.sub(r"(?s)<!--.*?-->", "", body)
    body = re.sub(r'(?s)<details[^>]*class="fold".*?</details>', "", body)
    open_lines = len([ln for ln in body.split("\n") if ln.strip()])
    stats["open_lines"] = open_lines
    if is_template:
        notice.append(f"[15 展开行数] 折叠外 {open_lines} 行 —— 样张不受 ≤{MAX_OPEN_LINES} 行约束")
    elif is_hist:
        notice.append(f"[15 展开行数] 折叠外 {open_lines} 行 —— 历史稿不回检")
    elif open_lines > MAX_OPEN_LINES:
        soft.append(
            f"[15 展开行数] 折叠外 **{open_lines} 行** > {MAX_OPEN_LINES} —— 默认展开区超目标 {open_lines - MAX_OPEN_LINES} 行"
        )
    else:
        stats["open_lines_ok"] = True

    # 16) 落盘快照溯源校验
    snap_root = ROOT / "数据快照"
    src_checks = {}

    pkg_path = None
    if file_date and (snap_root / file_date / "复盘数据包.json").exists():
        pkg_path = snap_root / file_date / "复盘数据包.json"
    elif snap_root.exists():
        cands_pkg = sorted(snap_root.glob("20*/复盘数据包.json"))
        if cands_pkg:
            pkg_path = cands_pkg[-1]

    # 16a) 仅当 two_quarter_avg.value 非空时校验
    if pkg_path and pkg_path.exists():
        try:
            pkg_data = json.loads(pkg_path.read_text(encoding="utf-8"))
            al = (pkg_data.get("industry") or {}).get("aluminum") or {}
            tqa = al.get("two_quarter_avg") or {}
            spot = al.get("spot") or {}
            exp_avg = tqa.get("value")
            exp_margin = tqa.get("margin_pct")
            exp_spot = spot.get("value")
            exp_date = tqa.get("as_of") or spot.get("date")
            ch10 = region(src, "高频跟踪台", ["</details>"])
            if exp_avg is not None and ch10:
                if exp_date and re.search(rf"{exp_date[-5:]}\s*日盘未生成", ch10):
                    route(
                        f"[16a 落盘溯源·两季均价] 第 10 章写「{exp_date[-5:]} 日盘未生成」，但 {pkg_path.parent.name}/复盘数据包.json 已落盘 {exp_date} 收盘 {exp_spot}"
                    )
                m_avg = re.search(r"两季均价\s*([\d,]+\.\d+)", plain(ch10))
                if m_avg:
                    got_avg = num(m_avg.group(1))
                    if got_avg is not None and abs(got_avg - float(exp_avg)) > 0.15:
                        route(f"[16a 落盘溯源·两季均价] 第 10 章两季均价 {got_avg:g} ≠ 复盘数据包.json {exp_avg:g}（as_of={exp_date}）")
                m_mg = re.search(r"余量\s*\+?([\d.]+)%", plain(ch10))
                if m_mg and exp_margin is not None:
                    got_mg = num(m_mg.group(1))
                    if got_mg is not None and abs(got_mg - float(exp_margin)) > 0.02:
                        route(f"[16a 落盘溯源·两季均价] 第 10 章余量 +{got_mg:g}% ≠ 复盘数据包.json +{exp_margin:g}%（as_of={exp_date}）")
                src_checks["l3_pkg"] = str(pkg_path.relative_to(ROOT))
        except Exception as exc:
            notice.append(f"[16a 落盘溯源] 解析 {pkg_path.name} 失败：{exc}")

    # 16b) 第 1 章候选池 data_ts 与落盘路径（阈值配置驱动）
    pool_row = kv.get("候选池价格", "")
    if pool_row and snap_root.exists():
        m_ts = re.search(r"data_ts\s*(\d{14})", pool_row)
        m_file = re.search(r"数据快照[/\\](20\d{6})[/\\](quotes_\d+\.json)", pool_row)
        m_dir = re.search(r"数据快照[/\\](20\d{6})[/\\]?", pool_row)
        latest_pool_q = None
        for qf in sorted(snap_root.glob("20*/quotes_*.json")):
            try:
                qd = json.loads(qf.read_text(encoding="utf-8"))
                if isinstance(qd, dict) and (qd.get("count") or 0) >= MIN_POOL_QUOTE_CNT and qd.get("data_ts"):
                    latest_pool_q = (qf, str(qd.get("data_ts")))
            except Exception:
                continue
        if m_file:
            target_q = snap_root / m_file.group(1) / m_file.group(2)
            if not target_q.exists():
                route(f"[16b 落盘溯源·行情] 第 1 章引用的落盘文件不存在：{m_file.group(0)}")
            elif m_ts:
                try:
                    qd = json.loads(target_q.read_text(encoding="utf-8"))
                    if str(qd.get("data_ts", "")) != m_ts.group(1):
                        route(f"[16b 落盘溯源·行情] 第 1 章 data_ts {m_ts.group(1)} ≠ {m_file.group(0)} 实存 {qd.get('data_ts')}")
                except Exception:
                    pass
        elif m_ts and latest_pool_q:
            lqf, lts = latest_pool_q
            if m_ts.group(1) != lts:
                route(f"[16b 落盘溯源·行情] 第 1 章 data_ts {m_ts.group(1)} ≠ 最新全池落盘 {lqf.parent.name}/{lqf.name} 的 {lts}")
            if m_dir and m_dir.group(1) != lqf.parent.name:
                route(f"[16b 落盘溯源·行情] 第 1 章落盘目录 数据快照/{m_dir.group(1)}/ 早于最新全池落盘 数据快照/{lqf.parent.name}/{lqf.name}")
        src_checks["quotes_checked"] = True

    # 16c & 16d) 动态遍历全部配置账本
    book_snap = None
    if file_date and (SNAP_DIR / f"账本快照_{file_date}.json").exists():
        book_snap = SNAP_DIR / f"账本快照_{file_date}.json"
    elif SNAP_DIR.exists():
        snaps = sorted(SNAP_DIR.glob("账本快照_20*.json"))
        if snaps:
            book_snap = snaps[-1]
    if book_snap and book_snap.exists():
        try:
            bs = json.loads(book_snap.read_text(encoding="utf-8"))
            accs = bs.get("accounts") or {}
            cash_row = kv.get("现金 / 可用", "")
            any_pos_cash = any(float((a or {}).get("availableFunds") or 0) > 0 for a in accs.values())
            if cash_row and any_pos_cash:
                cleaned_cash = re.sub(r"不能[^。；;]*?可用额[＝=]\s*0", "", cash_row)
                if re.search(r"可用额\s*[＝=]\s*0\b", cleaned_cash):
                    route(f"[16c 落盘溯源·现金] {book_snap.name} 存在 availableFunds>0 账本，不能笼统写「可用额＝0」")

            repo_names = {str(a.get("name") or a.get("code")) for a in accounts_cfg if a.get("reverse_repo_habit")}
            has_repo_cash = any(float((accs.get(nm) or {}).get("availableFunds") or 0) > 0 for nm in repo_names)
            if cash_row and has_repo_cash and "逆回购" in cash_row and "待用户确认" not in cash_row and "待确认" not in cash_row:
                route("[16c 落盘溯源·逆回购] 第 1 章提及逆回购状态，但未标注「待确认」（逆回购属账本外事实）")

            if data_mode == "mcp":
                src_row = kv.get("取数来源", "")
                for acc_name, acc_obj in accs.items():
                    sync_ts = (acc_obj or {}).get("lastSyncTime")
                    if sync_ts and acc_name in src_row:
                        m_acc = re.search(re.escape(acc_name) + r"[^／/]*", src_row)
                        if m_acc and re.search(r"lastSyncTime\s*字段未返回|该字段未返回", m_acc.group(0)) and str(sync_ts) not in m_acc.group(0):
                            route(f"[16d 落盘溯源·同步时间] {book_snap.name} {acc_name} lastSyncTime={sync_ts}，第 1 章不得只写「字段未返回」")
            src_checks["book_snap"] = book_snap.name
        except Exception as exc:
            notice.append(f"[16c/d 落盘溯源·账本] 解析 {book_snap.name} 失败：{exc}")
    stats["source_checks"] = src_checks

    # 17) 护眼看板新版模板校验
    if is_delivery and file_date and file_date >= DASHBOARD_SINCE:
        missing_ui = []
        if "kpi-strip" not in src:
            missing_ui.append("顶部 4 格 KPI 条(.kpi-strip)")
        if "data-set-theme" not in src:
            missing_ui.append("三主题切换(data-set-theme)")
        if "toggleAllFolds" not in src:
            missing_ui.append("全部展开/收起按钮(toggleAllFolds)")
        if missing_ui:
            fail.append("[17 护眼看板模板] 缺少新版模板组件：" + "、".join(missing_ui))
        if re.search(r"#008300|#0ca30c", src, re.I):
            fail.append("[17 护眼看板模板] 检测到旧版高饱和绿色值(#008300/#0ca30c)；请改用 template.html")

    if lenient:
        warn.extend(soft)
        warn.extend(notice)
    else:
        fail.extend(soft)
        warn.extend(notice)

    stats.update({"tables": len(tables), "folds": opens, "summaries": len(summaries), "dk_cards": dk_cards, "cand_rows": cand_rows, "hf_rows": hf_rows})
    result = {"file": path.name, "lenient": lenient, "fail": fail, "warn": warn, "stats": stats}
    if verbose:
        result["trace"] = {"comparisons": comparisons, "html_todos": html_todos, "html_codes": sorted(html_codes)}
    return result


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    quiet = "--quiet" in sys.argv
    lenient = "--lenient" in sys.argv
    json_out = "--json" in sys.argv
    verbose = "--verbose" in sys.argv
    files = [Path(p) for p in sys.argv[1:] if not p.startswith("--")]
    if not files:
        print(__doc__)
        return 2
    results = []
    for p in files:
        if not p.exists():
            print(f"FAIL: 找不到 {p}")
            return 1
        results.append(lint(p, lenient, verbose))

    if json_out:
        print(json.dumps({"lenient": lenient, "results": results}, ensure_ascii=False, indent=1))
        return max(1 if r["fail"] else 0 for r in results)

    rc = 0
    for r in results:
        if r.get("skipped"):
            print(f"SKIP：{r['file']} —— {r['skip_reason']}")
            continue
        if not quiet:
            print(f"文件：{r['file']}")
            s = r["stats"]
            print(
                f"表格 {s['tables']} 个｜折叠抽屉 {s['folds']} 个｜summary {s['summaries']} 个"
                f"｜驾驶舱卡片 {s['dk_cards']} 张｜候选池 {s['cand_rows']} 行｜高频 {s['hf_rows']} 组"
            )
            if verbose:
                print(
                    f"  数字比对：{s['compared_ok']}/{len(s['comparisons'])} 项一致"
                    f"｜待办：pending {s['todos']['pending']} vs 第14章 {s['todos']['html']}"
                    f"｜候选池代码：清单 {s['candidates']['doc']} vs 第9章 {s['candidates']['html']}"
                    f"｜快照：{s['snapshot']['status']}"
                )
                for c in s["comparisons"]:
                    if c["status"] != "ok":
                        print(f"    未比成/不一致：{c['field']} dock={c.get('dock')} body={c.get('body')} {c.get('note', '')}")
            print("— 检查结果 —")
        for w in r["warn"]:
            print("WARN:", w)
        if r["fail"]:
            for f in r["fail"]:
                print("FAIL:", f)
            print(f"共 {len(r['fail'])} 项 FAIL —— 交付前必须清零")
            rc = 1
        else:
            tail = "" if lenient else "（扩展检查已按 FAIL 计；加 --lenient 可只报不拦）"
            print(
                "PASS：列数一致 / 无嵌套 b / details 配对且不嵌套 / summary 全带摘要 / "
                "驾驶舱齐全 / 候选池与高频达标 / 关键口径齐 / 驾驶舱与正文数字一致 / "
                "待办双向覆盖 / 候选池代码集合一致 / fold-meta 无空话 / 章节齐全 / 快照不断档" + tail
            )
    return rc


if __name__ == "__main__":
    sys.exit(main())
