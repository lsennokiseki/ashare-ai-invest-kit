#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""daily_prep 扩展模块（配置驱动版）

职责：
  · 步 2：跨账本同名持仓合并 + 负成本保护 + 资金流/昨收反算 + 周/月/年累计
  · 步 4 & 5：大盘指数 + 商品外盘 + 配置驱动高频跟踪台
  · 步 6：逐只除息反算核对
  · 步 9：配置驱动时间出口倒计时 + 待裁决过期天数 + 想买登记簿 T+20 扫描
  · 步 10：档位冲突扫描 + 在架单/豁免表/退出标准结构化提取
  · 精简产物 `复盘核心摘要.md` 生成 + 可选 `--sync-pool`
"""
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
TOOLS_DIR = ROOT / "工具"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import config_loader  # noqa: E402

BOOK_DIR = ROOT / "复盘与计划" / "账本快照"
SNAP_ROOT = ROOT / "数据快照"
HF_CACHE = SNAP_ROOT / "hf_cache"
EXIT_DOC = ROOT / "复盘与计划" / "止盈止损计划" / "持仓退出标准_六类机制总表.md"
WANT_DOC = ROOT / "复盘与计划" / "想买登记簿.md"
POOL_DOC = ROOT / "复盘与计划" / "候选池跟踪清单.md"

ACC_MAP = config_loader.get_account_map()
ACC_REV = {v: k for k, v in ACC_MAP.items()}
NON_TRADE_OPS = ("银证转账", "转入", "转出", "派息", "红利", "利息", "逆回购", "国债回购", "拆出", "拆入", "基金", "扣税")


def _f(v, default=0.0):
    if v is None or v == "":
        return default
    try:
        return float(str(v).replace(",", "").replace("−", "-").strip())
    except Exception:
        return default


def _ymd(s):
    s = str(s).replace("-", "")
    return date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def resolve_prev_trading_day(d, tc_mod, warnings):
    """日历滞后回退保护：优先 trading_calendar，若滞后或未覆盖则扫描账本快照取 < d 最大日"""
    ymd_str = d.strftime("%Y%m%d")
    itd = tc_mod.is_trading_day(d)
    prev = tc_mod.prev_trading_day(d)
    snaps = sorted(
        m.group(1)
        for p in BOOK_DIR.glob("账本快照_*.json")
        for m in [re.match(r"账本快照_(\d{8})\.json$", p.name)]
        if m and m.group(1) < ymd_str
    )
    snap_prev = _ymd(snaps[-1]) if snaps else None
    if itd is None or (snap_prev and snap_prev > prev):
        if snap_prev:
            warnings.append(
                f"日历滞后保护：prev_trading_day 由 {prev.strftime('%Y%m%d')} 修正为账本快照最近日 {snap_prev.strftime('%Y%m%d')}"
            )
            prev = snap_prev
    return prev, itd


def _parse_day_profit_map(dp_obj):
    out = {}
    if not isinstance(dp_obj, dict):
        return out
    plc = dp_obj.get("profitlossCode") or dp_obj
    rows = plc.get("rows") if isinstance(plc, dict) else None
    if not isinstance(rows, list):
        return out
    cols = [str(c).lower() for c in (plc.get("columns") or [])]
    code_idx = next((i for i, c in enumerate(cols) if "code" in c), 0)
    pnl_idx = next((i for i, c in enumerate(cols) if "profit" in c or "pnl" in c), 2)
    for r in rows:
        if isinstance(r, list) and len(r) > max(code_idx, pnl_idx):
            code = re.sub(r"^(sh|sz|bj)", "", str(r[code_idx]).strip().lower())
            out[code] = out.get(code, 0.0) + _f(r[pnl_idx], 0.0)
        elif isinstance(r, dict):
            code = re.sub(r"^(sh|sz|bj)", "", str(r.get("code") or r.get("stockCode") or "").lower().strip())
            if code:
                out[code] = out.get(code, 0.0) + _f(r.get("dayProfit") or r.get("profit"), 0.0)
    return out


def _extract_trades(history_list, target_ymd):
    trades = []
    net_inflow = {}
    if not isinstance(history_list, list):
        return trades, net_inflow
    for item in history_list:
        if not isinstance(item, dict):
            continue
        dt = str(item.get("date") or item.get("tradeDate") or item.get("opDate") or "").replace("-", "")[:8]
        if dt and dt != target_ymd:
            continue
        op = str(item.get("opName") or item.get("businessName") or "").strip()
        if any(k in op for k in NON_TRADE_OPS):
            continue
        is_buy = "买" in op
        is_sell = "卖" in op
        if not (is_buy or is_sell):
            continue
        code = re.sub(r"^(sh|sz|bj)", "", str(item.get("code") or item.get("stockCode") or "").lower().strip())
        amt = abs(_f(item.get("entryMoney") or item.get("amount"), 0.0))
        fee = abs(_f(item.get("feeTotal") or item.get("commission"), 0.0))
        signed = (amt + fee) if is_buy else -(amt - fee)
        trades.append(
            {
                "code": code,
                "name": item.get("name") or item.get("stockName") or "",
                "op": op,
                "price": _f(item.get("entryPrice") or item.get("price"), 0.0),
                "count": _f(item.get("entryCount") or item.get("count"), 0.0),
                "money": amt,
                "fee": fee,
                "signed_inflow": round(signed, 2),
            }
        )
        if code:
            net_inflow[code] = round(net_inflow.get(code, 0.0) + signed, 2)
    return trades, net_inflow


def _extract_pnl_summary_day(ps_obj, target_ymd):
    if not isinstance(ps_obj, dict):
        return None, None
    daily = ps_obj.get("daily") or ps_obj.get("list") or ps_obj.get("rows") or []
    day_pnl = ps_obj.get("dailyProfitLoss")
    prev_ta = ps_obj.get("prevTotalAsset")
    if isinstance(daily, list) and daily:
        sorted_d = sorted(
            [x for x in daily if isinstance(x, dict)],
            key=lambda x: str(x.get("date") or x.get("tradeDate") or "").replace("-", ""),
        )
        for i, row in enumerate(sorted_d):
            dt = str(row.get("date") or row.get("tradeDate") or "").replace("-", "")[:8]
            if dt == target_ymd:
                if day_pnl is None:
                    day_pnl = row.get("dailyProfitLoss")
                if prev_ta is None and i > 0:
                    prev_ta = sorted_d[i - 1].get("totalAsset")
                break
        if prev_ta is None:
            prev_rows = [r for r in sorted_d if str(r.get("date") or "").replace("-", "")[:8] < target_ymd]
            if prev_rows:
                prev_ta = prev_rows[-1].get("totalAsset")
    return (_f(day_pnl) if day_pnl is not None else None), (_f(prev_ta) if prev_ta is not None else None)


def _sum_calendar(raw_cal, target_ymd, day_pnl_by_acc, acc_map, warnings):
    """从 day_calendar / month_calendar 累加全部配置账本的周/月/年累计"""
    d = _ymd(target_ymd)
    week_start = (d - timedelta(days=d.weekday())).strftime("%Y%m%d")
    month_prefix = target_ymd[:6]
    year_prefix = target_ymd[:4]

    day_cal = (raw_cal or {}).get("day_calendar") or {}
    mon_cal = (raw_cal or {}).get("month_calendar") or {}

    week_by_acc, month_by_acc, year_by_acc = {}, {}, {}
    day_included = {}

    for acc, cn_acc in acc_map.items():
        dc = day_cal.get(acc) or {}
        days_list = dc.get("days") or dc.get("list") or dc.get("rows") or (dc if isinstance(dc, list) else [])
        w_sum, m_sum, has_today = 0.0, 0.0, False
        for item in days_list:
            if not isinstance(item, dict):
                continue
            dt = str(item.get("date") or item.get("tradeDate") or "").replace("-", "")[:8]
            if not dt or dt > target_ymd:
                continue
            val = _f(item.get("profit") if "profit" in item else item.get("dailyProfitLoss"), 0.0)
            if dt == target_ymd:
                has_today = True
            if dt >= week_start:
                w_sum += val
            if dt.startswith(month_prefix):
                m_sum += val
        if not has_today and day_pnl_by_acc.get(acc) is not None:
            w_sum += day_pnl_by_acc[acc]
            m_sum += day_pnl_by_acc[acc]
            warnings.append(f"步 2 日历防漏加：{cn_acc} day_calendar 尚未包含 {target_ymd}，已补加当日盈亏")
        day_included[acc] = has_today
        week_by_acc[cn_acc] = round(w_sum, 2)
        month_by_acc[cn_acc] = round(m_sum, 2)

        mc = mon_cal.get(acc) or {}
        mon_list = mc.get("months") or mc.get("list") or mc.get("rows") or (mc if isinstance(mc, list) else [])
        y_sum, has_cur_mon = 0.0, False
        for item in mon_list:
            if not isinstance(item, dict):
                continue
            ym = str(item.get("month") or item.get("date") or "").replace("-", "")[:6]
            if not ym or not ym.startswith(year_prefix) or ym > month_prefix:
                continue
            val = _f(item.get("profit") if "profit" in item else item.get("monthProfit"), 0.0)
            if ym == month_prefix:
                has_cur_mon = True
                if not has_today:
                    val = m_sum
            y_sum += val
        if not has_cur_mon:
            y_sum += m_sum
        year_by_acc[cn_acc] = round(y_sum, 2)

    return {
        "week": round(sum(week_by_acc.values()), 2),
        "month": round(sum(month_by_acc.values()), 2),
        "year": round(sum(year_by_acc.values()), 2),
        "week_by_acc": week_by_acc,
        "month_by_acc": month_by_acc,
        "year_by_acc": year_by_acc,
        "day_included_in_calendar": day_included,
    }


def _norm_qcode(code):
    c = str(code or "").strip()
    return ("sh" if (c.startswith(("5", "6")) or c[:2] == "68") else "sz") + c


# ---------------- 步 2：账本快照 + 合并 + 反算 ----------------
def load_portfolio_step2(d, prev_d, quotes, warnings):
    """返回 (portfolio_dict, merged_holdings_by_code, trades_all, conflicts_step2)"""
    cfg = config_loader.load_config()
    accounts_cfg = config_loader.get_accounts(cfg)
    acc_map = config_loader.get_account_map(cfg)
    reserve_floor = config_loader.get_cash_floor_yuan(cfg)
    data_mode = config_loader.get_data_mode(cfg)

    ymd_str = d.strftime("%Y%m%d")
    prev_str = prev_d.strftime("%Y%m%d")
    book_fp = BOOK_DIR / f"账本快照_{ymd_str}.json"
    prev_fp = BOOK_DIR / f"账本快照_{prev_str}.json"
    pnl_fp = SNAP_ROOT / ymd_str / "pnl_calendar_raw.json"

    conflicts = []
    if not book_fp.exists():
        warnings.append(f"步 2：缺少当日账本快照 {book_fp.relative_to(ROOT)} → portfolio 置 null")
        return {"total_asset": None, "cash": None, "day_pnl": None, "accounts": None}, {}, [], conflicts

    cur_book = json.loads(book_fp.read_text(encoding="utf-8"))
    prev_book = json.loads(prev_fp.read_text(encoding="utf-8")) if prev_fp.exists() else None
    raw_pnl = json.loads(pnl_fp.read_text(encoding="utf-8")) if pnl_fp.exists() else None
    if prev_book is None:
        warnings.append("步 2：无上一交易日账本快照 → 回退使用行情昨收（prev_close）计算当日盈亏")
    elif raw_pnl is None and data_mode == "mcp":
        warnings.append(f"步 2：缺少 数据快照/{ymd_str}/pnl_calendar_raw.json → 降级从当日/上日账本快照市值差推算")

    accounts_out = {}
    merged = {}
    trades_all = []
    day_pnl_by_acc = {}
    prev_ta_by_acc = {}

    for acc_cfg in accounts_cfg:
        code_acc = str(acc_cfg.get("code") or "").strip()
        if not code_acc:
            continue
        cn_acc = str(acc_cfg.get("name") or code_acc).strip()
        has_dp_api = bool(acc_cfg.get("has_day_profit_api"))

        acc_data = (cur_book.get("accounts") or {}).get(cn_acc) or {}
        prev_acc = ((prev_book or {}).get("accounts") or {}).get(cn_acc) or {}
        prev_hmap = {h["code"]: h for h in (prev_acc.get("holdings") or [])}

        # 当日成交
        hist = ((raw_pnl or {}).get("money_history") or {}).get(code_acc) or []
        acc_trades, net_inflow = _extract_trades(hist, ymd_str)
        for t in acc_trades:
            t["account"] = cn_acc
            trades_all.append(t)

        # pnl_summary 对平基准
        ps_obj = ((raw_pnl or {}).get("pnl_summary") or {}).get(code_acc)
        ps_day_pnl, ps_prev_ta = _extract_pnl_summary_day(ps_obj, ymd_str)
        prev_ta_by_acc[code_acc] = ps_prev_ta if ps_prev_ta is not None else prev_acc.get("totalAsset")

        # 逐只当日盈亏
        holding_day_pnl = {}
        if has_dp_api and raw_pnl and (raw_pnl.get("day_profit") or {}).get(code_acc):
            dp_map = _parse_day_profit_map(raw_pnl["day_profit"][code_acc])
            for h in acc_data.get("holdings") or []:
                holding_day_pnl[h["code"]] = round(dp_map.get(h["code"], 0.0), 2)
        else:
            for h in acc_data.get("holdings") or []:
                c = h["code"]
                if prev_book is not None and c in prev_hmap:
                    prev_mv = _f(prev_hmap[c].get("mv"), 0.0)
                    holding_day_pnl[c] = round(_f(h.get("mv")) - prev_mv - net_inflow.get(c, 0.0), 2)
                else:
                    # 首次运行或无上日快照时：回退用腾讯行情昨收算当日盈亏
                    q = (quotes or {}).get(_norm_qcode(c)) or {}
                    pc = q.get("prev_close")
                    px = q.get("price") if q.get("price") is not None else _f(h.get("price"))
                    if pc:
                        holding_day_pnl[c] = round((_f(px) - _f(pc)) * _f(h.get("qty")), 2)
                    else:
                        holding_day_pnl[c] = 0.0

            calc_sum = round(sum(holding_day_pnl.values()), 2)
            if ps_day_pnl is not None and abs(calc_sum - ps_day_pnl) > 0.5:
                verified = (ps_obj or {}).get("holdingDayPnlVerified")
                if isinstance(verified, dict) and abs(sum(verified.values()) - ps_day_pnl) <= 0.5:
                    holding_day_pnl = {k: round(_f(v), 2) for k, v in verified.items()}
                    warnings.append(
                        f"步 2：{cn_acc} 上日快照含盘中价/漂移（市值差 {calc_sum:+.2f} vs pnl_summary {ps_day_pnl:+.2f}），"
                        "已采用 pnl_summary 核验分拆对平"
                    )
                elif not acc_trades:
                    pc_map = {}
                    ok_all = True
                    for h in acc_data.get("holdings") or []:
                        c = h["code"]
                        q = (quotes or {}).get(_norm_qcode(c)) or {}
                        pc = q.get("prev_close")
                        if pc:
                            pc_map[c] = round((_f(h.get("price")) - _f(pc)) * _f(h.get("qty")), 2)
                        else:
                            ok_all = False
                    if ok_all and abs(sum(pc_map.values()) - ps_day_pnl) <= 0.5:
                        holding_day_pnl = pc_map
                        warnings.append(
                            f"步 2：{cn_acc} 上日快照市值差（{calc_sum:+.2f}）与 pnl_summary（{ps_day_pnl:+.2f}）不平，"
                            "已用正式昨收复算对平"
                        )
                    else:
                        conflicts.append(
                            {
                                "type": "pnl_mismatch",
                                "account": cn_acc,
                                "detail": f"{cn_acc} 反算盈亏 {calc_sum:+.2f} 与 pnl_summary {ps_day_pnl:+.2f} 差 {calc_sum - ps_day_pnl:+.2f}",
                            }
                        )
                else:
                    conflicts.append(
                        {
                            "type": "pnl_mismatch",
                            "account": cn_acc,
                            "detail": f"{cn_acc} 反算盈亏 {calc_sum:+.2f} 与 pnl_summary {ps_day_pnl:+.2f} 差 {calc_sum - ps_day_pnl:+.2f}",
                        }
                    )

        acc_day_pnl = round(ps_day_pnl if ps_day_pnl is not None else sum(holding_day_pnl.values()), 2)
        day_pnl_by_acc[code_acc] = acc_day_pnl

        accounts_out[cn_acc] = {
            "code": code_acc,
            "id": acc_data.get("id"),
            "param": acc_data.get("param"),
            "lastSyncTime": acc_data.get("lastSyncTime"),
            "totalAsset": round(_f(acc_data.get("totalAsset")), 4),
            "totalMarketValue": round(_f(acc_data.get("totalMarketValue")), 2),
            "availableFunds": round(_f(acc_data.get("availableFunds")), 4),
            "positionRatio": acc_data.get("positionRatio"),
            "dayPnl": acc_day_pnl,
            "holdings_count": len(acc_data.get("holdings") or []),
            "holdings_brief": [
                {
                    "code": h["code"],
                    "name": h["name"],
                    "qty": int(_f(h["qty"])),
                    "mv": round(_f(h["mv"]), 2),
                    "cost": h["cost"],
                    "dayPnl": holding_day_pnl.get(h["code"], 0.0),
                }
                for h in (acc_data.get("holdings") or [])
            ],
        }

        for h in acc_data.get("holdings") or []:
            c = h["code"]
            qty = _f(h.get("qty"))
            cost = _f(h.get("cost"))
            mv = _f(h.get("mv"))
            hpnl = _f(h.get("holdPnl"))
            dpnl = holding_day_pnl.get(c, 0.0)
            if c not in merged:
                merged[c] = {
                    "code": c,
                    "name": h.get("name"),
                    "qty": qty,
                    "cost_sum": qty * cost,
                    "mv": mv,
                    "hold_pnl": hpnl,
                    "day_pnl": dpnl,
                    "price": _f(h.get("price")),
                    "cost_negative": bool(cost < 0 or h.get("cost_negative")),
                    "accounts": [{"account": cn_acc, "qty": int(qty), "cost": cost, "mv": round(mv, 2), "day_pnl": dpnl}],
                }
            else:
                m = merged[c]
                m["qty"] += qty
                m["cost_sum"] += qty * cost
                m["mv"] += mv
                m["hold_pnl"] += hpnl
                m["day_pnl"] += dpnl
                m["cost_negative"] = m["cost_negative"] or bool(cost < 0 or h.get("cost_negative"))
                m["accounts"].append({"account": cn_acc, "qty": int(qty), "cost": cost, "mv": round(mv, 2), "day_pnl": dpnl})

    total_asset = round(sum(a["totalAsset"] for a in accounts_out.values()), 2)
    total_mv = round(sum(a["totalMarketValue"] for a in accounts_out.values()), 2)
    total_cash = round(sum(a["availableFunds"] for a in accounts_out.values()), 2)
    total_day_pnl = round(sum(day_pnl_by_acc.values()), 2)
    prev_total_asset = (
        round(sum(_f(v) for v in prev_ta_by_acc.values()), 2)
        if prev_ta_by_acc and all(v is not None for v in prev_ta_by_acc.values())
        else round(total_asset - total_day_pnl, 2)
    )
    prev_mv = round(total_mv - total_day_pnl - sum(t["signed_inflow"] for t in trades_all), 2)

    for c, m in merged.items():
        m["qty"] = int(round(m["qty"]))
        m["mv"] = round(m["mv"], 2)
        m["hold_pnl"] = round(m["hold_pnl"], 2)
        m["day_pnl"] = round(m["day_pnl"], 2)
        m["cost"] = round(m["cost_sum"] / m["qty"], 4) if m["qty"] else 0.0
        m["weight_pct"] = round(m["mv"] / total_asset * 100, 2) if total_asset else None
        if m["cost_negative"] or m["cost"] <= 0:
            m["hold_pnl_pct"] = None
        else:
            cost_basis = m["qty"] * m["cost"]
            m["hold_pnl_pct"] = round(m["hold_pnl"] / cost_basis * 100, 2) if cost_basis else None
        m.pop("cost_sum", None)

    cal = _sum_calendar(raw_pnl, ymd_str, day_pnl_by_acc, acc_map, warnings) if raw_pnl else None

    red_cnt = sum(1 for m in merged.values() if m["day_pnl"] > 0.005)
    flat_cnt = sum(1 for m in merged.values() if abs(m["day_pnl"]) <= 0.005)
    green_cnt = sum(1 for m in merged.values() if m["day_pnl"] < -0.005)

    portfolio = {
        "data_mode": data_mode,
        "book_source": cur_book.get("source"),
        "total_asset": total_asset,
        "total_asset_exact": round(sum(a["totalAsset"] for a in accounts_out.values()), 4),
        "total_market_value": total_mv,
        "position_ratio_pct": round(total_mv / total_asset * 100, 2) if total_asset else None,
        "cash": total_cash,
        "cash_exact": round(sum(a["availableFunds"] for a in accounts_out.values()), 4),
        "cash_ratio_pct": round(total_cash / total_asset * 100, 2) if total_asset else None,
        "dry_powder": round(max(0.0, total_cash - reserve_floor), 2),
        "reserve_floor": reserve_floor,
        "day_pnl": total_day_pnl,
        "day_pnl_by_acc": {acc_map.get(k, k): v for k, v in day_pnl_by_acc.items()},
        "prev_total_asset": prev_total_asset,
        "prev_market_value": prev_mv,
        "day_return_asset_pct": round(total_day_pnl / prev_total_asset * 100, 2) if prev_total_asset else None,
        "day_return_stock_pct": round(total_day_pnl / prev_mv * 100, 2) if prev_mv else None,
        "total_hold_pnl": round(sum(m["hold_pnl"] for m in merged.values()), 2),
        "breadth": {"red": red_cnt, "flat": flat_cnt, "green": green_cnt, "total": len(merged)},
        "trades_count": len(trades_all),
        "trades": trades_all,
        "calendar": cal,
        "accounts": accounts_out,
        "book_snapshot": str(book_fp.relative_to(ROOT)),
        "prev_book_snapshot": str(prev_fp.relative_to(ROOT)) if prev_fp.exists() else None,
        "pnl_raw_file": str(pnl_fp.relative_to(ROOT)) if pnl_fp.exists() else None,
    }
    return portfolio, merged, trades_all, conflicts


# ---------------- 步 4 & 5：大盘指数 + 配置驱动高频跟踪台 ----------------
def _read_hf_json(ymd_str, filename):
    for p in (SNAP_ROOT / ymd_str / filename, HF_CACHE / filename):
        if p.exists():
            try:
                j = json.loads(p.read_text(encoding="utf-8"))
                rows = j.get("rows") or []
                latest_dt = rows[1][0] if len(rows) > 1 and isinstance(rows[1], list) else j.get("fetched_date")
                raw_val = j.get("value")
                if raw_val is None and len(rows) > 1 and isinstance(rows[1], list) and len(rows[1]) > 1:
                    raw_val = rows[1][1]
                val = _f(raw_val, None)
                if val is None:
                    continue
                return {
                    "value": val,
                    "raw": raw_val,
                    "date": latest_dt,
                    "fetched_date": j.get("fetched_date"),
                    "freq": j.get("freq"),
                    "unit": j.get("unit"),
                    "src": "当日 iFinD" if p.parent.name == ymd_str else "iFinD 缓存",
                }
            except Exception:
                pass
    return None


def _fetch_sina_commodities(symbols):
    import fetch
    syms = list(dict.fromkeys([s for s in symbols if s] + fetch.COMMODITY_SINA.split(",")))
    raw = fetch.http(
        "https://hq.sinajs.cn/list=" + ",".join(syms),
        headers={"Referer": "https://finance.sina.com.cn"},
        enc="gbk",
    )
    comm = {}
    for line in raw.strip().split("\n"):
        m = re.match(r'var hq_str_(\w+)="(.*)";', line.strip())
        if m:
            comm[m.group(1)] = m.group(2).split(",")[:12]
    brent_daily = []
    if "hf_OIL" in syms:
        try:
            u = (
                "https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_BR=/"
                "GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=OIL"
            )
            t = fetch.http(u)
            m = re.search(r"\((.*)\)", t, re.S)
            brent_daily = json.loads(m.group(1))[-5:] if m else []
        except Exception:
            pass
    return comm, brent_daily


def load_index_and_nine_groups(d, alu_tq, offline, warnings):
    cfg = config_loader.load_config()
    hf_cfg = config_loader.get_hf_monitor(cfg)
    integrations = config_loader.get_integrations(cfg)
    groups_cfg = hf_cfg.get("groups") or []

    ymd_str = d.strftime("%Y%m%d")
    day_dir = SNAP_ROOT / ymd_str
    idx_files = sorted(day_dir.glob("index_*.json")) if day_dir.exists() else []
    idx_data = None
    idx_file_rel = None
    if idx_files:
        idx_file_rel = str(idx_files[-1].relative_to(ROOT))
        idx_data = json.loads(idx_files[-1].read_text(encoding="utf-8"))
    elif not offline:
        try:
            import fetch
            idx = fetch.tencent_quote(list(fetch.INDEX_CODES.keys()))
            sina_syms = [g.get("symbol") for g in groups_cfg if g.get("source") == "sina_futures" and g.get("symbol")]
            com, brent_daily = _fetch_sina_commodities(sina_syms)
            day_dir.mkdir(parents=True, exist_ok=True)
            fp = day_dir / f"index_{datetime.now().strftime('%H%M%S')}.json"
            idx_data = {
                "fetched_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "index": idx,
                "commodity": com,
                "brent_daily": brent_daily,
            }
            fp.write_text(json.dumps(idx_data, ensure_ascii=False, indent=1), encoding="utf-8")
            idx_file_rel = str(fp.relative_to(ROOT))
        except Exception as e:
            warnings.append(f"步 4 指数/商品取数失败（{type(e).__name__}: {str(e)[:60]}）")

    idx_map = (idx_data or {}).get("index") or {}
    com_map = (idx_data or {}).get("commodity") or {}

    def _com_px(key):
        v = com_map.get(key)
        if isinstance(v, dict):
            return _f(v.get("price"), None)
        if isinstance(v, list):
            if str(key).startswith("hf_"):
                return _f(v[0], None) if v else None
            # nf_* 国内期货：index 8 为最新价，兼容 8 列旧缓存取 index 6 或 5
            for idx_i in (8, 6, 5):
                if len(v) > idx_i:
                    val = _f(v[idx_i], None)
                    if val is not None and val > 0:
                        return val
        return None

    al0 = _com_px("nf_AL0")
    ao0 = _com_px("nf_AO0")
    lc0 = _com_px("nf_LC0")
    au0 = _com_px("nf_AU0")
    cu0 = _com_px("nf_CU0")
    brent_rt = _com_px("hf_OIL")
    brent_daily = (idx_data or {}).get("brent_daily") or []
    brent_closed = [r for r in brent_daily if isinstance(r, dict) and str(r.get("date", "")) < d.isoformat()]
    brent_pick = brent_closed[-1] if brent_closed else (brent_daily[-1] if brent_daily else None)
    brent_prev = _f(brent_pick.get("close"), None) if isinstance(brent_pick, dict) else None
    brent_prev_dt = brent_pick.get("date") if isinstance(brent_pick, dict) else None

    nine_groups = []
    ifind_on = bool(integrations.get("ifind_enabled"))
    fetched_ts = (idx_data or {}).get("fetched_at", "")[:16]

    for g in groups_cfg:
        no = str(g.get("no") or "")
        name = str(g.get("name") or "")
        source = str(g.get("source") or "sina_futures")
        sym = str(g.get("symbol") or "")
        target = str(g.get("target") or "")
        st_def = str(g.get("status_default") or "观察")

        if source == "sina_futures":
            if sym == "hf_OIL":
                if brent_prev and brent_rt:
                    val_s = f"日K收 {brent_prev:.2f}（实时 {brent_rt:.2f}）"
                    dt_s = f"日K {brent_prev_dt or d.isoformat()} / 实时 {fetched_ts}"
                elif brent_rt:
                    val_s = f"{brent_rt:.2f}"
                    dt_s = f"新浪外盘 {fetched_ts or d.isoformat()}"
                else:
                    val_s = "未取到"
                    dt_s = "未取到"
            else:
                px = _com_px(sym)
                if px is not None:
                    val_s = f"{px:,.2f}" if px < 1000 else f"{px:,.0f}"
                    dt_s = f"{d.isoformat()} 新浪期货（{sym}）"
                else:
                    val_s = "未取到"
                    dt_s = "未取到"
            nine_groups.append(
                {"no": no, "name": name, "value": val_s, "date": dt_s, "target": target, "status": st_def}
            )
        elif source == "ifind":
            slug_nm = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", sym).strip("_")[:48] + ".json"
            cache_fn = g.get("cache_file") or slug_nm
            hf_obj = _read_hf_json(ymd_str, cache_fn)
            if hf_obj:
                v = hf_obj["value"]
                val_s = f"{v:,.2f}" if abs(v) < 1000 else f"{v:,.0f}"
                dt_s = f"{hf_obj['date']} · {hf_obj['src']}"
                st_s = st_def
            elif ifind_on:
                val_s = "未取到"
                dt_s = "未取到"
                st_s = st_def
            else:
                val_s = "未启用 iFinD（可选）"
                dt_s = "可在 workspace_config.json 启用"
                st_s = "未启用"
            nine_groups.append(
                {"no": no, "name": name, "value": val_s, "date": dt_s, "target": target, "status": st_s}
            )

    fit_spread = round(al0 - 1.93 * ao0, 2) if (al0 and ao0) else None

    return {
        "index_file": idx_file_rel,
        "indices": idx_map,
        "commodities": {
            "AL0": al0,
            "AO0": ao0,
            "LC0": lc0,
            "AU0": au0,
            "CU0": cu0,
            "brent_prev_close": brent_prev,
            "brent_realtime": brent_rt,
            "alu_fit_spread": fit_spread,
        },
        "nine_groups": nine_groups,
        "scfi": None,
    }


# ---------------- 步 6：逐只除息反算核对 ----------------
def check_ex_dividend(positions, quotes, trades_all, warnings):
    trade_codes = {t["code"] for t in trades_all}
    suspects = []
    for p in positions:
        code = p.get("code")
        qty = p.get("qty")
        px = p.get("price")
        dpnl = p.get("day_pnl")
        if not (code and qty and px is not None and dpnl is not None):
            p["ex_div"] = {"status": "skip", "note": "缺价格或盈亏"}
            continue
        q = (quotes or {}).get(_norm_qcode(code)) or {}
        pc = q.get("prev_close")
        if code in trade_codes:
            p["ex_div"] = {"status": "has_trade", "note": "当日有成交，按分段公式核对"}
            continue
        implied_pc = round(px - (dpnl / qty), 4)
        if pc is None:
            p["ex_div"] = {"status": "no_prev_close", "implied_prev_close": implied_pc, "note": "无昨收参照"}
            continue
        diff = round(abs(implied_pc - pc), 4)
        if diff > 0.02:
            p["ex_div"] = {
                "status": "suspect",
                "implied_prev_close": implied_pc,
                "prev_close": pc,
                "diff": diff,
                "note": f"疑似除息（反算昨收 {implied_pc} vs 正式昨收 {pc}，差 {diff}）",
            }
            suspects.append(f"{p['id']} {p['name']}（差 {diff}）")
        else:
            p["ex_div"] = {
                "status": "ok",
                "implied_prev_close": implied_pc,
                "prev_close": pc,
                "diff": diff,
                "note": "无除息",
            }
    if suspects:
        warnings.append("步 6 疑似除息（需跑 fuyao.py div 核实并平移触发位）：" + "、".join(suspects))
    return suspects


# ---------------- 步 9：时间出口 + 待裁决过期 + 想买 T+20 ----------------
def scan_deadlines_step9(d, pool_path, warnings):
    # 1. 按 workspace_config.json -> time_exits 动态计算
    time_exits = {}
    for te in config_loader.get_time_exits():
        key = str(te.get("key") or "").strip()
        td_str = str(te.get("target_date") or "").strip()
        if not key or not td_str:
            continue
        try:
            td = _ymd(td_str)
        except Exception:
            continue
        cal_days = (td - d).days
        time_exits[key] = {
            "key": key,
            "sid": te.get("sid", ""),
            "name": te.get("name", ""),
            "code": te.get("code", ""),
            "target_date": td_str,
            "review_price": te.get("review_price"),
            "target_price": te.get("target_price"),
            "note": te.get("note", ""),
            "calendar_days": cal_days,
            "trading_days_est": round(cal_days * 5 / 7),
        }

    # 2. 待裁决登记（候选池 §〇之二）
    expired, active_rulings = [], []
    if pool_path.exists():
        txt = pool_path.read_text(encoding="utf-8")
        i = txt.find("## 〇之二、")
        j = txt.find("## 〇之三、", i + 1) if i >= 0 else -1
        sec = txt[i:j if j > 0 else len(txt)] if i >= 0 else ""
        for line in sec.splitlines():
            s = line.strip()
            if not s.startswith("|") or s.startswith("|:") or s.startswith("| 事项"):
                continue
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) < 5:
                continue
            item_raw, due_raw, status_raw, exp_raw, impact_raw = cols[:5]
            if "~~" in item_raw or any(k in exp_raw for k in ("已裁决", "已关闭", "已顺延", "已结案")) or any(k in status_raw for k in ("已裁决", "已关闭", "已结案")):
                continue
            item_clean = re.sub(r"[*`]", "", item_raw).strip()
            m_to = re.search(r"至\s*≈?\s*(\d{4}-)?(\d{2}-\d{2})", due_raw)
            m_ymd = re.findall(r"(\d{4})-(\d{2})-(\d{2})", due_raw)
            due_dt = None
            if m_to:
                yr = int(m_to.group(1)[:-1]) if m_to.group(1) else d.year
                mm, dd = map(int, m_to.group(2).split("-"))
                due_dt = date(yr, mm, dd)
            elif m_ymd:
                due_dt = date(int(m_ymd[0][0]), int(m_ymd[0][1]), int(m_ymd[0][2]))
            if due_dt is None:
                continue
            diff = (d - due_dt).days
            rec = {
                "item": item_clean,
                "due_date": due_dt.isoformat(),
                "due_raw": re.sub(r"[*`]", "", due_raw),
                "status": re.sub(r"[*`]", "", status_raw)[:120],
                "impact": re.sub(r"[*`]", "", impact_raw)[:80],
            }
            if diff > 0:
                rec["overdue_days"] = diff
                expired.append(rec)
            else:
                rec["days_left"] = -diff
                active_rulings.append(rec)

    # 3. 想买登记簿 T+20 到期扫描
    want_due, want_upcoming = [], []
    if WANT_DOC.exists():
        txt = WANT_DOC.read_text(encoding="utf-8")
        i = txt.find("## 三、")
        j = txt.find("## 四、", i + 1) if i >= 0 else -1
        sec = txt[i:j if j > 0 else len(txt)] if i >= 0 else ""
        for line in sec.splitlines():
            s = line.strip()
            if not s.startswith("|") or s.startswith("|:") or s.startswith("| 编号"):
                continue
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) < 13:
                continue
            did = re.sub(r"[*`]", "", cols[0])
            target = re.sub(r"[*`]", "", cols[2])
            review_col = cols[11]
            res_col = cols[12]
            if "⏳" not in res_col and "待回看" not in res_col:
                continue
            m = re.search(r"(\d{4})-(\d{2})-(\d{2})", review_col)
            if not m:
                continue
            rd = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            rec = {"id": did, "target": target, "review_date": rd.isoformat(), "days_left": (rd - d).days}
            if rd <= d:
                want_due.append(rec)
            elif (rd - d).days <= 7:
                want_upcoming.append(rec)

    return {
        "time_exits": time_exits,
        "expired": expired,
        "active_rulings": active_rulings,
        "want_to_buy_due": want_due,
        "want_to_buy_upcoming": want_upcoming,
    }


# ---------------- 步 10：档位冲突扫描 + 在架单/豁免/退出标准提取 ----------------
def scan_conflicts_and_extract_docs(positions, plan_text, step2_conflicts):
    conflicts = list(step2_conflicts or [])
    near_5pct = []
    for p in positions:
        for l in p.get("legs") or []:
            dp = l.get("distance_pct")
            if dp is None or l.get("used"):
                continue
            if abs(dp) <= 5.0 and not l.get("hit"):
                near_5pct.append(
                    {
                        "id": p["id"],
                        "name": p["name"],
                        "code": p["code"],
                        "price": p["price"],
                        "leg": l["leg"],
                        "leg_price": l["price"],
                        "distance_pct": dp,
                    }
                )
            if l.get("hit") and not l.get("used"):
                conflicts.append(
                    {
                        "type": "leg_hit_unused",
                        "id": p["id"],
                        "detail": f"{p['id']} {p['name']} 现价 {p['price']} 已触及 {l['leg']}({l['price']})，须核查授权/执行状态",
                    }
                )

    # 提取在架单 §二
    on_book = []
    i2 = plan_text.find("## 二、")
    j2 = plan_text.find("## 三、", i2 + 1) if i2 >= 0 else -1
    sec2 = plan_text[i2:j2 if j2 > 0 else len(plan_text)] if i2 >= 0 else ""
    for line in sec2.splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("|:") or "编号" in s[:20] or "标的" in s[:20]:
            continue
        cols = [re.sub(r"[*`]", "", c).strip() for c in s.strip("|").split("|")]
        if len(cols) >= 4:
            on_book.append(cols)

    # 提取豁免表 §三之五
    exemptions = []
    i35 = plan_text.find("## 三之五")
    if i35 < 0:
        i35 = plan_text.find("### 3.5")
    j35 = plan_text.find("## 四、", i35 + 1) if i35 >= 0 else -1
    sec35 = plan_text[i35:j35 if j35 > 0 else len(plan_text)] if i35 >= 0 else ""
    for line in sec35.splitlines():
        s = line.strip()
        if not s.startswith("|") or s.startswith("|:") or "豁-" not in s:
            continue
        cols = [re.sub(r"[*`]", "", c).strip() for c in s.strip("|").split("|")]
        if len(cols) >= 4:
            exemptions.append(cols)

    # 提取退出标准总表 §二
    exit_standards = {}
    if EXIT_DOC.exists():
        etxt = EXIT_DOC.read_text(encoding="utf-8")
        ie = etxt.find("## 二、")
        je = etxt.find("## 三、", ie + 1) if ie >= 0 else -1
        esec = etxt[ie:je if je > 0 else len(etxt)] if ie >= 0 else ""
        for line in esec.splitlines():
            s = line.strip()
            if not s.startswith("|") or s.startswith("|:") or "标的（编号）" in s:
                continue
            cols = [c.strip() for c in s.strip("|").split("|")]
            if len(cols) >= 5:
                m = re.search(r"`([A-Z]{2})`", cols[0])
                if m:
                    sid = m.group(1)
                    exit_standards[sid] = {
                        "target": re.sub(r"<br>|[*`]", " ", cols[0]).strip(),
                        "logic": re.sub(r"[*`]", "", cols[1]),
                        "falsify": re.sub(r"[*`]", "", cols[2]),
                        "price_legs": re.sub(r"[*`]", "", cols[3]),
                        "time_exit": re.sub(r"[*`]", "", cols[4]),
                    }

    return {
        "conflicts": conflicts,
        "near_5pct": near_5pct,
        "on_book_orders_rows": on_book,
        "exemptions_rows": exemptions,
        "exit_standards": exit_standards,
    }


# ---------------- 精简产物：复盘核心摘要.md ----------------
def render_core_summary(doc):
    m = doc["meta"]
    pf = doc.get("portfolio") or {}
    ind = doc.get("industry") or {}
    dl = doc.get("deadlines") or {}
    ext = doc.get("plan_extract") or {}
    pos = doc.get("positions") or []
    cands = doc.get("candidates") or []
    ds = f"{m['date'][:4]}-{m['date'][4:6]}-{m['date'][6:]}"
    floor_wan = (pf.get("reserve_floor") or config_loader.get_cash_floor_yuan()) / 10000.0

    L = [f"# 复盘核心摘要 {ds}"]
    # 1. 元数据与冲突灯
    accs = pf.get("accounts") or {}
    sync_str = "｜".join(f"{k}:{v.get('lastSyncTime') or '手工'}" for k, v in accs.items())
    q_src = m["sources"].get("quote_file") or m["sources"].get("quote") or "未取"
    ex_sus = [p["id"] for p in pos if (p.get("ex_div") or {}).get("status") == "suspect"]
    confs = doc.get("conflicts") or []
    L.append("## 1. 元数据与冲突灯")
    L.append(f"- 同步：{sync_str or '无'}｜行情：`{q_src}`（ts `{m['sources'].get('quote_ts') or '—'}`）")
    L.append(
        f"- 成交：{pf.get('trades_count', 0)} 笔｜除息核对：{'无异常' if not ex_sus else '⚠️ 疑似除息 ' + '、'.join(ex_sus)}｜"
        f"冲突：{'无冲突' if not confs else f'⚠️ {len(confs)} 条：' + '；'.join(c['detail'] for c in confs[:3])}"
    )

    # 2. 组合总览与资金分层
    L.append("## 2. 组合总览与资金分层")
    if pf.get("total_asset") is not None:
        b = pf.get("breadth") or {}
        cal = pf.get("calendar") or {}
        acc_cash = " + ".join(f"{k} {v['availableFunds']:,.2f}" for k, v in accs.items())
        acc_pnl = " / ".join(f"{k} {v:+,.2f}" for k, v in (pf.get("day_pnl_by_acc") or {}).items())
        L.append(
            f"- 总资产 **{pf['total_asset']:,.2f}**（股票 {pf['total_market_value']:,.2f} / {pf['position_ratio_pct']:.2f}%｜"
            f"现金 {pf['cash']:,.2f} / {pf['cash_ratio_pct']:.2f}%）"
        )
        L.append(
            f"- 当日盈亏 **{pf['day_pnl']:+,.2f}**（总资产口径 {pf['day_return_asset_pct']:+.2f}% / "
            f"存量股票 {pf['day_return_stock_pct']:+.2f}%｜{b.get('red', 0)}红{b.get('flat', 0)}平{b.get('green', 0)}绿｜{acc_pnl}）"
        )
        L.append(f"- 现金分层：{acc_cash}｜干火药（−{floor_wan:g}万底线）**{pf['dry_powder']:,.2f}**")
        if cal:
            L.append(f"- 累计：本周 **{cal['week']:+,.2f}**｜本月 **{cal['month']:+,.2f}**｜本年 **{cal['year']:+,.2f}**")
    idx_map = ind.get("indices") or {}
    if idx_map:
        idx_line = "｜".join(
            f"{v['name']} {v['price']:,.2f}({v['chg_pct']:+.2f}%)"
            for k, v in list(idx_map.items())[:5]
            if isinstance(v, dict) and v.get("price") is not None
        )
        L.append(f"- 大盘：{idx_line}")

    # 3. 持仓速览表
    L.append("## 3. 持仓速览（按市值降序）")
    L.append("| 标的 | 现价 | 当日盈亏 | 持有% | 下一未执行档 / 距离 |")
    L.append("|:--|:--|--:|--:|:--|")
    for p in sorted(pos, key=lambda x: x.get("market_value") or 0, reverse=True):
        px = f"{p['price']:g}" if p.get("price") is not None else "—"
        dpnl = f"{p['day_pnl']:+,.2f}" if p.get("day_pnl") is not None else "—"
        hpct = (
            "见注(负成本)"
            if p.get("cost_negative")
            else (f"{p['hold_pnl_pct']:+.2f}%" if p.get("hold_pnl_pct") is not None else "—")
        )
        nls = p.get("next_legs") or []
        if nls:
            nl = min(nls, key=lambda x: abs(x["distance_pct"]))
            flag = " 🔴贴脸" if abs(nl["distance_pct"]) <= 5.0 else ""
            nxt = f"{nl['leg']}({nl['price']:g}) {nl['distance_pct']:+.2f}%{flag}"
        else:
            nxt = "无未执行档"
        L.append(f"| {p['id']} {p['name'].split()[0]} | {px} | {dpnl} | {hpct} | {nxt} |")

    # 4. 候选池摘要
    in_price = [
        f"{c['row']}{c['name']}({c['price']:g},距{c['first_leg']:g} {c['distance_pct']:+.2f}%)"
        for c in cands
        if c.get("first_leg") and c.get("distance_pct") is not None and c["distance_pct"] >= 0
        and c.get("gate_effective") is not False and not c["status"].startswith("A")
    ]
    near10 = [
        f"{c['row']}{c['name']}({c['price']:g},{c['distance_pct']:+.2f}%)"
        for c in cands
        if c.get("in_range_10pct") and c.get("distance_pct") is not None and c["distance_pct"] < 0
        and not c["status"].startswith("A")
    ]
    L.append(f"## 4. 候选池重点（全池 {len(cands)} 行已入 JSON）")
    L.append(f"- 进价内：{'、'.join(in_price) or '无'}｜射程 ≤10%：{'、'.join(near10) or '无'}")

    # 5. 高频跟踪台
    ng = ind.get("nine_groups") or []
    tq = (ind.get("aluminum") or {}).get("two_quarter_avg")
    L.append(f"## 5. 高频跟踪台（{len(ng)} 组）")
    if tq:
        L.append(
            f"- {tq.get('name', 'L3')}两季均价 **{tq['value']:,.1f}**（余量 {tq['margin_pct']:+.2f}%，触发={tq['l3_triggered']}）"
        )
    if ng:
        for i in range(0, len(ng), 4):
            chunk = ng[i:i + 4]
            L.append("- " + "｜".join(f"{g['no']}{g['name'].split('（')[0]}:{g['value']}" for g in chunk))

    # 6. 过期裁决与待办
    exps = dl.get("expired") or []
    te = dl.get("time_exits") or {}
    wt_due = dl.get("want_to_buy_due") or []
    wt_up = dl.get("want_to_buy_upcoming") or []
    todos = doc.get("todos") or {}
    L.append("## 6. 过期裁决、时间出口与待办")
    L.append("- 过期项：" + ("；".join(f"**{e['item']}**（过期 {e['overdue_days']} 天，截止 {e['due_date']}）" for e in exps) or "无"))
    if te:
        te_parts = [
            f"{v.get('name') or k}({v['target_date']})剩 {v['calendar_days']} 自然日(≈{v['trading_days_est']}交易日估算)"
            for k, v in te.items()
        ]
        L.append("- 时间出口：" + "｜".join(te_parts))
    L.append(f"- 待办 {todos.get('pending_count')} 条：{'、'.join(todos.get('items') or [])}｜在架单 {todos.get('on_book_orders')} 张")
    L.append(
        "- 想买回看："
        + ("；".join(f"{w['id']} {w['target']}({w['review_date']})" for w in wt_due) or "今日无 T+20 到期")
        + (f"（近7日将到期：{'、'.join(w['id'] + '(' + w['review_date'] + ')' for w in wt_up)}）" if wt_up else "")
    )

    # 7. 移动止盈与贴脸警报
    near5 = ext.get("near_5pct") or []
    trailing = config_loader.get_trailing_stops()
    L.append("## 7. 贴脸警报（≤5%）与移动止盈")
    L.append(
        "- 持仓贴脸："
        + ("；".join(f"{n['id']} {n['name']} 现价 {n['price']} 距 {n['leg']}({n['leg_price']}) {n['distance_pct']:+.2f}%" for n in near5) or "无")
    )
    if trailing:
        ts_txt = "；".join(f"{t.get('name', t.get('sid', ''))}({t.get('trigger_leg', '')})" for t in trailing)
        L.append(f"- 移动止盈：{ts_txt}")
    else:
        L.append("- 移动止盈：当前 0 个仓位启用")

    # 8. 主会话研判清单
    L.append("## 8. 主会话需在 review_analysis.json 回应")
    L.append(f"- 第 0 章一句话定性（大盘用符号，把涨/跌%留给总资产口径）、第 2 章今日操作评价、第 7 章评分与五层、第 8 章 {len(pos)} 只八维归因与五步法、第 13 章明日观察。")
    return "\n".join(L) + "\n"


# ---------------- 可选：--sync-pool 同步更新候选池 §〇 ----------------
def sync_pool_prices(d, cands, quotes, warnings):
    if not POOL_DOC.exists() or not cands:
        return 0
    txt = POOL_DOC.read_text(encoding="utf-8")
    mmdd = d.strftime("%m-%d")
    updated = 0
    lines = txt.splitlines()
    for idx, line in enumerate(lines):
        if not line.strip().startswith("|"):
            continue
        for c in cands:
            if c.get("price") is None:
                continue
            code = c["code"]
            if code in line and f"| {c['row']} " in line.replace("*", ""):
                q = (quotes or {}).get(_norm_qcode(code)) or {}
                chg = q.get("chg_pct")
                chg_s = f"，{chg:+.2f}%" if chg is not None else ""
                new_line = re.sub(
                    r"(\d+\.\d+)\s*（\d{2}-\d{2}[^）]*）",
                    f"{c['price']:g}（{mmdd}{chg_s}）",
                    line,
                    count=1,
                )
                if new_line != line:
                    lines[idx] = new_line
                    updated += 1
                break
    if updated:
        POOL_DOC.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return updated
