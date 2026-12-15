#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""账本快照写入器（支持本地 Excel 与 MCP 原始数据双模式）

设计：
    1. Excel 模式（默认零门槛）：直接读取 `汇总持仓.xlsx`（Sheet 1 `持仓明细` + Sheet 2 `账户现金`），
       自动聚合市值/现金/总资产、校验账内自洽并落盘 `复盘与计划/账本快照/账本快照_<YYYYMMDD>.json`。
    2. MCP 模式：读取 `数据快照/<YYYYMMDD>/books_raw.json`（由对话端从账本 MCP 采样写入），
       规范化、校验并落盘。

用法：
    python 工具/取数/snap_book.py --date 20261214 --from-excel [汇总持仓.xlsx] [--check]
    python 工具/取数/snap_book.py --date 20261214                  # 由 books_raw.json 生成
    python 工具/取数/snap_book.py --date 20261214 --check           # 只校验，不写盘
    python 工具/取数/snap_book.py --backfill 20261210 20261214      # 校验已有快照 + 查断档
    python 工具/取数/snap_book.py --derive 20261213 --from 20261214 --prices <prices.json>

三条硬校验（任一不过即 FAIL，拒绝落盘）：
    1. 配置账本齐全且 totalAsset 非空
    2. 总资产 = 各账本相加（严禁「市值÷仓位占比」反算）
    3. 账内自洽：totalAsset ≈ 持仓市值合计 + 可用资金（容差 1 元）

