#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""复盘数据预处理主引擎（统一数据底座）

功能：
    步 1 计划总表档位解析 / 步 2 账本快照合并与反算 / 步 3 行情取数 /
    步 4 指数与商品外盘 / 步 5 高频跟踪台 / 步 6 除息核对 / 步 7 算距离 /
    步 8 可选两季均价 L3 核对 / 步 9 时间出口与过期裁决 / 步 10 冲突与计划提取 /
    步 11 待办抽取

用法：
    python 工具/取数/daily_prep.py --date 20261214 --offline        # 只用本地快照，不联网
    python 工具/取数/daily_prep.py --date 20261214                  # 腾讯取行情 + 新浪交叉
    python 工具/取数/daily_prep.py --date 20261214 --no-cross       # 跳过新浪交叉（快）
    python 工具/取数/daily_prep.py --date 20261214 --check-plan     # 只解析计划，不取行情
    python 工具/取数/daily_prep.py --date 20261214 --plan <副本>    # 指定计划文件（测试用）
    python 工具/取数/daily_prep.py --date 20261214 --stage 1|2      # 分阶段打印，不落盘

产出：
    数据快照/<YYYYMMDD>/复盘数据包.json   机器读
    数据快照/<YYYYMMDD>/复盘速览.md       人读
    数据快照/<YYYYMMDD>/复盘核心摘要.md   精简摘要（供主会话研判）
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent.parent
for p in (ROOT / "工具", ROOT / "工具" / "取数"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import config_loader        # noqa: E402
import plan_lint            # noqa: E402  档位解析的唯一地基
import trading_calendar     # noqa: E402  交易日历
import daily_prep_ext       # noqa: E402  扩展步骤与核心摘要

PLAN = ROOT / "复盘与计划" / "止盈止损计划" / "当前生效计划_总表.md"
POOL = ROOT / "复盘与计划" / "候选池跟踪清单.md"
SNAP_ROOT = ROOT / "数据快照"
PLAN_LINT = ROOT / "工具" / "plan_lint.py"

KIND_CN = {"B": "买入", "S": "卖出", "T": "止损/保护"}
FMT_PRICE = "{:g}"


# ---------------- 通用小工具 ----------------
def read(p):
    return Path(p).read_text(encoding="utf-8")


def cells_of(line):
    """按 | 切表格行 → [(起始偏移, 单元格文本)]，用于判断某档位落在哪一格"""
    out, pos = [], 0
    for seg in line.split("|"):
        out.append((pos, seg))
        pos += len(seg) + 1
    return out


def cell_at(line, idx):
    hit = ""
    for start, seg in cells_of(line):
        if start <= idx:
            hit = seg
        else:
            break
    return hit


def num(s):
    return float(s.replace(",", "").replace("−", "-").replace("–", "-"))


def ymd(s):
    s = str(s).replace("-", "")
    return date(int(s[:4]), int(s[4:6]), int(s[6:]))


# ---------------- 步 1：解析计划总表 ----------------
def parse_plan(plan_path, warnings):
    """→ (positions, meta)

    价格与编号一律来自 plan_lint.parse_positions；完全以 §1.0 对照表解析结果为准。
    """
    text = read(plan_path)
    sec1 = plan_lint.section(text, "## 一、", "## 二、")
    if not sec1:
        raise SystemExit("FAIL: §一 主表取不到（章节标题可能改了）——没有档位无法算距离，直接退出")

    legs, _rows = plan_lint.parse_positions(sec1)
    warnings.append(
        "步 1 解析口径：档位编号与价格直接调用 plan_lint.parse_positions（未重写正则）；"
        "本脚本只补股数与持仓数量。"
    )

    # 完全从 §1.0 编号对照表解析（支持两列并排或单列，使用 lookahead 避免漏掉右列）
    sec10 = plan_lint.section(sec1, "### 1.0", "### 1.1") or sec1
    idmap = {}
    for line in sec10.splitlines():
        for m in re.finditer(r"\|\s*`([A-Z]{2})`\s*\|\s*([^|]+?)\s*(?=\|)", line):
            sid, cell = m.group(1), m.group(2).strip()
            cm = re.search(r"(\d{6})", cell)
            idmap[sid] = (cell, cm.group(1) if cm else None)

    if not idmap:
        raise SystemExit("FAIL: §1.0 标的编号对照表为空，无法解析持仓标的")

    # 每条档位的股数 / 份额（parse_positions 不返回，单独补）
    leg_occ = {}
    for ln, line in enumerate(sec1.splitlines(), 1):
        if not line.strip().startswith("|"):
            continue
        for m in plan_lint.ID_PAT.finditer(line):
            sid, kind, k = m.group(1), m.group(2), int(m.group(3))
            tail = line[m.end():m.end() + 60]
            cell = cell_at(line, m.start())
            tp = plan_lint.NUM_PAT.search(tail)
            qm = re.search(r"([\d,]+)\s*(股|份)", tail)
            rec = {
                "tail_price": float(tp.group(1)) if tp else None,
                "price_gap": tp.start() if tp else 99,
                "used": bool(re.search(r"已用|不可回溯", tail[:60])),
                "qty": None,
                "unit": None,
                "qty_note": None,
                "line": ln,
            }
            if qm:
                rec["qty"], rec["unit"] = int(qm.group(1).replace(",", "")), qm.group(2)
            else:
                am = re.search(r"各(?:卖|买)\s*([\d,]+)\s*(股|份)", cell)
                if am:
                    rec["qty"], rec["unit"] = int(am.group(1).replace(",", "")), am.group(2)
                    rec["qty_note"] = f"同一格内共用「{am.group(0)}」"
            leg_occ.setdefault((sid, kind, k), []).append(rec)

    # 持仓数量 / 单位成本（§一「持仓 / 成本」列）
    HOLD = re.compile(r"([\d,]+)\s*(?:股|份)\s*[/／]\s*(?:账面\s*)?([−-])?([\d.]+)")
    lines = sec1.splitlines()
    hold, main_row = {}, {}
    for sid in idmap:
        for ln, line in enumerate(lines, 1):
            if not line.strip().startswith("|") or f"`{sid}`" not in line:
                continue
            hm = HOLD.search(line)
            if hm:
                cost = float(hm.group(3)) * (-1 if hm.group(2) else 1)
                tail = line[hm.end():hm.end() + 40]
                pm = re.match(r"\s*（([^）]*)）", tail)
                hold[sid] = {
                    "qty": int(hm.group(1).replace(",", "")),
                    "cost": cost,
                    "cost_note": pm.group(1) if pm else None,
                    "line": ln,
                }
                main_row[sid] = line
                break
        else:
            main_row[sid] = next(
                (l for l in lines if l.strip().startswith("|") and f"`{sid}`" in l), ""
            )
            warnings.append(
                f"`{sid}` {idmap[sid][0]} 在 §一 找不到「N 股 / 成本」写法 → 持仓数量与成本置 null（需人工核对）"
            )

    # 组装各持仓
    positions, n_legs = [], 0
    for sid in idmap:
        name_cell, code = idmap[sid]
        d = legs.get(sid, {"B": [], "S": [], "T": []})
        out_legs = []
        for kind in ("B", "S", "T"):
            by_key = {}
            for k, price in d[kind]:
                by_key.setdefault(k, []).append(price)
            for k, prices in by_key.items():
                key = f"{sid}.{kind}{k}"
                occ = leg_occ.get((sid, kind, k), [])
                good_occ = [o for o in occ if (o.get("price_gap") or 99) <= 6]
                chosen_occ = good_occ[0] if good_occ else (occ[0] if occ else {})
                keep, meta = prices[0], chosen_occ
                if len(prices) > 1 or len(occ) > 1:
                    want = chosen_occ.get("tail_price") if chosen_occ else None
                    if want in prices:
                        keep = want
                        meta = chosen_occ
                    dropped = [f"{p:g}" for p in prices if p != keep]
                    if dropped:
                        warnings.append(
                            f"`{key}` 在 §一 出现 {max(len(prices), len(occ))} 次（原始取价 {[f'{p:g}' for p in prices]}）→ "
                            f"优先定义处保留 {keep:g}，丢弃 {'、'.join(dropped)}"
                        )
                out_legs.append(
                    {
                        "leg": key,
                        "type": kind,
                        "price": keep,
                        "qty": meta.get("qty"),
                        "unit": meta.get("unit"),
                        "qty_note": meta.get("qty_note"),
                        "price_gap": meta.get("price_gap"),
                        "used": bool(meta.get("used")),
                        "suspect": bool((meta.get("price_gap") or 0) > 6),
                        "plan_line": meta.get("line"),
                    }
                )
                if meta.get("price_gap", 99) > 6:
                    warnings.append(
                        f"`{key}` 疑似解析异常：取到的价格 {keep:g} 距编号 "
                        f"{meta.get('price_gap')} 个字符（正常 ≤6），可能是吞了相邻档位的数字 "
                        f"→ 请人工核对 §一 第 {meta.get('line')} 行"
                    )
                n_legs += 1
        h = hold.get(sid, {})
        row_txt = main_row.get(sid, "")
        positions.append(
            {
                "id": sid,
                "name": name_cell,
                "code": code,
                "qty": h.get("qty"),
                "cost": h.get("cost"),
                "cost_note": h.get("cost_note"),
                "legs": out_legs,
                "legs_note": (
                    "§一 原文该行无任何 B/S/T 档位（零档位属预期，非解析失败）：" + _no_leg_hint(row_txt)
                )
                if not out_legs
                else None,
            }
        )

    meta = {
        "plan_file": str(plan_path.relative_to(ROOT)) if plan_path.is_relative_to(ROOT) else str(plan_path),
        "n_positions": len(positions),
        "n_legs": n_legs,
        "plan_ids": list(idmap),
    }

    seen = {(p["id"], l["type"], int(l["leg"][-1])) for p in positions for l in p["legs"]}
    other_ids = 0
    for ln, line in enumerate(sec1.splitlines(), 1):
        for m in plan_lint.ID_PAT.finditer(line):
            if m.group(2) not in ("B", "S", "T"):
                other_ids += 1
                continue
            key = (m.group(1), m.group(2), int(m.group(3)))
            if key not in seen:
                warnings.append(
                    f"§一 第 {ln} 行 `{m.group(0)}` 解析到了编号但没取到价格 → 已跳过（需人工核对该行格式）"
                )
    if other_ids:
        warnings.append(
            f"§一 另有 {other_ids} 处非档位编号（A 观察档／R 提醒线／X 处置／TM 时间检查点）"
            "按设计不计入距离与触发，已跳过——它们的状态看总表原文，不由本脚本判定"
        )

    miss_qty = [l["leg"] for p in positions for l in p["legs"] if l["qty"] is None]
    if miss_qty:
        warnings.append(
            f"{len(miss_qty)} 条档位原文只给价格、未写股数（价格已解析，非解析失败）：" + "、".join(miss_qty)
        )
    no_leg = [f'{p["id"]} {p["name"]}' for p in positions if not p["legs"]]
    if no_leg:
        warnings.append("零 B/S/T 档位标的（原文即无档位，属预期）：" + "、".join(no_leg))
    return positions, meta


def _no_leg_hint(row_txt):
    for kw in ("无任何价格档位", "无价格档位", "无卖出线", "持有不动", "不设止损"):
        if kw in row_txt:
            return f"含「{kw}」"
    return "该行未见档位编号"


# ---------------- 步 3：行情 ----------------
def load_quotes(d, codes, args, warnings):
    """→ ({code: {price, prev_close, name, ts, is_close, ...}}, 来源说明)"""
    if args.check_plan:
        warnings.append("--check-plan：未取行情，价格与距离全部为 null（只做计划解析）")
        return {}, {"quote": None}

    if args.offline:
        day_dir = SNAP_ROOT / d.strftime("%Y%m%d")
        files = sorted(day_dir.glob("quotes_*.json")) if day_dir.exists() else []
        if not files:
            warnings.append(
                f"WARN: 数据快照/{d.strftime('%Y%m%d')}/ 下没有 quotes_*.json → "
                "价格全部 null（--offline 只认本地快照，可去掉 --offline 联网取）"
            )
            return {}, {"quote": None}
        best = {}
        for f in files:
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
            except Exception as e:
                warnings.append(f"快照 {f.name} 读不动（{type(e).__name__}）→ 跳过")
                continue
            rank = (1 if j.get("is_close") else 0, str(j.get("data_ts") or j.get("fetched_at") or ""))
            for c, v in (j.get("quotes") or {}).items():
                if c not in codes or not isinstance(v, dict) or v.get("err") or not v.get("price"):
                    continue
                if c not in best or rank > best[c][0]:
                    best[c] = (
                        rank,
                        dict(
                            v,
                            _file=f.name,
                            _is_close=bool(j.get("is_close")),
                            _ts=j.get("data_ts"),
                            _fetched=j.get("fetched_at"),
                        ),
                    )
        got = {c: v[1] for c, v in best.items()}
        latest_f = files[-1]
        latest_j = json.loads(latest_f.read_text(encoding="utf-8"))
        book_fp = daily_prep_ext.BOOK_DIR / f"账本快照_{d.strftime('%Y%m%d')}.json"
        if book_fp.exists():
            bk = json.loads(book_fp.read_text(encoding="utf-8"))
            fb_codes = []
            for acc_v in (bk.get("accounts") or {}).values():
                for h in acc_v.get("holdings") or []:
                    nc = norm(h.get("code"))
                    if nc in codes and h.get("price") is not None:
                        existing = got.get(nc)
                        if (existing is None) or (not existing.get("_is_close")):
                            got[nc] = {
                                "price": float(h["price"]),
                                "prev_close": existing.get("prev_close") if existing else None,
                                "name": h.get("name"),
                                "_file": f"账本快照_{d.strftime('%Y%m%d')}.json（离线收盘回退）",
                                "_is_close": True,
                                "_ts": latest_j.get("data_ts") or f"{d.strftime('%Y%m%d')}150000",
                                "_fetched": bk.get("capturedAt"),
                            }
                            if h["code"] not in fb_codes:
                                fb_codes.append(h["code"])
            if fb_codes:
                warnings.append(
                    f"步 3 离线回退：{len(fb_codes)} 只持仓（{'、'.join(fb_codes)}）从收盘账本快照补齐正式收盘价"
                )
        miss = [c for c in codes if c not in got]
        if miss:
            warnings.append(f"--offline 快照里缺 {len(miss)} 个代码的报价：{'、'.join(miss)} → 这些标的距离为 null")
        return got, {
            "quote": f"本地快照 数据快照/{d.strftime('%Y%m%d')}/{latest_f.name}（未联网）",
            "quote_file": f"数据快照/{d.strftime('%Y%m%d')}/{latest_f.name}",
            "quote_ts": latest_j.get("data_ts"),
        }

    try:
        import fetch
    except Exception as e:
        warnings.append(f"fetch.py 导入失败（{type(e).__name__}: {e}）→ 退回本地快照")
        args.offline = True
        return load_quotes(d, codes, args, warnings)

    try:
        tx = fetch.tencent_quote(codes)
    except Exception as e:
        warnings.append(f"腾讯行情取数失败（{type(e).__name__}: {str(e)[:80]}）→ 退回本地快照")
        args.offline = True
        return load_quotes(d, codes, args, warnings)
    got = {c: v for c, v in tx.items() if isinstance(v, dict) and v.get("price") and not v.get("err")}
    for c, v in tx.items():
        if c not in got:
            warnings.append(f"腾讯报价异常 {c}：{v.get('err') if isinstance(v, dict) else v}")

    if not args.no_cross:
        try:
            sx = fetch.sina_quote(codes)
            n_bad = 0
            for c in got:
                p2 = (sx.get(c) or {}).get("price")
                p1 = got[c]["price"]
                if not p2:
                    continue
                diff = abs(p1 / p2 - 1) * 100
                got[c]["cross_pct"] = round(diff, 3)
                if diff > 0.5:
                    n_bad += 1
                    warnings.append(
                        f"WARN 交叉校验不一致 {c}：腾讯 {p1:g} vs 新浪 {p2:g}（差 {diff:.2f}% >0.5%，"
                        "不得静默取其一，需人工定源）"
                    )
            if not n_bad:
                warnings.append(f"腾讯／新浪交叉校验 {len(got)} 只全部一致（差 ≤0.5%）")
        except Exception as e:
            warnings.append(f"新浪交叉校验失败（{type(e).__name__}: {str(e)[:60]}）→ 本轮单源，标 WARN: 未交叉校验")

    day_dir = SNAP_ROOT / d.strftime("%Y%m%d")
    day_dir.mkdir(parents=True, exist_ok=True)
    ts_list = [str(v.get("ts") or "") for v in got.values() if v.get("ts")]
    data_ts = max(ts_list) if ts_list else datetime.now().strftime("%Y%m%d%H%M%S")
    is_cl = len(data_ts) >= 12 and int(data_ts[8:12]) >= 1500
    qfp = day_dir / f"quotes_{datetime.now().strftime('%H%M%S')}.json"
    qfp.write_text(
        json.dumps(
            {
                "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "data_ts": data_ts,
                "is_close": is_cl,
                "count": len(got),
                "quotes": got,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    for v in got.values():
        v["_file"] = qfp.name
        v["_is_close"] = is_cl
        v["_ts"] = data_ts
    return got, {
        "quote": "qt.gtimg.cn（腾讯）" + ("＋新浪交叉" if not args.no_cross else ""),
        "quote_file": str(qfp.relative_to(ROOT)),
        "quote_ts": data_ts,
    }


def price_date_of(quote, d):
    ts = str(quote.get("_ts") or quote.get("ts") or "")
    if len(ts) >= 8 and ts[:8].isdigit():
        return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
    return d.isoformat()


def price_kind_of(quote):
    if not quote:
        return None
    if quote.get("_is_close"):
        return "收盘价"
    ts = str(quote.get("_ts") or quote.get("ts") or "")
    if len(ts) >= 12:
        return f"盘中（{ts[8:10]}:{ts[10:12]}，非收盘价）"
    return "时点不明（非收盘价）"


# ---------------- 步 7：算距离 ----------------
def distance_pct(price, leg):
    """口径：distance_pct = (档位价 − 现价) ÷ 现价 × 100，保留 2 位。"""
    if not price or not leg:
        return None
    return round((leg - price) / price * 100, 2)


def is_hit(price, leg):
    if price is None or not leg.get("price"):
        return None
    if leg["type"] == "B":
        return price <= leg["price"]
    return price >= leg["price"] if leg["type"] == "S" else price <= leg["price"]


def annotate_positions(positions, quotes, d, warnings):
    n_no_price = 0
    for p in positions:
        q = quotes.get(norm(p["code"])) if p["code"] else None
        price = q.get("price") if q else None
        p["price"] = price
        p["price_date"] = price_date_of(q, d) if q else None
        p["price_kind"] = price_kind_of(q)
        p["price_src"] = q.get("_file") if q and q.get("_file") else (q.get("name") and "腾讯实时")
        p["is_close"] = q.get("_is_close") if q else None
        if price is None:
            n_no_price += 1
        for leg in p["legs"]:
            if leg.get("suspect"):
                leg["distance_pct"] = None
                leg["hit"] = None
                leg["status"] = "解析待核（不给数）"
                continue
            leg["distance_pct"] = distance_pct(price, leg["price"])
            hit = is_hit(price, leg)
            leg["hit"] = hit
            leg["status"] = None if hit is None else ("已到价" if hit else "未到价")
        todo = [l for l in p["legs"] if l.get("hit") is False and l["distance_pct"] is not None]
        p["next_leg"] = min(todo, key=lambda l: abs(l["distance_pct"])) if todo else None
        p["next_legs"] = [
            l for l in p["legs"]
            if l.get("hit") is False and not l.get("used")
            and l["distance_pct"] is not None and not l.get("suspect")
        ]
        p["next_leg_note"] = (
            "全部档位均已到价" if (p["legs"] and not p["next_leg"])
            else (None if p["legs"] else "零档位")
        )
    if n_no_price:
        warnings.append(f"{n_no_price} 只持仓取不到现价 → 其距离为 null（不是 0）")
    return positions


def norm(code):
    if not code:
        return code
    c = str(code).strip().lower()
    if re.match(r"^(sh|sz|bj)\d{6}$", c):
        return c
    if re.match(r"^\d{6}$", c):
        return ("sh" if (c[0] in "65" or c[:2] == "68") else "sz") + c
    return c


# ---------------- 候选池 ----------------
def parse_candidates(pool_path, warnings):
    if not pool_path.exists():
        warnings.append(f"候选池清单不存在：{pool_path} → candidates 置 null")
        return None
    sec = plan_lint.section(read(pool_path), "## 〇、", "## 〇之二、")
    if not sec:
        warnings.append("候选池 §〇 全池状态表取不到（标题可能改了）→ candidates 置 null")
        return None

    out = []
    for line in sec.splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("|:") or s.startswith("| #"):
            continue
        c = [x.strip() for x in s.strip("|").split("|")]
        if len(c) < 5:
            continue
        row_id = re.sub(r"[*`]", "", c[0])
        tm = re.search(r"([^\s\d（(]+)\s*(\d{6})(?!\d)", c[1].replace("*", "")) or \
             re.search(r"(?<!\d)(\d{6})(?!\d)\s*([^\s\d（(]+)", c[1].replace("*", ""))
        if not tm:
            warnings.append(f"候选池「{c[0]}」行取不到代码／名称 → 跳过（该行原文：{c[1][:20]}）")
            continue
        if re.match(r"^\d+$", tm.group(1)):
            code, name = tm.group(1), tm.group(2)
        else:
            name, code = tm.group(1), tm.group(2)
        lm = re.search(r"([\d.]+)\s*（\s*(\d{2}-\d{2})", c[3])
        rec = {
            "row": row_id,
            "code": code,
            "name": name.replace("\\", ""),
            "status": re.sub(r"[*`]", "", c[2])[:40],
            "list_price": float(lm.group(1)) if lm else None,
            "list_date": lm.group(2) if lm else None,
            "trigger_text": re.sub(r"[*`]", "", c[4]),
            "first_leg": None,
            "first_leg_kind": None,
            "first_leg_source": None,
            "first_leg_status": None,
            "gate_effective": None,
            "gate_note": None,
            "ref_lines": [],
            "doc_pct": None,
            "distance_pct": None,
            "price": None,
            "price_date": None,
        }
        leg, kind, src, st, hit = _pick_first_leg(rec, lm and float(lm.group(1)))
        rec["first_leg"], rec["first_leg_kind"] = leg, kind
        rec["first_leg_source"], rec["first_leg_status"] = src, st
        rec["doc_pct"] = hit
        if leg is not None:
            near = _near_ref(rec["trigger_text"], leg)
            is_ref = any(k in kind for k in REF_KINDS) or bool(near)
            if is_ref:
                rec["ref_lines"] = [
                    {
                        "price": leg,
                        "kind": kind,
                        "source": src,
                        "why": ("档位类型即非买入线" if any(k in kind for k in REF_KINDS) else f"紧邻原文含「{near}」"),
                    }
                ]
                rec["first_leg"] = None
                rec["first_leg_kind"] = f"无买入首档（参考线 {leg:g}）"
                rec["first_leg_status"] = "ref_only"
                rec["gate_effective"] = False
                rec["gate_note"] = f"参考线 {leg:g} 非买入线，已从首档剔除"
        if leg is not None and rec["first_leg"] is not None:
            off = [k for k in GATE_OFF if k in rec["trigger_text"] or k in rec["status"]]
            rec["gate_effective"] = not off
            rec["gate_note"] = ("原文标记该线当前不生效：" + "、".join(off)) if off else None
        out.append(rec)
    return out


NON_PRICE = re.compile(r"亿|PB|转债|破净|毛利率|净资产|权益|亿股|pct|倍")
EXPECTED_NULL = ["已清仓", "跟踪终止", "无价格触发", "无主动触发", "无独立档位", "四条件", "PB", "破净", "转债"]
GATE_OFF = ["未授权", "暂不设", "档暂停", "无挂单价", "已撤", "作废", "失效", "跟踪终止", "已清仓",
            "停止每日价格判定", "仅存档", "仅参考"]
REF_KINDS = ("暂停", "证伪", "重估", "收复", "回本")
REF_NEAR = re.compile(r"无挂单价|档暂停|已撤案|已作废|已注销")


def _near_ref(trig, v):
    for s in (f"{v:g}", f"{v:.2f}", f"{v:.1f}"):
        for m in re.finditer(re.escape(s), trig):
            hit = REF_NEAR.search(trig[max(0, m.start() - 10):m.end() + 10])
            if hit:
                return hit.group(0)
    return None


def _pick_first_leg(rec, list_price):
    trig = rec["trigger_text"]
    price = list_price
    doc_pcts = [abs(float(x)) for x in re.findall(r"[+＋−-]?(\d+\.\d+)\s*%", trig)]

    def ok(v):
        if not v:
            return False
        if not doc_pcts or not price:
            return None
        for p in doc_pcts:
            for got in (abs((price / v - 1) * 100), abs((v / price - 1) * 100)):
                if abs(got - p) <= 0.06:
                    return True
        return False

    cands = []
    for m in re.finditer(r"[≤<]\s*(\d+(?:\.\d+)?)", trig):
        ctx = trig[max(0, m.start() - 8):m.end() + 6]
        if NON_PRICE.search(ctx):
            continue
        cands.append((float(m.group(1)), "≤ 值", m.group(0)))
    if not cands:
        for m in re.finditer(r"(买回|加仓带|射程|观察带|带)\s*格?\s*[^\d]{0,4}(\d+(?:\.\d+)?)\s*[–—-]\s*(\d+(?:\.\d+)?)", trig):
            cands.append((float(m.group(2)), f"{m.group(1)}区间下界", m.group(0)))
            cands.append((float(m.group(3)), f"{m.group(1)}区间上界", m.group(0)))
    if not cands:
        for m in re.finditer(r"距\s*(\d+(?:\.\d+)?)", trig):
            cands.append((float(m.group(1)), "「距 X」", m.group(0)))
    if not cands:
        for m in re.finditer(r"(重估区|收复|回本|暂停线|证伪线|档暂停)\D{0,6}(\d+(?:\.\d+)?)", trig):
            cands.append((float(m.group(2)), f"{m.group(1)}价", m.group(0)))

    validated = [c for c in cands if ok(c[0]) is True]
    if validated:
        v, kind, src = validated[0]
        return v, kind, f"原文「{src}」，且复现了该行手写百分比（自校准通过）", "ok", _doc_hit(v, price, doc_pcts)
    if cands and not doc_pcts:
        v, kind, src = cands[0]
        return v, kind, f"原文「{src}」（该行无可校验百分比，按规则取第一个）", "ok", None

    NARRATIVE = re.compile(r"复牌|累计|原记|上次|发行价|对价|摊薄")
    if doc_pcts and price:
        for m in re.finditer(r"(?<![\d.])(\d+(?:\.\d+)?)(?![\d.%])", trig):
            if trig[m.end():m.end() + 1] == "→":
                continue
            ctx = trig[max(0, m.start() - 12):m.end() + 12]
            if NARRATIVE.search(ctx):
                continue
            v = float(m.group(1))
            if ok(v) is True:
                kw = next((k for k in ("回本", "收复", "重估", "暂停", "证伪", "跌破")
                           if k in trig[max(0, m.start() - 20):m.end() + 20]), None)
                label = {"暂停": "暂停档", "回本": "回本线", "证伪": "证伪线",
                         "重估": "重估线", "收复": "收复线", "跌破": "跌破线"}.get(kw, kw)
                kind = f"{label}（自校准）" if kw else "全文数字自校准"
                return v, kind, f"原文「{m.group(0)}」复现了该行手写百分比", "ok", _doc_hit(v, price, doc_pcts)
    for kw in EXPECTED_NULL:
        if kw in rec["status"] or kw in trig:
            return None, "无单一价格线（原文为条件式／指标闸门）", f"命中「{kw}」", "no_price_text", None
    if cands:
        return None, "疑似解析失败", f"原文有价位线索但没能唯一定位：「{trig[:60]}」", "unparsed", None
    return None, "源文本无可执行价位", "该行既无 ≤／区间／距，也无可校验百分比", "no_price_text", None


def _doc_hit(v, price, doc_pcts):
    if not (doc_pcts and price and v):
        return None
    for p in doc_pcts:
        a = abs((price / v - 1) * 100)
        b = abs((v / price - 1) * 100)
        if abs(a - p) <= 0.06:
            return {"pct": p, "basis": "现价/档位−1"}
        if abs(b - p) <= 0.06:
            return {"pct": p, "basis": "档位/现价−1"}
    return None


def annotate_candidates(cands, quotes, d, warnings):
    if not cands:
        return cands
    unparsed = []
    for c in cands:
        q = quotes.get(norm(c["code"]))
        c["price"] = q.get("price") if q else None
        c["price_date"] = price_date_of(q, d) if q else None
        c["price_kind"] = price_kind_of(q)
        c["distance_pct"] = distance_pct(c["price"], c["first_leg"])
        c["in_range_10pct"] = (abs(c["distance_pct"]) <= 10) if c["distance_pct"] is not None else None
        for r in c["ref_lines"]:
            r["distance_pct"] = distance_pct(c["price"], r["price"])
        if c["first_leg_status"] == "unparsed":
            unparsed.append(c)
    for c in unparsed:
        warnings.append(
            f'候选 {c["row"]} {c["name"]} 首档价格未解析到（疑似解析失败）→ distance_pct 为 null；'
            f'{c["first_leg_source"]}'
        )
    refs = [
        f'{c["row"]} {c["ref_lines"][0]["price"]:g}（{c["ref_lines"][0]["kind"]}）'
        for c in cands if c["ref_lines"]
    ]
    if refs:
        warnings.append(
            f"{len(refs)} 只候选的价线属于「暂停／证伪／重估／回本」类，"
            "已从首档剔除、改列 ref_lines（不计射程）：" + "、".join(refs)
        )
    no_leg = [c["row"] for c in cands if c["first_leg"] is None and not c["ref_lines"]]
    if no_leg:
        warnings.append(
            f"{len(no_leg)} 只候选源文本即无买入价位（条件式／指标闸门／已清仓），属预期：" + "、".join(no_leg)
        )
    off = [
        f'{c["row"]}（{c["gate_note"]}）'
        for c in cands if c["first_leg"] is not None and c["gate_effective"] is False
    ]
    if off:
        warnings.append(f"{len(off)} 只候选的首档价位当前不生效，只作距离参考：" + "；".join(off))
    miss = [c["row"] for c in cands if c["price"] is None]
    if miss:
        warnings.append(f"{len(miss)} 只候选取不到现价 → 距离 null：{'、'.join(miss)}")
    return cands


# ---------------- 打印 ----------------
def stage1_report(positions, meta):
    print("=== 步 1：档位解析 ===")
    print(f"计划文件：{meta['plan_file']}")
    print(f"标的 {meta['n_positions']} 只｜档位 {meta['n_legs']} 条｜编号：{'、'.join(meta['plan_ids'])}")
    print()
    for p in positions:
        hold = f'{p["qty"]:,} 股' if p["qty"] else "持仓数量未取到"
        if p["qty"] and p["cost"] is not None:
            note = f'（{p["cost_note"]}）' if p["cost_note"] else ""
            hold = f'{p["qty"]:,} 股 / 成本 {p["cost"]:g}{note}'
        print(f'[{p["id"]}] {p["name"]}  {hold}')
        if not p["legs"]:
            print(f'    —— 零档位：{p["legs_note"]}')
            continue
        for l in p["legs"]:
            q = f'{l["qty"]:,} {l["unit"]}' if l["qty"] else "股数原文未写"
            extra = f'  ← {l["qty_note"]}' if l["qty_note"] else ""
            print(f'    {l["leg"]:8s} {KIND_CN[l["type"]]:6s} {FMT_PRICE.format(l["price"]):>8s}  {q}{extra}')
    print()


def _g(v, sign=""):
    if v is None:
        return "—"
    return f"{v:{sign}g}" if not sign else f"{v:{sign}.2f}"


def _legcell(l):
    k = l["leg"].split(".")[1]
    if l["distance_pct"] is None:
        return f'{k}={l["price"]:g}(—)'
    tag = "/已用" if l.get("used") else ("/已到" if l["hit"] else "")
    return f'{k}={l["price"]:g}({l["distance_pct"]:+.2f}%{tag})'


def stage2_report(positions, cands):
    print("=== 步 7：距离（(档位价 − 现价) ÷ 现价，保留 2 位 · 正＝档位在上方）===")
    print("口径：买入档（档位在下方）负值＝已跌到档位下方（到价）｜卖出·止损档（档位在上方）负值＝仍在档位下方（未触发）")
    print()
    print(f'{"编号":6s}{"标的":16s}{"现价":>9s}{"下一档":>10s}{"距离%":>9s}   全部档位')
    for p in positions:
        px = _g(p["price"])
        nm = p["name"][:14]
        if not p["legs"]:
            print(f'{p["id"]:6s}{nm:16s}{px:>9s}{"（零档位）":>10s}{"—":>9s}   ——')
            continue
        nx = p["next_leg"]
        legs_txt = "  ".join(_legcell(l) for l in p["legs"])
        nxt = nx["leg"] if nx else "全部到价"
        ndp = f'{nx["distance_pct"]:+.2f}' if nx else "—"
        print(f'{p["id"]:6s}{nm:16s}{px:>9s}{nxt:>10s}{ndp:>9s}   {legs_txt}')
    print()
    print("=== 候选射程（现价 vs 首档）===")
    print(f'{"行":6s}{"标的":16s}{"现价":>9s}{"首档":>9s}{"距离%":>9s}{"≤10%":>6s}{"清单手写":>10s}  首档取法')
    for c in (cands or []):
        nm = c["name"][:14]
        px = _g(c["price"])
        fl = _g(c["first_leg"])
        dp = f'{c["distance_pct"]:+.2f}' if c["distance_pct"] is not None else "—"
        rng = {True: "是", False: "否", None: "—"}[c["in_range_10pct"]]
        doc = f'{c["doc_pct"]["pct"]:.2f}%' if c["doc_pct"] else "—"
        print(f'{c["row"]:6s}{nm:16s}{px:>9s}{fl:>9s}{dp:>9s}{rng:>6s}{doc:>10s}  {c["first_leg_kind"] or "—"}')
    print()


# ---------------- 步 11：待办抽取 ----------------
def load_todos(plan_path, warnings):
    import os
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    try:
        r = subprocess.run(
            [sys.executable, str(PLAN_LINT), "--json", str(plan_path)],
            capture_output=True,
            env=env,
            timeout=180,
        )
        j = json.loads(r.stdout.decode("utf-8", "replace"))
    except Exception as e:
        warnings.append(f"调 plan_lint --json 失败（{type(e).__name__}: {str(e)[:80]}）→ todos 全部为 null")
        return {
            "pending_count": None,
            "items": None,
            "source": None,
            "plan_lint_fail": None,
            "plan_lint_warn": None,
            "on_book_orders": None,
        }
    st = j.get("stats") or {}
    if j.get("fail"):
        warnings.append("plan_lint 报 FAIL（" + "；".join(j["fail"]) + "）→ 先修表，本数据包的档位解析结果可能已失真")
    return {
        "pending_count": st.get("pending_todos"),
        "items": st.get("pending_list"),
        "source": "plan_lint.py --json 的 stats.pending_list（本脚本未重写正则）",
        "on_book_orders": st.get("on_book_orders"),
        "plan_lint_fail": j.get("fail"),
        "plan_lint_warn": j.get("warn"),
    }


# ---------------- 步 8：按需两季均价（L3 判据） ----------------
def load_l3_kline(d, alert_cfg, args, warnings):
    """按 hf_monitor.l3_alerts 配置拉取商品日K → [(date, close)]"""
    sym = str(alert_cfg.get("symbol") or "AL0").strip()
    label = str(alert_cfg.get("name") or sym)
    url = (
        "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/"
        f"var%20_{sym}=/InnerFuturesNewService.getDailyKLine?symbol={sym}"
    )
    prefix = f"kline_{sym.lower()}_"
    day_dir = SNAP_ROOT / d.strftime("%Y%m%d")

    if args.offline:
        files = sorted(day_dir.glob(f"{prefix}*.json")) if day_dir.exists() else []
        if not files and sym.upper() == "AL0":
            files = sorted(day_dir.glob("al_kline_*.json")) if day_dir.exists() else []
        reused = False
        if not files:
            files = sorted(SNAP_ROOT.glob(f"*/{prefix}*.json"))
            if not files and sym.upper() == "AL0":
                files = sorted(SNAP_ROOT.glob("*/al_kline_*.json"))
            reused = bool(files)
        if not files:
            warnings.append(f"步 8 {label}两季均价：--offline 且无本地日K快照 → two_quarter_avg 为 null")
            return [], {}
        f = files[-1]
        try:
            j = json.loads(f.read_text(encoding="utf-8"))
            rows = [(r["date"], float(r["close"])) for r in j["rows"]]
        except Exception as e:
            warnings.append(f"步 8：{label}日K快照 {f.name} 解析失败（{type(e).__name__}）→ two_quarter_avg 为 null")
            return [], {}
        src = {"file": str(f.relative_to(ROOT)), "last": rows[-1][0]}
        if reused or f.parent != day_dir:
            warnings.append(f"步 8：{label}日K 复用了 {src['file']}（最后一日 {src['last']}）")
        return rows, src

    try:
        import fetch
        raw = fetch.http(url)
        m = re.search(r"\((.*)\)", raw, re.S)
        rows = json.loads(m.group(1)) if m else []
    except Exception as e:
        warnings.append(f"步 8：{label}日K取数失败（{type(e).__name__}: {str(e)[:60]}）→ 退回本地快照")
        args.offline = True
        return load_l3_kline(d, alert_cfg, args, warnings)

    out = [{"date": r["d"], "close": float(r["c"])} for r in rows]
    if not out:
        warnings.append(f"步 8：{label}日K返回空 → two_quarter_avg 为 null")
        return [], {}
    day_dir.mkdir(parents=True, exist_ok=True)
    fp = day_dir / f"{prefix}{datetime.now().strftime('%H%M%S')}.json"
    fp.write_text(
        json.dumps(
            {
                "_source": f"sina InnerFuturesNewService.getDailyKLine symbol={sym}（收盘价）",
                "fetched_at": datetime.now().isoformat(timespec="seconds"),
                "rows": out,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    return [(r["date"], r["close"]) for r in out], {"file": str(fp.relative_to(ROOT)), "last": out[-1]["date"]}


def compute_two_quarter_avg(rows, d, src, alert_cfg, warnings):
    """按配置阈值计算两季均价（Q3 全季 + Q4 累计，收盘价等权平均）"""
    if not rows:
        return None
    threshold = float(alert_cfg.get("threshold") or 0)
    label = str(alert_cfg.get("name") or alert_cfg.get("symbol") or "监测品种")
    sym = str(alert_cfg.get("symbol") or "AL0")
    as_of = d.isoformat()
    hist = [(dt, c) for dt, c in rows if dt <= as_of]
    if not hist:
        warnings.append(f"步 8：{label}日K里没有 ≤{as_of} 的数据 → two_quarter_avg 为 null")
        return None
    yr = hist[-1][0][:4]
    if hist[-1][0] == as_of and d == date.today() and datetime.now().hour < 15:
        warnings.append(
            f"步 8：{label}最后一行是 {as_of} 当天K线，当前为 {datetime.now().strftime('%H:%M')}（15:00 前）→ 含盘中价"
        )
    q3 = [(dt, c) for dt, c in hist if dt[:4] == yr and 7 <= int(dt[5:7]) <= 9]
    q4 = [(dt, c) for dt, c in hist if dt[:4] == yr and int(dt[5:7]) >= 10]
    if not q3 or not q4:
        warnings.append(f"步 8：{yr} 年 Q3 取到 {len(q3)} 日、Q4 取到 {len(q4)} 日 → two_quarter_avg 置 null")
        return None
    s3, n3 = sum(c for _, c in q3), len(q3)
    s4, n4 = sum(c for _, c in q4), len(q4)
    v3, v4 = s3 / n3, s4 / n4
    value = (s3 + s4) / (n3 + n4)
    margin = ((value / threshold - 1) * 100) if threshold else 0.0
    end = date(d.year, 12, 31)
    days_left_est = max(0, round((end - d).days * 5 / 7))
    breakeven = None
    if days_left_est and threshold:
        breakeven = (threshold * (n3 + n4 + days_left_est) - (s3 + s4)) / days_left_est
    formula = (
        f"Q3 {v3:,.1f}×{n3}日（{q3[0][0]}～{q3[-1][0]}）＋ Q4 {v4:,.1f}×{n4}日（{q4[0][0]}～{q4[-1][0]}）"
        f"＝ {value:,.1f}（{label} {sym} 收盘价等权平均，截至 {as_of}）"
    )
    return {
        "name": label,
        "symbol": sym,
        "value": round(value, 1),
        "q3": round(v3, 1),
        "q4": round(v4, 1),
        "q3_days": n3,
        "q4_days": n4,
        "q3_range": [q3[0][0], q3[-1][0]],
        "q4_range": [q4[0][0], q4[-1][0]],
        "as_of": as_of,
        "formula": formula,
        "source": f"sina {sym} 日K 收盘价｜本地留痕 {src.get('file')}",
        "threshold": threshold,
        "margin_pct": round(margin, 2),
        "l3_triggered": (value < threshold) if threshold else False,
        "q4_days_left_est": days_left_est,
        "breakeven_remaining_daily_avg": (round(breakeven, 0) if breakeven else None),
        "estimate_note": (
            f"剩余 {days_left_est} 个交易日为估算（自然日×5/7，至 {end.isoformat()}）。"
            + (f" 要跌破 {threshold:,.0f}，剩余交易日日均需 ≤{breakeven:,.0f}。" if breakeven else "")
        ),
    }


def run_l3_alerts(d, args, warnings):
    """按 workspace_config.json -> hf_monitor.l3_alerts 按需执行；为空返回 ([], None)。"""
    alerts = config_loader.get_hf_monitor().get("l3_alerts", [])
    if not alerts:
        return [], None
    cfg = alerts[0]
    rows, src = load_l3_kline(d, cfg, args, warnings)
    tq = compute_two_quarter_avg(rows, d, src, cfg, warnings)
    return rows, tq


# ---------------- 输出 ----------------
def build_doc(
    d,
    positions,
    cands,
    todos,
    sources,
    warnings,
    plan_path,
    plan_text,
    industry=None,
    portfolio=None,
    conflicts=None,
    deadlines=None,
    plan_extract=None,
    prev_d=None,
    itd=None,
):
    m = re.search(r"建立\s*(\d{4}-\d{2}-\d{2})", plan_text)
    if prev_d is None:
        prev_d, itd = daily_prep_ext.resolve_prev_trading_day(d, trading_calendar, warnings)
    try:
        pf = str(plan_path.relative_to(ROOT))
    except ValueError:
        pf = str(plan_path)
    return {
        "meta": {
            "date": d.strftime("%Y%m%d"),
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "plan_file": pf,
            "plan_revised": m.group(1) if m else None,
            "plan_revised_source": (
                "取计划表头「建立 YYYY-MM-DD」；"
                f"文件修改时间 {datetime.fromtimestamp(plan_path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')}"
            ),
            "prev_trading_day": prev_d.strftime("%Y%m%d"),
            "is_trading_day": itd,
            "sources": {
                "quote": sources.get("quote"),
                "quote_file": sources.get("quote_file"),
                "quote_ts": sources.get("quote_ts"),
                "index": (industry or {}).get("index_file"),
                "hf": "数据快照/index_*.json + 可选 hf_cache",
                "div": "反算昨收核对",
            },
            "formula_distance": (
                "distance_pct = (档位价 − 现价) ÷ 现价 × 100（保留 2 位）。"
                "正＝档位在现价上方，负＝在下方；"
                "买入档 B 负值＝还需下跌 |N|%（未到价）、正值＝已穿过该档；"
                "卖出档 S ／上方触发的止损档 T 正值＝还需上涨 |N|%（未到价）、负值＝已穿过。"
            ),
            "implemented_steps": [
                "步 1 档位解析", "步 2 账本合并与反算", "步 3 行情", "步 4 指数外盘",
                "步 5 高频跟踪", "步 6 除息核对", "步 7 算距离", "步 8 可选两季均价",
                "步 9 天数与过期裁决", "步 10 冲突与计划提取", "步 11 待办抽取",
            ],
            "unimplemented_steps": {},
            "warnings": warnings,
        },
        "portfolio": portfolio or {"total_asset": None, "cash": None, "day_pnl": None, "accounts": None},
        "positions": positions,
        "candidates": cands,
        "industry": industry,
        "conflicts": conflicts if conflicts is not None else [],
        "todos": todos,
        "expired": (deadlines or {}).get("expired", []),
        "deadlines": deadlines or {},
        "plan_extract": plan_extract or {},
    }


def build_position_out(p):
    return {
        "id": p["id"],
        "code": p["code"],
        "name": p["name"],
        "qty": p["qty"],
        "cost": p["cost"],
        "cost_note": p["cost_note"],
        "cost_negative": bool(p.get("cost_negative")),
        "qty_cost_source": p.get("qty_cost_source") or "多账本合并快照",
        "accounts": p.get("accounts"),
        "price": p["price"],
        "price_date": p["price_date"],
        "price_kind": p.get("price_kind"),
        "price_source": p.get("price_src"),
        "is_close": p.get("is_close"),
        "market_value": p.get("market_value"),
        "weight_pct": p.get("weight_pct"),
        "day_pnl": p.get("day_pnl"),
        "hold_pnl": p.get("hold_pnl"),
        "hold_pnl_pct": p.get("hold_pnl_pct"),
        "legs": [
            {
                "leg": l["leg"],
                "type": l["type"],
                "price": l["price"],
                "qty": l["qty"],
                "unit": l["unit"],
                "qty_note": l["qty_note"],
                "price_gap": l["price_gap"],
                "used": bool(l.get("used")),
                "distance_pct": l["distance_pct"],
                "hit": l["hit"],
                "status": l["status"],
                "authorized": None,
                "blocked_by": None,
                "plan_line": l["plan_line"],
            }
            for l in p["legs"]
        ],
        "next_leg": (p["next_leg"]["leg"] if p["next_leg"] else None),
        "next_leg_distance_pct": (p["next_leg"]["distance_pct"] if p["next_leg"] else None),
        "next_legs": [
            {
                "leg": l["leg"],
                "type": l["type"],
                "price": l["price"],
                "qty": l["qty"],
                "unit": l["unit"],
                "distance_pct": l["distance_pct"],
                "status": l["status"],
                "authorized": None,
                "blocked_by": None,
            }
            for l in p.get("next_legs", [])
        ],
        "next_leg_note": p["next_leg_note"],
        "legs_note": p["legs_note"],
        "exit_checks": p.get("exit_checks"),
        "ex_div": p.get("ex_div"),
    }


def render_md(doc, positions, cands):
    m = doc["meta"]
    L = []
    L.append(f'# 复盘速览 {m["date"][:4]}-{m["date"][4:6]}-{m["date"][6:]}')
    L.append("")
    L.append(
        f'> 生成时间 {m["generated_at"]}｜计划文件 `{m["plan_file"]}`（表头建立 {m["plan_revised"]}）'
        f'｜上一交易日 {m["prev_trading_day"]}'
    )
    L.append(f'> 行情来源：{m["sources"]["quote"] or "未取"}｜价格日期见各表')
    L.append(f'> **距离口径**：{m["formula_distance"]}')
    L.append("")
    L.append(f"## 一、持仓距触发位（{len(positions)} 只）")
    L.append("")
    L.append("| 编号 | 标的 | 现价 | 下一档 | 距离% | 全部档位 | 备注 |")
    L.append("|:--|:--|--:|:--|--:|:--|:--|")
    for p in positions:
        px = _g(p["price"])
        if not p["legs"]:
            L.append(f'| {p["id"]} | {p["name"]} | {px} | — | — | 零档位 | {p["legs_note"] or ""} |')
            continue
        nx = p["next_leg"]
        ndp = f'{nx["distance_pct"]:+.2f}' if nx else "—"
        legs = "；".join(
            f'{l["leg"].split(".")[1]} {l["price"]:g}'
            + (f'（{l["distance_pct"]:+.2f}%）' if l["distance_pct"] is not None else "（—）")
            + ("已用" if l.get("used") else ("已到" if l["hit"] else ""))
            for l in p["legs"]
        )
        note = f'现价日 {p["price_date"]}（{p["price_kind"]}）' + (f'｜{p["cost_note"]}' if p["cost_note"] else "")
        nxt = nx["leg"] if nx else "全部到价"
        L.append(f'| {p["id"]} | {p["name"]} | {px} | {nxt} | {ndp} | {legs} | {note} |')
    L.append("")
    L.append(f"## 二、候选射程（{len(cands or [])} 只 · 现价 vs 首档）")
    L.append("")
    L.append("| 行 | 标的 | 现价 | 首档 | 距离% | ≤10% | 清单手写% | 首档取法 / 状态 |")
    L.append("|:--|:--|--:|--:|--:|:--:|--:|:--|")
    for c in (cands or []):
        px = _g(c["price"])
        fl = _g(c["first_leg"])
        dp = f'{c["distance_pct"]:+.2f}' if c["distance_pct"] is not None else "—"
        rng = {True: "是", False: "否", None: "—"}[c["in_range_10pct"]]
        docp = f'{c["doc_pct"]["pct"]:.2f}' if c["doc_pct"] else "—"
        note = c["first_leg_kind"] or "—"
        if c["ref_lines"]:
            r = c["ref_lines"][0]
            note = f'参考线 {r["price"]:g}（{r["kind"]}，不计首档）'
        elif c["gate_note"]:
            note += f'（{c["gate_note"]}）'
        L.append(f'| {c["row"]} | {c["name"]} | {px} | {fl} | {dp} | {rng} | {docp} | {note} |')
    L.append("")
    ng = (doc.get("industry") or {}).get("nine_groups") or []
    L.append(f"## 三、行业与宏观高频（{len(ng)} 组）")
    L.append("")
    if ng:
        L.append("| 组 | 跟踪项 | 最新值 | 日期 / 来源 | 参照说明 | 状态 |")
        L.append("|:--|:--|--:|:--|:--|:--|")
        for g in ng:
            L.append(f'| {g["no"]} | {g["name"]} | {g["value"]} | {g["date"]} | {g["target"]} | {g["status"]} |')
    else:
        L.append("（未配置高频跟踪组）")
    L.append("")
    tq = ((doc.get("industry") or {}).get("aluminum") or {}).get("two_quarter_avg")
    if tq:
        L.append("### L3 两季均价专项核对")
        L.append("")
        L.append(f'- **{tq.get("name")}两季均价**：**{tq["value"]:,.1f}**（截至 {tq["as_of"]}，对 {tq["threshold"]:,.0f} 余量 {tq["margin_pct"]:+.2f}%，触发={tq["l3_triggered"]}）')
        L.append(f'- 算式：{tq["formula"]}')
        L.append("")

    confs = doc.get("conflicts") or []
    exps = doc.get("expired") or []
    L.append(f"## 告警一：conflicts（{len(confs)} 条）")
    L.append("")
    if confs:
        for cf in confs:
            L.append(f"- {cf.get('detail')}")
    else:
        L.append("- 无冲突")
    L.append("")
    L.append(f"## 告警二：expired（{len(exps)} 条）")
    L.append("")
    if exps:
        for e in exps:
            L.append(f"- **{e['item']}**（过期 {e['overdue_days']} 天，截止 {e['due_date']}）")
    else:
        L.append("- 无到期未裁决")
    L.append("")
    L.append("## 告警三：warnings（%d 条）" % len(m["warnings"]))
    L.append("")
    for w in m["warnings"]:
        L.append(f"- {w}")
    L.append("")
    L.append(
        f'待办 **{doc["todos"]["pending_count"]} 条**'
        f'（{"、".join(doc["todos"]["items"] or [])}），详见 JSON `todos.items`；'
        f'在架委托单 {doc["todos"]["on_book_orders"]} 张（取自 plan_lint --json）。'
    )
    L.append("")
    return "\n".join(L) + "\n"


def backup_if_exists(path, notes):
    if not path.exists():
        return None
    dst_dir = SNAP_ROOT / "_backup" / f"优化备份_{date.today().strftime('%Y%m%d')}"
    dst = dst_dir / path.name
    dst_dir.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst = dst_dir / f'{path.stem}_{datetime.now().strftime("%H%M%S")}{path.suffix}'
    shutil.copy2(path, dst)
    notes.append(f"覆盖前已备份旧文件 → {dst.relative_to(ROOT)}")
    return dst


def write_outputs(doc, positions, cands, warnings, plan_path=None):
    day_dir = SNAP_ROOT / doc["meta"]["date"]
    day_dir.mkdir(parents=True, exist_ok=True)
    notes = []
    official = plan_path is None or plan_path.resolve() == PLAN.resolve()
    if official:
        jp, mp, cp = day_dir / "复盘数据包.json", day_dir / "复盘速览.md", day_dir / "复盘核心摘要.md"
    else:
        sub = day_dir / "_非正式计划"
        sub.mkdir(parents=True, exist_ok=True)
        tag = plan_path.stem
        jp, mp, cp = sub / f"复盘数据包_{tag}.json", sub / f"复盘速览_{tag}.md", sub / f"复盘核心摘要_{tag}.md"
        warnings.append(
            f"本次 --plan 指向非正式计划（{plan_path}）→ 结果写入 {sub.relative_to(ROOT)}，"
            "不覆盖当日正式数据包；此结果不得当作复盘依据"
        )
    backup_if_exists(jp, notes)
    backup_if_exists(mp, notes)
    doc["meta"]["warnings"] = warnings
    doc["meta"]["backup_notes"] = notes
    doc["meta"]["plan_is_official"] = official
    jp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    mp.write_text(render_md(doc, positions, cands), encoding="utf-8")
    cp.write_text(daily_prep_ext.render_core_summary(doc), encoding="utf-8")
    for n in notes:
        print("（备份）", n)
    return jp, mp, cp


# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser(description="复盘数据预处理")
    ap.add_argument("--date", required=True, help="数据日期 YYYYMMDD")
    ap.add_argument("--plan", default=str(PLAN), help="计划总表路径")
    ap.add_argument("--offline", action="store_true", help="只用 数据快照/<日期>/ 已有快照，不联网")
    ap.add_argument("--no-cross", action="store_true", help="跳过新浪第二源交叉校验")
    ap.add_argument("--no-ifind", action="store_true", help="跳过 iFinD 高频")
    ap.add_argument("--check-plan", action="store_true", help="只做计划解析，不取行情")
    ap.add_argument("--sync-pool", action="store_true", help="按当日正式收盘价同步更新 候选池跟踪清单.md §〇")
    ap.add_argument("--stage", type=int, default=3, choices=[1, 2, 3], help="1=只解析 2=加距离 3=落盘（默认）")
    a = ap.parse_args()

    d = ymd(a.date)
    warnings = []
    plan_path = Path(a.plan)

    # 步 1
    positions, pmeta = parse_plan(plan_path, warnings)
    if a.stage == 1:
        stage1_report(positions, pmeta)
        _print_warnings(warnings)
        return 0

    # 步 3
    codes = [norm(p["code"]) for p in positions if p["code"]]
    cands = None if a.check_plan else parse_candidates(POOL, warnings)
    codes += [norm(c["code"]) for c in (cands or [])]
    codes = list(dict.fromkeys(codes))
    quotes, sources = load_quotes(d, codes, a, warnings)
    warnings.append(
        f"步 3 行情来源：{sources.get('quote') or '未取'}；"
        f"共 {len(quotes)} 个代码，其中 is_close=True 的 "
        f"{sum(1 for q in quotes.values() if q.get('_is_close'))} 个"
    )

    # 步 7
    annotate_positions(positions, quotes, d, warnings)
    annotate_candidates(cands, quotes, d, warnings)

    if a.stage == 2:
        stage1_report(positions, pmeta)
        stage2_report(positions, cands)
        _print_warnings(warnings)
        return 0

    # 步 11：待办
    todos = load_todos(plan_path, warnings)

    if a.check_plan:
        stage1_report(positions, pmeta)
        print(f'步 11 待办：{todos["pending_count"]} 条（{"、".join(todos["items"] or [])}）')
        _print_warnings(warnings)
        print("--check-plan：本次未取行情、未落盘。")
        return 0

    # 步 2：账本快照 + 跨账本合并 + 反算
    prev_d, itd = daily_prep_ext.resolve_prev_trading_day(d, trading_calendar, warnings)
    portfolio, merged_h, trades_all, step2_conflicts = daily_prep_ext.load_portfolio_step2(
        d, prev_d, quotes, warnings
    )
    for p in positions:
        mh = merged_h.get(p["code"])
        if mh:
            p["qty"] = mh["qty"]
            p["cost"] = mh["cost"]
            p["cost_negative"] = mh["cost_negative"]
            p["qty_cost_source"] = "多账本合并快照（snap_book + daily_prep_ext）"
            p["market_value"] = mh["mv"]
            p["weight_pct"] = mh["weight_pct"]
            p["day_pnl"] = mh["day_pnl"]
            p["hold_pnl"] = mh["hold_pnl"]
            p["hold_pnl_pct"] = mh["hold_pnl_pct"]
            p["accounts"] = mh["accounts"]
            if p["price"] is None:
                p["price"] = mh["price"]

    # 步 6：逐只除息反算核对
    daily_prep_ext.check_ex_dividend(positions, quotes, trades_all, warnings)

    # 步 8：按需两季均价 L3 核对
    l3_rows, tq = run_l3_alerts(d, a, warnings)

    # 步 4 & 5：大盘指数 + 高频跟踪台
    ind_ext = daily_prep_ext.load_index_and_nine_groups(d, tq, a.offline, warnings)
    industry = {
        "aluminum": {
            "two_quarter_avg": tq,
            "spot": (
                {
                    "value": l3_rows[-1][1] if l3_rows else None,
                    "date": l3_rows[-1][0] if l3_rows else None,
                    "source": "sina 日K 收盘价",
                }
                if l3_rows
                else None
            ),
            "l3_triggered": (tq or {}).get("l3_triggered") if tq else None,
        },
        "index_file": ind_ext["index_file"],
        "indices": ind_ext["indices"],
        "commodities": ind_ext["commodities"],
        "scfi": ind_ext["scfi"],
        "nine_groups": ind_ext["nine_groups"],
    }
    if tq:
        warnings.append(
            f'步 8 {tq.get("name", "L3")}两季均价 {tq["value"]:,.1f}（截至 {tq["as_of"]}，'
            f'对 {tq["threshold"]:,.0f} 余量 {tq["margin_pct"]:+.2f}%）；算式：{tq["formula"]}'
        )

    # 步 9：时间出口倒计时 + 待裁决过期 + 想买 T+20 扫描
    deadlines = daily_prep_ext.scan_deadlines_step9(d, POOL, warnings)

    # 步 10：档位冲突扫描 + 在架单/豁免/退出标准提取
    plan_txt = read(plan_path)
    plan_extract = daily_prep_ext.scan_conflicts_and_extract_docs(positions, plan_txt, step2_conflicts)
    for p in positions:
        p["exit_checks"] = plan_extract["exit_standards"].get(p["id"])

    # 落盘
    doc = build_doc(
        d,
        [build_position_out(p) for p in positions],
        [_cand_out(c) for c in (cands or [])],
        todos,
        sources,
        [],
        plan_path,
        plan_txt,
        industry=industry,
        portfolio=portfolio,
        conflicts=plan_extract["conflicts"],
        deadlines=deadlines,
        plan_extract=plan_extract,
        prev_d=prev_d,
        itd=itd,
    )
    jp, mp, cp = write_outputs(doc, positions, cands, warnings, plan_path)

    if a.sync_pool:
        n_upd = daily_prep_ext.sync_pool_prices(d, cands, quotes, warnings)
        print(f"已同步更新候选池 §〇：{n_upd} 行")

    stage1_report(positions, pmeta)
    stage2_report(positions, cands)
    _print_warnings(warnings)
    print(f'已落盘：{jp.relative_to(ROOT)}')
    print(f'已落盘：{mp.relative_to(ROOT)}')
    print(f'已落盘：{cp.relative_to(ROOT)}（{cp.stat().st_size} B）')
    print(
        f'自检：positions {len(doc["positions"])} 只｜candidates {len(doc["candidates"])} 只｜'
        f'todos.pending_count {doc["todos"]["pending_count"]}｜warnings {len(warnings)} 条'
    )
    return 0


def _cand_out(c):
    return {
        "row": c["row"],
        "code": c["code"],
        "name": c["name"],
        "status": c["status"],
        "price": c["price"],
        "price_date": c["price_date"],
        "price_kind": c["price_kind"],
        "first_leg": c["first_leg"],
        "first_leg_kind": c["first_leg_kind"],
        "first_leg_source": c["first_leg_source"],
        "first_leg_status": c["first_leg_status"],
        "gate_effective": c["gate_effective"],
        "gate_note": c["gate_note"],
        "doc_pct": c["doc_pct"],
        "distance_pct": c["distance_pct"],
        "in_range_10pct": c["in_range_10pct"],
        "ref_lines": c["ref_lines"],
        "list_price": c["list_price"],
        "list_date": c["list_date"],
        "verification": None,
        "price_gate": None,
        "trigger_text": c["trigger_text"],
    }


def _print_warnings(warnings):
    print("— warnings —")
    for w in warnings:
        print("  ·", w)


if __name__ == "__main__":
    sys.exit(main())
