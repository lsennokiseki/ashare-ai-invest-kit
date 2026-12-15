#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""计划总表自检器（配置驱动 · 通用 18 项校验）

用途：每次修改 `复盘与计划/止盈止损计划/当前生效计划_总表.md` 后运行，
      防止档位编号、授权总额、豁免表、待办清单与在架单之间出现静默矛盾。

用法：
    python 工具/plan_lint.py
    python 工具/plan_lint.py --verbose      显示解析到的每只标的档位、编号、跳号与待办清单
    python 工具/plan_lint.py --json         输出机器可读结果（供 review_lint / daily_prep 消费）
    python 工具/plan_lint.py --lenient      扩展检查只报 WARN、不拦退出码
    python 工具/plan_lint.py <另一个.md>      对指定文件运行（不改动真表）

退出码：0 = 全通过（允许 WARN）；1 = 有 FAIL。
"""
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

PLAN = ROOT / "复盘与计划" / "止盈止损计划" / "当前生效计划_总表.md"

ID_PAT = re.compile(r"`([A-Z]{2})\.(TM|[BSTAXR])(\d)`")
LEG_PAT = re.compile(r"`([A-Z]{2})\.([BST])(\d)`")   # 价格档（方向检查只认 B/S/T）
NUM_PAT = re.compile(r"(\d+(?:\.\d+)?)")
IDLIKE = re.compile(r"[A-Z]{2}\.(?:TM|[BSTAXR])\d+")
PRICE_WINDOW = 8
GAP_KINDS = ("B", "S", "T", "TM", "A")
CODE_PAT = re.compile(r"\b(\d{6})\b")


def section(text, start_kw, end_kw):
    """取两个标题之间的正文"""
    i = text.find(start_kw)
    if i < 0:
        return ""
    j = text.find(end_kw, i + len(start_kw))
    return text[i:j if j > 0 else len(text)]


def parse_expected_ids(sec1):
    """从 §1.0 对照表动态解析 {sid: 名称代码描述}"""
    sec10 = section(sec1, "### 1.0", "### 1.1") or sec1
    idmap = {}
    for line in sec10.splitlines():
        for m in re.finditer(r"\|\s*`([A-Z]{2})`\s*\|\s*([^|]+?)\s*(?=\|)", line):
            sid, cell = m.group(1), m.group(2).strip()
            idmap[sid] = cell
    return idmap


def _price_after(line, end):
    """编号结束后 8 字内起头的第一个数字；没有则 None"""
    seg = IDLIKE.sub("  ", line[end:end + 40])
    m = NUM_PAT.search(seg)
    return float(m.group(1)) if m and m.start() < PRICE_WINDOW else None


def is_continuation(line):
    """`| ↳ ...` 是上一行的续行，不算新的一只标的"""
    return bool(re.match(r"\|\s*[↳]", line.strip()))


def parse_positions(sec):
    """→ {id: {'B': [(n, price)], 'S': [...], 'T': [...]}, ...}、{id: {行号}}"""
    legs, rows = {}, {}
    for ln, line in enumerate(sec.splitlines(), 1):
        if not line.strip().startswith("|"):
            continue
        found = list(LEG_PAT.finditer(line))
        if not found:
            continue
        for m in found:
            sid, kind, num = m.group(1), m.group(2), int(m.group(3))
            price = _price_after(line, m.end())
            if price is None:
                continue
            legs.setdefault(sid, {"B": [], "S": [], "T": []})[kind].append((num, price))
            if not is_continuation(line):
                rows.setdefault(sid, set()).add(ln)
    for sid in legs:
        for k in legs[sid]:
            legs[sid][k].sort()
    return legs, rows


def parse_id_refs(sec):
    """→ [{sid, kind, num, line, head, price, text}]"""
    refs, head = [], 0
    for ln, line in enumerate(sec.splitlines(), 1):
        s = line.strip()
        if s.startswith("|") and not is_continuation(s):
            head = ln
        for m in ID_PAT.finditer(line):
            kind = m.group(2)
            refs.append({
                "sid": m.group(1),
                "kind": kind,
                "num": int(m.group(3)),
                "line": ln,
                "head": head or ln,
                "price": _price_after(line, m.end()) if kind in ("B", "S", "T") else None,
                "text": s,
            })
    return refs


def row_groups(sec):
    """把 §一 的表格切成"标的行为一组"：[(首行号, 组文本)]，续行并入上一组。"""
    groups, cur = [], None
    for ln, line in enumerate(sec.splitlines(), 1):
        s = line.strip()
        if not s.startswith("|") or set(s) <= set("|-: "):
            continue
        if is_continuation(s) and cur is not None:
            cur[1] += "\n" + s
        else:
            cur = [ln, s]
            groups.append(cur)
    return [(ln, txt) for ln, txt in groups]


def total_wan_of(group_text):
    """组内「授权总额 N 万」→ N"""
    m = re.search(r"授权总额\s*\**\s*(\d+(?:\.\d+)?)\s*万", group_text)
    return float(m.group(1)) if m else None


def main():
    global PLAN
    verbose = "--verbose" in sys.argv
    json_out = "--json" in sys.argv
    strict = "--strict" in sys.argv
    lenient = "--lenient" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if args:
        PLAN = Path(args[0])
    if not PLAN.exists():
        print(f"FAIL: 找不到 {PLAN}")
        return 1

    text = PLAN.read_text(encoding="utf-8")
    fail, warn, soft = [], [], []

    sec1 = section(text, "## 一、", "## 二、")
    sec2 = section(text, "## 二、", "## 三、")
    sec35 = section(text, "## 三之五、", "## 四、")
    if not sec35:
        sec35 = section(text, "## 三之五", "## 四、")
    sec5 = section(text, "## 五、", "## 六、")

    expected_ids = parse_expected_ids(sec1)
    if not expected_ids:
        fail.append("§1.0 标的编号对照表为空")

    closed_positions = config_loader.get_closed_positions()

    legs, rows = parse_positions(sec1)
    refs = parse_id_refs(sec1)
    groups = row_groups(sec1)

    # 标的 → 成本价（S/T 档方向检查要用）
    cost = {}
    for sid in expected_ids:
        for _, txt in groups:
            if f"`{sid}`" not in txt:
                continue
            m = re.search(r"([\d,]+)\s*(?:股|份)\s*/\s*(?:账面\s*)?([−\-]?[\d.]+)", txt)
            if m:
                try:
                    cost[sid] = float(m.group(2).replace("−", "-"))
                except ValueError:
                    cost[sid] = None
                break

    # 1) §1.0 标的全部入表
    missing = [f"{k} {v}" for k, v in expected_ids.items() if f"`{k}`" not in sec1]
    if missing:
        fail.append(f"持仓未入表（{len(missing)} 只）：" + "、".join(missing))

    # 2) 同一标的多行
    for sid, lns in rows.items():
        if len(lns) > 1:
            fail.append(f"`{sid}` 出现在多行（第 {'、'.join(map(str, sorted(lns)))} 行）→ 可能重复定义")

    # 3-5) 单调性
    for sid, d in legs.items():
        for kind, label, need_desc in (("B", "买入档", True), ("S", "止盈档", False), ("T", "止损档", True)):
            seq = [p for _, p in d[kind]]
            if len(seq) < 2:
                continue
            ok = (
                all(a > b for a, b in zip(seq, seq[1:]))
                if need_desc
                else all(a < b for a, b in zip(seq, seq[1:]))
            )
            if not ok:
                direction = "递减" if need_desc else "递增"
                fail.append(f"`{sid}` {label}价格未严格{direction}：{seq}")

    # 7) 豁免表失效条件不能空
    for line in sec35.splitlines():
        if not line.strip().startswith("| **豁-"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 7 or len(cells[6]) < 15:
            fail.append(f"豁免行失效条件缺失或过短：{cells[1][:20] if len(cells) > 1 else '?'}")

    # 9) 待办计数
    pending = []
    for line in sec5.splitlines():
        if not line.startswith("| ") or line.startswith("| ~~"):
            continue
        m = re.match(r"\|\s*\*\*(T-\d+)\*\*", line)
        if m:
            pending.append(m.group(1))
    pending.sort()

    # 10) 已清仓黑名单（来自 workspace_config.json）
    for code, name in closed_positions.items():
        for line in sec1.splitlines():
            if line.strip().startswith("|") and code in line:
                fail.append(f"已清仓标的「{name} {code}」出现在 §一 主表 → 应只保留在已关闭档案")

    # 11) 静默失效兜底
    parsed_totals = [total_wan_of(txt) for _, txt in groups if total_wan_of(txt) is not None]
    if "授权总额" in sec1 and not parsed_totals:
        warn.append("§一 有「授权总额」字样但一个金额也没解析到（格式可能变化）→ 授权总额对账本轮跳过")

    # 12) 在架委托单计数
    on_book = 0
    for line in sec2.splitlines():
        m = re.match(r"\|\s*(\d+)(?:\s*[-–]\s*(\d+))?\s*\|", line)
        if m:
            a = int(m.group(1))
            b = int(m.group(2)) if m.group(2) else a
            on_book += b - a + 1

    # 13) 编号唯一性与跳号检查
    seen = {}
    for r in refs:
        if r["kind"] in ("B", "S", "T") and r["price"] is not None:
            seen.setdefault((r["sid"], r["kind"], r["num"]), []).append(r)
    dup_ids = []
    for (sid, kind, num), occ in seen.items():
        if len(occ) > 1:
            prices = "／".join(f"{o['price']:g}（第 {o['line']} 行）" for o in occ)
            dup_ids.append(f"{sid}.{kind}{num}")
            soft.append(f"[13 编号唯一性] `{sid}.{kind}{num}` 重复定义 {len(occ)} 次：{prices} → 须改名或删一处")
    heads = {}
    for r in refs:
        if r["kind"] not in ("B", "S", "T"):
            heads.setdefault((r["sid"], r["kind"], r["num"]), set()).add(r["head"])
    for (sid, kind, num), hs in heads.items():
        if len(hs) > 1:
            dup_ids.append(f"{sid}.{kind}{num}")
            soft.append(
                f"[13 编号唯一性] `{sid}.{kind}{num}` 在 {len(hs)} 个表格行里各出现一次"
                f"（第 {'、'.join(map(str, sorted(hs)))} 行）→ 须改名或删一处"
            )

    gap_findings, excluded_series = [], []
    series = {}
    for r in refs:
        series.setdefault((r["sid"], r["kind"]), set()).add(r["num"])
    for (sid, kind), nums in sorted(series.items()):
        top = max(nums)
        lost = [n for n in range(1, top + 1) if n not in nums]
        if not lost:
            continue
        if kind not in GAP_KINDS:
            excluded_series.append({
                "id": f"{sid}.{kind}",
                "nums": sorted(nums),
                "reason": "该类型不参与跳号检查（提醒线/处置项），仅登记不判",
            })
            continue
        gap_findings.append(
            f"{sid}.{kind} 缺 " + "、".join(f"{sid}.{kind}{n}" for n in lost) + f"（已有 {sorted(nums)}）"
        )
    for g in gap_findings:
        soft.append(f"[13 编号唯一性] 跳号：{g}")

    # 14) 跨章节一致性
    code2sid = {}
    for sid, nm in expected_ids.items():
        m = CODE_PAT.search(nm)
        if m:
            code2sid[m.group(1)] = sid
    sec1_prices = {}
    for r in refs:
        if r["price"] is not None:
            sec1_prices.setdefault(r["sid"], set()).add(round(r["price"], 4))

    cross_checked, cross_skipped, cross_bad = 0, [], []
    lines2 = sec2.splitlines()
    trig_col = None
    for line in lines2:
        if line.strip().startswith("|") and "触发价" in line:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            for i, c in enumerate(cells):
                if "触发价" in c:
                    trig_col = i
            break
    if trig_col is None:
        cross_skipped.append("§二 未找到「触发价」表头 → 该节比对跳过")
    else:
        for line in lines2:
            if not re.match(r"\|\s*\d", line):
                continue
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(cells) <= trig_col:
                cross_skipped.append(f"§二 行短于表头：{line.strip()[:40]}")
                continue
            codes = CODE_PAT.findall(line)
            sid = next((code2sid[c] for c in codes if c in code2sid), None)
            cell = re.sub(r"[*\s]", "", cells[trig_col])
            prices = [float(x) for x in re.findall(r"\d+\.\d+", cell)]
            if sid is None:
                cross_skipped.append(f"§二 触发价 {cell} 认不出标的（代码 {'、'.join(codes) or '无'}）")
                continue
            if not prices:
                cross_skipped.append(f"§二 `{sid}` 触发价单元格解析不到数字：{cells[trig_col][:30]}")
                continue
            for p in prices:
                cross_checked += 1
                if round(p, 4) not in sec1_prices.get(sid, set()):
                    cross_bad.append(
                        f"§二 `{sid}` 触发价 {p:g} 在 §一 该标的下找不到同价档位"
                        f"（§一 有 {'／'.join(f'{x:g}' for x in sorted(sec1_prices.get(sid, [])))}）"
                    )
    for r in parse_id_refs(sec5):
        if r["price"] is None:
            continue
        base = sec1_prices.get(r["sid"], set())
        if not base:
            continue
        cross_checked += 1
        if round(r["price"], 4) not in base:
            cross_bad.append(
                f"§五 第 {r['line']} 行 `{r['sid']}.{r['kind']}{r['num']}` 写 {r['price']:g}，"
                f"§一 该标的下无此价（{'／'.join(f'{x:g}' for x in sorted(base))}）"
            )
    for b in cross_bad:
        soft.append(f"[14 跨章节一致性] {b}")
    if cross_checked == 0:
        soft.append("[14 跨章节一致性] 一处也没比对成功 → 请核 §二 表头与编号写法")

    # 8 / 15 / 18) 通用化豁免额度与各档金额对账
    exemption_recon, ex_rows = [], []
    for line in sec35.splitlines():
        s = line.strip()
        if not s.startswith("| **豁-"):
            continue
        cells = [c.strip() for c in s.strip("|").split("|")]
        if len(cells) < 5:
            continue
        tag = re.sub(r"[*]", "", cells[0])
        m = re.search(r"`([A-Z]{2})`", cells[1])
        sid = m.group(1) if m else None
        new_wan = re.search(r"(\d+(?:\.\d+)?)\s*万", cells[4])
        new_legs = re.search(r"(\d+)\s*档", cells[4])
        sec1_wan = None
        sec1_txt = None
        if sid:
            for _, txt in groups:
                if f"`{sid}`" in txt:
                    sec1_txt = txt
                    sec1_wan = total_wan_of(txt)
                    if sec1_wan is not None:
                        break
        item = {
            "exemption": tag,
            "sid": sid,
            "new_value_wan": float(new_wan.group(1)) if new_wan else None,
            "new_legs": int(new_legs.group(1)) if new_legs else None,
            "sec1_total_wan": sec1_wan,
            "status": "?",
        }
        if item["new_value_wan"] is None:
            item["status"] = "豁免「新值」列解析不到 N 万"
        elif sec1_wan is None:
            item["status"] = "not_comparable（§一 该标的未写授权总额）"
        elif abs(item["new_value_wan"] - sec1_wan) < 0.001:
            item["status"] = "equal"
        else:
            item["status"] = "mismatch"
            soft.append(
                f"[15 豁免额度对账] {tag} 新值 {item['new_value_wan']:g} 万 ≠ "
                f"§一 `{sid}` 授权总额 {sec1_wan:g} 万"
            )

        # 规则 8 通用化：核对对应标的各档金额合计 ≤ 授权总额
        if sid and sec1_txt and sec1_wan is not None:
            parts = [float(x) for x in re.findall(r"（\s*(\d+(?:\.\d+)?)\s*万\s*）", sec1_txt)]
            used = re.search(r"(\d+(?:\.\d+)?)\s*万\s*[，,]\s*\**\s*不可回溯", sec1_txt)
            if parts or used:
                subtotal = sum(parts) + (float(used.group(1)) if used else 0.0)
                if subtotal > sec1_wan + 0.001:
                    fail.append(f"[8 授权金额] `{sid}` 各档金额合计 {subtotal:.2f} 万 > 授权总额 {sec1_wan} 万")
                elif subtotal < sec1_wan - 0.5:
                    warn.append(
                        f"[8 授权金额] `{sid}` 各档金额覆盖 {subtotal:.2f} 万／授权 {sec1_wan} 万，"
                        f"差额 {sec1_wan - subtotal:.2f} 万未说明"
                    )

        # 规则 18 通用化：核对买入档位数与豁免登记档位数一致
        if sid and item["new_legs"] is not None:
            n_b_legs = len(legs.get(sid, {}).get("B", []))
            item["sec1_legs"] = n_b_legs
            if item["new_legs"] != n_b_legs:
                soft.append(
                    f"[18 豁免档位对账] {tag} 写 {item['new_legs']} 档，"
                    f"§一 `{sid}` 实际买入档位 {n_b_legs} 档"
                )
        elif sid and legs.get(sid, {}).get("B"):
            item["sec1_legs"] = len(legs[sid]["B"])

        exemption_recon.append(item)
        ex_rows.append(item)

    if not ex_rows:
        warn.append("[15 豁免额度对账] §3.5.1 豁免表为空（当前无在册豁免）")

    # 16) 待办覆盖自查
    sub_open, sub_closed = [], []
    for name, kw_end in (("5.1", "### 5.2"), ("5.2", "### 5.3"), ("5.3", "## 六、")):
        sub = section(sec5, "### " + name, kw_end)
        for line in sub.splitlines():
            s = line.strip()
            m_open = re.match(r"\|\s*\*\*(T-\d+)\*\*", s)
            m_closed = re.match(r"\|\s*~~\*\*(T-\d+)\*\*~~", s)
            if m_closed:
                sub_closed.append(m_closed.group(1))
            elif m_open:
                sub_open.append(m_open.group(1))
            elif s.startswith("|") and "T-" in s and not set(s) <= set("|-: "):
                ids = re.findall(r"T-\d+", s)
                if ids:
                    cross_skipped.append(f"§{name} 行里 {('、'.join(ids))} 未按「| **T-xx**」格式，未计入待办")
    sub_open.sort()
    only_in_table = [t for t in sub_open if t not in pending]
    only_in_pending = [t for t in pending if t not in sub_open]
    for t in only_in_table:
        soft.append(f"[16 待办覆盖] {t} 在 §5.x 表里有行，却没被计进 pending")
    for t in only_in_pending:
        soft.append(f"[16 待办覆盖] {t} 计进了 pending，却在 §5.1／5.2／5.3 找不到同编号的表行")
    if len(sub_open) != len(pending):
        soft.append(f"[16 待办覆盖] pending {len(pending)} 条 vs §5.x 未关闭表行 {len(sub_open)} 条 → 不一致")

    # 19) 裸编号重名
    bare_pat = re.compile(r"(?<![.\w`])([BST])(\d)(?![\d.])")
    chain_pat = re.compile(r"`?[A-Z]{2}\.[A-Z]+\d+(?:\s*[/／]\s*[A-Z]+\d+)+`?")
    range_marks = "–—~～至"
    bare_hits, seen_bare = [], set()
    for ln, line in enumerate(sec1.splitlines(), 1):
        if not line.strip().startswith("|"):
            continue
        cleaned = IDLIKE.sub("  ", chain_pat.sub("  ", line))
        for m in bare_pat.finditer(cleaned):
            around = (cleaned[m.start() - 1] if m.start() > 0 else "") + (
                cleaned[m.end()] if m.end() < len(cleaned) else ""
            )
            if any(c in range_marks for c in around):
                continue
            kind, num = m.group(1), m.group(2)
            key = (ln, m.group(0))
            if key in seen_bare:
                continue
            same = [f"{s}.{k}{num}" for (s, k), nums in series.items() if k == kind and int(num) in nums]
            if same:
                seen_bare.add(key)
                bare_hits.append(
                    f"§一 第 {ln} 行「{m.group(0)}」未带标的，同文件已有 "
                    f"{'、'.join(sorted(same))} → 引用时请写全"
                )
    for b in bare_hits[:8]:
        soft.append(f"[19 裸编号重名] {b}")
    if len(bare_hits) > 8:
        soft.append(f"[19 裸编号重名] 另有 {len(bare_hits) - 8} 处同类，见 stats.bare_numbering")

    # 17) 档位方向与类型匹配
    dir_violations, dir_skipped, dir_ranges = [], [], []
    leg_ref = {}
    for r in refs:
        if r["kind"] in ("B", "S", "T") and r["price"] is not None:
            leg_ref.setdefault((r["sid"], r["kind"], r["num"]), r)

    def eff_price(sid, kind, num, p):
        r = leg_ref.get((sid, kind, num))
        if not r:
            return p
        i = r["text"].find(f"`{sid}.{kind}{num}`")
        seg = r["text"][i:i + 40] if i >= 0 else r["text"]
        mm = re.search(r"(\d+(?:\.\d+)?)\s*[–~～至]\s*(\d+(?:\.\d+)?)", seg)
        if not mm:
            return p
        hi = max(float(mm.group(1)), float(mm.group(2)))
        if abs(hi - p) > 1e-9:
            dir_ranges.append(f"`{sid}.{kind}{num}` 区间型，按上沿 {hi:g} 判（原文 {p:g}）")
            return hi
        return p

    for sid, d in legs.items():
        c = cost.get(sid)
        b = sorted(d["B"])
        if len(b) >= 2:
            first = b[0][1]
            for num, p in b[1:]:
                if p > first + 1e-9:
                    dir_violations.append(
                        f"`{sid}.B{num}` {p:g} > 首档 `{sid}.B{b[0][0]}` {first:g}（B 档必须 ≤ 首档价）"
                    )
        if c is None:
            dir_skipped.append(f"`{sid}` 成本解析不到 → S/T 方向未判")
            continue
        if c <= 0:
            dir_skipped.append(f"`{sid}` 成本为 {c:g}（冲减口径/负值）→ S/T 方向未判")
            continue
        for num, p in d["S"]:
            pe = eff_price(sid, "S", num, p)
            if pe + 1e-9 < c:
                dir_violations.append(f"`{sid}.S{num}` {pe:g} < 成本 {c:g}（S 档必须 ≥ 成本价）")
        for num, p in d["T"]:
            pe = eff_price(sid, "T", num, p)
            if pe - 1e-9 > c:
                dir_violations.append(f"`{sid}.T{num}` {pe:g} > 成本 {c:g}（T 档必须 ≤ 成本价）")
    for v in dir_violations:
        soft.append(f"[17 档位方向] {v}")

    if lenient:
        warn.extend(soft)
    else:
        fail.extend(soft)

    n_exempt = len(re.findall(r"\|\s*\*\*豁-", sec35))
    n_legs = sum(len(d["B"]) + len(d["S"]) + len(d["T"]) for d in legs.values())
    uniq_ids = len({(r["sid"], r["kind"], r["num"]) for r in refs})
    if json_out:
        print(
            json.dumps(
                {
                    "plan_file": str(PLAN.name),
                    "strict": strict,
                    "fail": fail,
                    "warn": warn,
                    "stats": {
                        "expected_positions": len(expected_ids),
                        "positions": len(legs),
                        "legs": n_legs,
                        "pending_todos": len(pending),
                        "pending_list": pending,
                        "exemptions": n_exempt,
                        "on_book_orders": on_book,
                        "leg_ids": uniq_ids,
                        "leg_id_occurrences": len(refs),
                        "duplicate_ids": dup_ids,
                        "numbering_gaps": gap_findings,
                        "gap_check_scope": list(GAP_KINDS),
                        "gap_excluded_series": excluded_series,
                        "cross_section": {
                            "checked": cross_checked,
                            "mismatch": cross_bad,
                            "skipped": cross_skipped,
                            "trigger_col": trig_col,
                        },
                        "exemption_recon": exemption_recon,
                        "pending_coverage": {
                            "pending": len(pending),
                            "sec5_open_rows": len(sub_open),
                            "sec5_closed_rows": len(sub_closed),
                            "only_in_table": only_in_table,
                            "only_in_pending": only_in_pending,
                        },
                        "static_direction": {
                            "violations": dir_violations,
                            "skipped": dir_skipped,
                            "range_rules": dir_ranges,
                        },
                        "bare_numbering": bare_hits,
                    },
                },
                ensure_ascii=False,
                indent=1,
            )
        )
        return 1 if fail else 0

    print(f"计划总表：{PLAN.name}")
    print(
        f"配置标的 {len(expected_ids)} 只｜解析到 {len(legs)} 只带档位标的，共 {n_legs} 条档位｜编号 {uniq_ids} 个｜"
        f"豁免表在册 {n_exempt} 条｜在架委托单 {on_book} 张｜未完成待办 {len(pending)} 条"
    )
    if verbose:
        for sid in sorted(legs):
            d = legs[sid]
            parts = [f"{k}:" + "／".join(f"{p:g}" for _, p in d[k]) for k in ("B", "S", "T") if d[k]]
            print(f"  `{sid}` {expected_ids.get(sid, '')}  " + "  ".join(parts))
        print("  待办：" + "、".join(pending))
        print(
            "  编号："
            + "、".join(f"{s}.{k}{n}" for s, k, n in sorted({(r["sid"], r["kind"], r["num"]) for r in refs}))
        )
        print("  跳号：" + ("无" if not gap_findings else "；".join(gap_findings)))
        print(
            "  跨章节比对："
            + f"{cross_checked} 处"
            + ("，全部一致" if not cross_bad else f"，不一致 {len(cross_bad)} 处")
        )
        for s in cross_skipped:
            print("    跳过：" + s)
        print(
            "  豁免对账："
            + "；".join(
                f"{e['exemption']}({e['sid']}) 新值 {e['new_value_wan']} 万 vs §一 "
                f"{e['sec1_total_wan']} 万 → {e['status']}"
                for e in exemption_recon
            )
        )
        print(
            f"  待办覆盖：§5.x 未关闭 {len(sub_open)}／pending {len(pending)}／已关闭留档 {len(sub_closed)}"
        )
        for s in dir_skipped:
            print("  未判方向：" + s)
    print("— 检查结果 —")
    for w in warn:
        print("WARN:", w)
    if fail:
        for f in fail:
            print("FAIL:", f)
        print(f"共 {len(fail)} 项 FAIL —— 改表后必须清零")
        return 1
    tail = "" if lenient else "（扩展检查已按 FAIL 计；加 --lenient 可只报不拦）"
    print(
        f"PASS：{len(expected_ids)} 只全入表 / 无重复行 / 档位方向正确 / "
        "豁免各有失效条件 / 授权金额未超限 / 无已清仓标的混入主表 / "
        "编号唯一无跳号 / 跨章节同价 / 豁免与授权总额对账 / 待办双向覆盖" + tail
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