退出码：0 = 通过（允许 WARN）；1 = 有 FAIL。
"""
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent.parent
TOOLS_DIR = ROOT / "工具"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import config_loader  # noqa: E402

SNAP_OUT = ROOT / "复盘与计划" / "账本快照"
DATA_SNAP = ROOT / "数据快照"


def load_accounts_map():
    """从工作区配置动态加载账本身份映射：{code: (name, account_id, id_type)}。"""
    accs = config_loader.get_accounts()
    out = {}
    for acc in accs:
        code = str(acc.get("code") or "").strip()
        if not code:
            continue
        name = str(acc.get("name") or code).strip()
        aid = str(acc.get("account_id") or "").strip()
        id_type = str(acc.get("id_type") or "manualId").strip()
        out[code] = (name, aid, id_type)
    return out


ACCOUNTS = load_accounts_map()

FIELD_MAP = {
    "totalAsset": ["totalAsset"],
    "totalMarketValue": ["totalMarketValue"],
    "availableFunds": ["availableFunds"],
    "positionRatio": ["positionRatio"],
    "totalLiability": ["totalLiability"],
}
HOLD_MAP = {
    "name": ["stockName"],
    "qty": ["holdQuantity"],
    "price": ["currentPrice"],
    "cost": ["costPrice"],
    "mv": ["marketValue"],
    "holdPnl": ["holdProfit"],
    "holdPnlPct": ["holdRate"],
    "weightPct": ["positionRatio"],
    "holdDays": ["holdDays"],
    "remark": ["remark"],
    "closeProfit": ["closeProfit"],
    "closeRate": ["closeRate"],
    "weekProfit": ["weekProfit"],
    "monthProfit": ["monthProfit"],
    "yearProfit": ["yearProfit"],
}

TOL_ASSET = 1.0


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, str):
        v = v.replace(",", "").strip()
        if not v or v in ("—", "-"):
            return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def pick(d, keys):
    for k in keys:
        if d.get(k) not in (None, ""):
            return d[k]
    return None


def normalize(raw, missing):
    a = {"lastSyncTime": raw.get("lastSyncTime")}
    for std, keys in FIELD_MAP.items():
        a[std] = num(pick(raw, keys))
        if a[std] is None:
            missing.append(std)
    a["holdings"] = []
    for h in raw.get("holdings") or []:
        code = str(h.get("stockCode") or "").zfill(6)
        p = {"code": code}
        for std, keys in HOLD_MAP.items():
            v = pick(h, keys)
            p[std] = v if std in ("name", "remark") else num(v)
        p["dayPnl"] = None
        if p["cost"] is not None and p["cost"] < 0:
            p["cost_negative"] = True
        for std in ("qty", "price", "mv"):
            if p[std] is None:
                missing.append(f"{code}.{std}")
        a["holdings"].append(p)
    return a


def validate(snap):
    fail, warn = [], []
    snap.setdefault("checks", {})
    accs = snap.get("accounts", {})
    if not ACCOUNTS:
        fail.append("workspace_config.json 未配置任何 accounts")
        return fail, warn
    for key, (cn, _, _) in ACCOUNTS.items():
        a = accs.get(cn)
        if not a:
            fail.append(f"{key}（{cn}）缺失")
        elif a.get("totalAsset") is None:
            fail.append(f"{key}（{cn}）totalAsset 为空")
    if len(accs) == len(ACCOUNTS) and not fail:
        snap["checks"]["total_asset_sum"] = round(
            sum(a["totalAsset"] for a in accs.values()), 2
        )
    for key, (cn, _, _) in ACCOUNTS.items():
        a = accs.get(cn)
        if not a or a.get("totalAsset") is None:
            continue
        mv = round(sum(p["mv"] or 0.0 for p in a["holdings"]), 2)
        cash = a.get("availableFunds") or 0.0
        diff = a["totalAsset"] - (mv + cash)
        if abs(diff) > TOL_ASSET:
            fail.append(
                f"{key} 账内不自洽：总资产 {a['totalAsset']:,.2f} ≠ 市值 {mv:,.2f} "
                f"+ 可用 {cash:,.2f}，差 {diff:,.2f}"
            )
        if a.get("totalMarketValue") is not None and abs(a["totalMarketValue"] - mv) > TOL_ASSET:
            warn.append(
                f"{key} 账户级 totalMarketValue {a['totalMarketValue']:,.2f} ≠ 逐只合计 {mv:,.2f}"
            )
        if a.get("positionRatio") and a["totalAsset"]:
            implied = mv / a["totalAsset"]
            if abs(implied - a["positionRatio"]) > 0.02:
                warn.append(
                    f"{key} 仓位占比 {a['positionRatio']:.4f} vs 市值÷总资产 {implied:.4f}"
                )
        for p in a["holdings"]:
            q = p.get("qty")
            if q is not None and abs(q - round(q / 100.0) * 100) > 1e-6:
                fail.append(f"{key}/{p['code']} 数量 {q:g} 不是 100 的整数倍")
            if (p.get("price") or 0) <= 0:
                fail.append(f"{key}/{p['code']} 现价 {p.get('price')} 非正数")
    return fail, warn


def find_prev(d: date):
    for i in range(1, 20):
        cand = SNAP_OUT / f"账本快照_{(d - timedelta(days=i)).strftime('%Y%m%d')}.json"
        if cand.exists():
            return cand
    return None


def cross_check_prev(snap, prev_path):
    """与上一份快照比逐只数量：无成交流水时数量变动必须能解释，否则 WARN。"""
    warn = []
    if not prev_path:
        return ["无上一份快照可比对（首次建链）"]
    prev = json.loads(prev_path.read_text("utf-8"))
    for key, (cn, _, _) in ACCOUNTS.items():
        cur = snap["accounts"].get(cn) or {}
        old = (prev.get("accounts") or {}).get(cn) or {}
        old_map = {p.get("code"): p for p in old.get("holdings", [])}
        cur_map = {p["code"]: p for p in cur.get("holdings", [])}
        for code, p in cur_map.items():
            o = old_map.get(code)
            if not o:
                warn.append(f"{cn}/{code} 上一份无此持仓（新开仓或换账本）")
            elif abs((p.get("qty") or 0) - (o.get("qty") or 0)) > 1e-6:
                warn.append(
                    f"{cn}/{code} 数量 {o.get('qty'):g} → {p.get('qty'):g}，"
                    "须能在成交流水或调仓记录核实"
                )
        for code in old_map:
            if code not in cur_map:
                warn.append(f"{cn}/{code} 上一份有、本份无（清仓或换账本）")
    snap["checks"]["prev_snapshot"] = prev_path.name
    return warn


def finalize(snap):
    accs = snap["accounts"]
    snap["aggregate"] = {
        "totalAsset": round(sum(a["totalAsset"] for a in accs.values() if a), 2),
        "totalMarketValue": round(sum(a["totalMarketValue"] or 0 for a in accs.values() if a), 2),
        "availableFunds": round(sum(a["availableFunds"] or 0 for a in accs.values() if a), 2),
    }
    ta = snap["aggregate"]["totalAsset"]
    snap["aggregate"]["positionRatio"] = round(
        snap["aggregate"]["totalMarketValue"] / ta, 4
    ) if ta else None
    snap.setdefault(
        "dayPnl",
        {
            "accountLevel": {},
            "note": "本脚本不产出当日盈亏；由 daily_prep_ext 按配置或行情昨收反算补齐",
        },
    )


def report(snap, check_only, out_path):
    for key, (cn, _, _) in ACCOUNTS.items():
        a = snap["accounts"].get(cn)
        if a:
            mv = sum(p["mv"] or 0 for p in a["holdings"])
            print(
                f"  {key} {cn}: 总资产 {a['totalAsset']:,.2f}｜市值 {mv:,.2f}｜"
                f"可用 {a['availableFunds']:,.2f}｜{len(a['holdings'])} 只"
            )
    if snap.get("aggregate"):
        print(
            f"  {len(ACCOUNTS)} 账本合计: {snap['aggregate']['totalAsset']:,.2f}"
            f"（市值 {snap['aggregate']['totalMarketValue']:,.2f} ＋ 现金 "
            f"{snap['aggregate']['availableFunds']:,.2f}）"
        )
    for w in snap["checks"].get("warnings", []):
        print("  WARN:", w)
    if snap["checks"].get("fail"):
        for f in snap["checks"]["fail"]:
            print("  FAIL:", f)
        print(f"  → {len(snap['checks']['fail'])} 项 FAIL，拒绝落盘")
        return 1
    if check_only:
        print(f"  PASS（--check，未写盘）目标: {out_path.name}")
    else:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"  PASS → {out_path.relative_to(ROOT)}")
    return 0


def _norm_stock_code(raw):
    if raw is None:
        return ""
    if isinstance(raw, (int, float)):
        return str(int(raw)).zfill(6)
    m = re.search(r"(\d{1,6})", str(raw).strip())
    return m.group(1).zfill(6) if m else ""


def _resolve_acc_key(val, alias_map):
    s = str(val or "").strip()
    if s in alias_map:
        return alias_map[s]
    return None


def build_from_excel(dstr, excel_path, check_only):
    try:
        import openpyxl
    except ImportError:
        print("FAIL: 读取 Excel 需要 openpyxl，请先运行 pip install openpyxl")
        return 1

    cfg = config_loader.load_config()
    if not excel_path:
        excel_path = cfg.get("excel_holdings_path") or "汇总持仓.xlsx"
    fp = Path(excel_path)
    if not fp.is_absolute():
        fp = ROOT / fp
    if not fp.exists():
        print(f"FAIL: 找不到 Excel 文件 {fp}")
        return 1

    wb = openpyxl.load_workbook(fp, data_only=True)
    if "持仓明细" not in wb.sheetnames or "账户现金" not in wb.sheetnames:
        print("FAIL: Excel 必须包含「持仓明细」与「账户现金」两个 Sheet")
        return 1

    alias_map = {}
    for code, (cn, _, _) in ACCOUNTS.items():
        alias_map[code] = code
        alias_map[cn] = code

    now_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    holdings_by_acc = {code: [] for code in ACCOUNTS}
    cash_by_acc = {code: 0.0 for code in ACCOUNTS}
    liab_by_acc = {code: 0.0 for code in ACCOUNTS}
    seen_cash_accs = set()
    missing = []

    # Sheet 1: 持仓明细
    ws1 = wb["持仓明细"]
    rows1 = list(ws1.iter_rows(values_only=True))
    if not rows1:
        print("FAIL: Sheet「持仓明细」为空")
        return 1
    hdr1 = [str(c or "").strip() for c in rows1[0]]
    col1 = {h: idx for idx, h in enumerate(hdr1) if h}
    req1 = ["账户", "代码", "名称", "数量", "现价", "成本价"]
    miss_cols1 = [c for c in req1 if c not in col1]
    if miss_cols1:
        print(f"FAIL: Sheet「持仓明细」缺少列：{', '.join(miss_cols1)}")
        return 1

    for r_idx, row in enumerate(rows1[1:], 2):
        if not row or all(v is None or str(v).strip() == "" for v in row):
            continue
        acc_raw = row[col1["账户"]] if col1["账户"] < len(row) else None
        acc_key = _resolve_acc_key(acc_raw, alias_map)
        if not acc_key:
            missing.append(f"持仓明细第{r_idx}行未识别账户「{acc_raw}」")
            continue
        code = _norm_stock_code(row[col1["代码"]] if col1["代码"] < len(row) else None)
        name = str(row[col1["名称"]] or "").strip() if col1["名称"] < len(row) else ""
        qty = num(row[col1["数量"]] if col1["数量"] < len(row) else None)
        price = num(row[col1["现价"]] if col1["现价"] < len(row) else None)
        cost = num(row[col1["成本价"]] if col1["成本价"] < len(row) else None)
        mv_raw = row[col1["市值"]] if ("市值" in col1 and col1["市值"] < len(row)) else None
        mv = num(mv_raw)
        if mv is None and qty is not None and price is not None:
            mv = round(qty * price, 2)
        if not code:
            missing.append(f"持仓明细第{r_idx}行代码为空")
            continue
        for fname, fval in (("qty", qty), ("price", price), ("mv", mv)):
            if fval is None:
                missing.append(f"{acc_key}.{code}.{fname}")
        hold_pnl = round(mv - qty * cost, 2) if (mv is not None and qty is not None and cost is not None) else None
        hold_pnl_pct = round(hold_pnl / (qty * cost), 4) if (hold_pnl is not None and qty and cost and cost > 0) else None
        p_obj = {
            "code": code,
            "name": name,
            "qty": qty,
            "price": price,
            "mv": mv,
            "cost": cost,
            "holdPnl": hold_pnl,
            "holdPnlPct": hold_pnl_pct,
            "weightPct": None,
            "holdDays": None,
            "remark": "local_excel",
            "dayPnl": None,
        }
        if cost is not None and cost < 0:
            p_obj["cost_negative"] = True
        holdings_by_acc[acc_key].append(p_obj)

    # Sheet 2: 账户现金
    ws2 = wb["账户现金"]
    rows2 = list(ws2.iter_rows(values_only=True))
    if not rows2:
        print("FAIL: Sheet「账户现金」为空")
        return 1
    hdr2 = [str(c or "").strip() for c in rows2[0]]
    col2 = {h: idx for idx, h in enumerate(hdr2) if h}
    if "账户" not in col2 or "可用资金" not in col2:
        print("FAIL: Sheet「账户现金」必须包含「账户」「可用资金」列")
        return 1

    for r_idx, row in enumerate(rows2[1:], 2):
        if not row or all(v is None or str(v).strip() == "" for v in row):
            continue
        acc_raw = row[col2["账户"]] if col2["账户"] < len(row) else None
        s_raw = str(acc_raw or "").strip()
        if s_raw in ("合计", "总计", "汇总"):
            continue
        acc_key = _resolve_acc_key(acc_raw, alias_map)
        if not acc_key:
            missing.append(f"账户现金第{r_idx}行未识别账户「{acc_raw}」")
            continue
        cash_v = num(row[col2["可用资金"]] if col2["可用资金"] < len(row) else None)
        liab_v = num(row[col2["负债"]] if ("负债" in col2 and col2["负债"] < len(row)) else 0.0)
        if cash_v is None:
            missing.append(f"{acc_key}.availableFunds")
            cash_v = 0.0
        cash_by_acc[acc_key] = round(cash_v, 2)
        liab_by_acc[acc_key] = round(liab_v or 0.0, 2)
        seen_cash_accs.add(acc_key)

    snap = {
        "date": dstr,
        "capturedAt": datetime.now().isoformat(timespec="seconds"),
        "source": f"local_excel（{fp.name}）",
        "data_mode": "excel",
        "confidence": "high",
        "accounts": {},
        "checks": {},
    }

    for code, (cn, aid, param) in ACCOUNTS.items():
        if code not in seen_cash_accs and not holdings_by_acc[code]:
            missing.append(f"{code} 缺失")
            continue
        hs = holdings_by_acc[code]
        mv_sum = round(sum(p["mv"] or 0.0 for p in hs), 2)
        cash_v = cash_by_acc[code]
        ta = round(mv_sum + cash_v, 2)
        pr = round(mv_sum / ta, 4) if ta else 0.0
        for p in hs:
            p["weightPct"] = round((p["mv"] or 0.0) / ta, 4) if ta else 0.0
        snap["accounts"][cn] = {
            "id": aid,
            "param": param,
            "lastSyncTime": now_ts,
            "totalAsset": ta,
            "totalMarketValue": mv_sum,
            "availableFunds": cash_v,
            "positionRatio": pr,
            "totalLiability": liab_by_acc[code],
            "holdings": hs,
        }

    snap["checks"]["missing_fields"] = missing
    fail, warn = validate(snap)
    if missing:
        warn.extend(f"字段提示：{m}" for m in missing)
    warn += cross_check_prev(
        snap,
        find_prev(date.fromisoformat(f"{dstr[:4]}-{dstr[4:6]}-{dstr[6:]}")),
    )
    snap["checks"]["warnings"], snap["checks"]["fail"] = warn, fail
    if not fail:
        finalize(snap)
    print(f"=== {dstr}（Excel: {fp.name}）===")
    return report(snap, check_only, SNAP_OUT / f"账本快照_{dstr}.json")


def build(dstr, check_only):
    raw_path = DATA_SNAP / dstr / "books_raw.json"
    if not raw_path.exists():
        print(f"FAIL: 找不到 {raw_path.relative_to(ROOT)}")
        return 1
    raw = json.loads(raw_path.read_text("utf-8"))
    snap = {
        "date": dstr,
        "capturedAt": datetime.now().isoformat(timespec="seconds"),
        "source": f"mcp__tzzb__ queryStockPosition（原始返回 数据快照/{dstr}/books_raw.json）",
        "data_mode": "mcp",
        "confidence": "high",
        "accounts": {},
        "checks": {},
    }
    missing = []
    for key, (cn, aid, param) in ACCOUNTS.items():
        payload = raw.get(key)
        if not payload:
            missing.append(f"{key} 缺失")
            continue
        miss = []
        a = normalize(payload, miss)
        missing += [f"{key}.{m}" for m in miss]
        a.update({"id": aid, "param": param})
        snap["accounts"][cn] = a
    snap["checks"]["missing_fields"] = missing
    fail, warn = validate(snap)
    warn += cross_check_prev(
        snap,
        find_prev(date.fromisoformat(f"{dstr[:4]}-{dstr[4:6]}-{dstr[6:]}")),
    )
    snap["checks"]["warnings"], snap["checks"]["fail"] = warn, fail
    if not fail:
        finalize(snap)
    print(f"=== {dstr} ===")
    return report(snap, check_only, SNAP_OUT / f"账本快照_{dstr}.json")


def derive(dstr, from_dstr, prices_path, expect, check_only):
    base_path = SNAP_OUT / f"账本快照_{from_dstr}.json"
    if not base_path.exists():
        print(f"FAIL: 基准快照不存在 {base_path.relative_to(ROOT)}")
        return 1
    base = json.loads(base_path.read_text("utf-8"))
    pr = json.loads(Path(prices_path).read_text("utf-8"))
    series = pr["prices"]
    iso = f"{dstr[:4]}-{dstr[4:6]}-{dstr[6:]}"
    snap = {
        "date": dstr,
        "capturedAt": datetime.now().isoformat(timespec="seconds"),
        "source": f"由 账本快照_{from_dstr}.json 的数量/成本 × {pr['source']} 当日收盘价反推",
        "confidence": "derived",
        "derived_from": {
            "snapshot": f"账本快照_{from_dstr}.json",
            "prices": Path(prices_path).name,
            "prices_fetched_at": pr.get("fetched_at"),
            "assumption": f"当日无成交，数量与现金按 {from_dstr} 不变",
        },
        "accounts": {},
        "checks": {},
    }
    missing = []
    for key, (cn, aid, param) in ACCOUNTS.items():
        a0 = base["accounts"].get(cn)
        if not a0:
            missing.append(f"{key} 缺失")
            continue
        a = {
            "id": aid,
            "param": param,
            "lastSyncTime": None,
            "availableFunds": a0["availableFunds"],
            "totalLiability": a0.get("totalLiability"),
            "holdings": [],
        }
        for p0 in a0["holdings"]:
            s = (series.get(p0["code"]) or {}).get("series") or {}
            if iso not in s:
                missing.append(f"{p0['code']} 无 {iso} 收盘价")
                continue
            price, qty, cost = s[iso], p0["qty"], p0.get("cost")
            mv = round(qty * price, 2)
            pnl = round(mv - qty * cost, 2) if cost is not None else None
            a["holdings"].append(
                {
                    "code": p0["code"],
                    "name": p0.get("name"),
                    "qty": qty,
                    "price": price,
                    "mv": mv,
                    "cost": cost,
                    "holdPnl": pnl,
                    "holdPnlPct": round(pnl / (qty * cost), 4) if cost else None,
                    "weightPct": None,
                    "holdDays": None,
                    "remark": p0.get("remark"),
                    "dayPnl": None,
                    "derived_price": True,
                }
            )
        mv_sum = round(sum(p["mv"] for p in a["holdings"]), 2)
        a["totalMarketValue"] = mv_sum
        a["totalAsset"] = round(mv_sum + (a["availableFunds"] or 0.0), 2)
        a["positionRatio"] = round(mv_sum / a["totalAsset"], 4) if a["totalAsset"] else None
        snap["accounts"][cn] = a
    snap["checks"]["missing_fields"] = missing
    fail, warn = validate(snap)
    if expect:
        got_map = {cn: a["totalAsset"] for cn, a in snap["accounts"].items()}
        for pair in expect.split(","):
            k, v = pair.split("=")
            cn = ACCOUNTS[k][0]
            got, want = got_map.get(cn), float(v)
            if got is None:
                fail.append(f"{k} 无推算值，无法对平")
                continue
            d = got - want
            print(
                f"  对平 {k} {cn}: 推算 {got:,.2f} vs 账本 {want:,.2f} → 差 {d:+,.2f} "
                f"{'✓' if abs(d) <= TOL_ASSET else '✗'}"
            )
            if abs(d) > TOL_ASSET:
                fail.append(f"{k} 推算与账本 totalAsset 不等（差 {d:+,.2f}）")
        snap["checks"]["reconciled_against"] = "queryPnlSummary.netValueTrend[].totalAsset"
    snap["checks"]["warnings"], snap["checks"]["fail"] = warn, fail
    if not fail:
        finalize(snap)
    print(f"=== {dstr}（derived）===")
    return report(snap, check_only, SNAP_OUT / f"账本快照_{dstr}.json")


def backfill(dates):
    rc = 0
    existing = sorted(p.stem.replace("账本快照_", "") for p in SNAP_OUT.glob("账本快照_*.json"))
    print("已有快照:", "、".join(existing) or "（无）")
    for d in dates:
        p = SNAP_OUT / f"账本快照_{d}.json"
        if not p.exists():
            print(f"FAIL {d} 缺失")
            rc = 1
            continue
        snap = json.loads(p.read_text("utf-8"))
        fail, warn = validate(snap)
        print(
            f"{'PASS' if not fail else 'FAIL'} {d}｜置信度 {snap.get('confidence', '?')}｜"
            f"合计 {snap.get('aggregate', {}).get('totalAsset', '?')}"
        )
        for f in fail:
            print("     FAIL:", f)
            rc = 1
        for w in warn:
            print("     WARN:", w)
    if existing:
        d0 = date.fromisoformat(f"{existing[0][:4]}-{existing[0][4:6]}-{existing[0][6:]}")
        d1 = date.fromisoformat(f"{existing[-1][:4]}-{existing[-1][4:6]}-{existing[-1][6:]}")
        gaps, cur = [], d0 + timedelta(days=1)
        while cur < d1:
            if cur.weekday() < 5 and cur.strftime("%Y%m%d") not in existing:
                gaps.append(cur.strftime("%Y%m%d"))
            cur += timedelta(days=1)
        print("工作日断档（未接 A 股休市表，可能含节假日）:", "、".join(gaps) or "无")
    return rc


def main():
    args = sys.argv[1:]
    check = "--check" in args
    if "--backfill" in args:
        i = args.index("--backfill")
        return backfill([a for a in args[i + 1:] if re.fullmatch(r"\d{8}", a)])
    if "--derive" in args:
        return derive(
            args[args.index("--derive") + 1],
            args[args.index("--from") + 1],
            args[args.index("--prices") + 1],
            args[args.index("--expect") + 1] if "--expect" in args else None,
            check,
        )
    if "--from-excel" in args:
        idx = args.index("--from-excel")
        nxt = args[idx + 1] if idx + 1 < len(args) and not args[idx + 1].startswith("--") else None
        dstr = args[args.index("--date") + 1] if "--date" in args else date.today().strftime("%Y%m%d")
        return build_from_excel(dstr, nxt, check)
    if "--date" in args:
        return build(args[args.index("--date") + 1], check)
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
