#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""同花顺 iFinD 智能选股 ＋ fuyao 免费三道排雷脚本（供 stock-screener skill 调用）。

用法：
  python .dsh/skills/stock-screener/scripts/screen.py --mode all
  python .dsh/skills/stock-screener/scripts/screen.py --mode rerating
  python .dsh/skills/stock-screener/scripts/screen.py --mode dividend
  python .dsh/skills/stock-screener/scripts/screen.py --mode steady
  python .dsh/skills/stock-screener/scripts/screen.py --query "非ST，..."
  python .dsh/skills/stock-screener/scripts/screen.py --mode all --reuse
"""
import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[4]  # .dsh/skills/stock-screener/scripts/screen.py -> 工作区根
TOOLS_DIR = ROOT / "工具"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import config_loader  # noqa: E402

IFIND_PY = ROOT / "工具" / "取数" / "ifind.py"
FUYAO_PY = ROOT / "工具" / "取数" / "fuyao.py"
SNAP_ROOT = ROOT / "数据快照"
BOOK_DIR = ROOT / "复盘与计划" / "账本快照"
POOL_DOC = ROOT / "复盘与计划" / "候选池跟踪清单.md"
LEDGER = SNAP_ROOT / "iFinD配额台账.json"
BUDGET = 2000

# 选股问句中的财报年份与报告期（如 "2025年"/"2026年三季报"）可按最新已披露财报季自行调整
STRATEGIES = {
    "S1": {
        "name": "选股_S1_真收息现金牛",
        "label": "真收息现金牛",
        "query": (
            "非ST，连续5年现金分红，最新股息率大于3.8%，2025年股利支付率小于75%，"
            "2025年经营活动现金流净额大于归母净利润，2026年三季报归母净利润同比增长大于-5%，"
            "资产负债率小于65%，总市值大于100亿，所属行业不是金融且不是房地产"
        ),
    },
    "S2b": {
        "name": "选股_S2b_稳健现金牛中盘",
        "label": "稳健现金流中盘",
        "query": (
            "非ST，非金融，非房地产，市盈率PE(TTM)大于5且小于18，"
            "2023年至2025年连续3年ROE大于10%，股息率TTM大于3.5%，"
            "2026年三季报扣非净利润同比增长大于0%，资产负债率小于50%，"
            "2025年经营活动现金流净额大于归母净利润，总市值50亿到400亿"
        ),
    },
    "S4": {
        "name": "选股_S4_低估值业绩修复",
        "label": "极低估值业绩修复",
        "query": (
            "非ST，非金融，非房地产，市盈率PE(TTM)大于5且小于14，"
            "市净率PB大于0.6且小于2.2，2026年三季报扣非净利润同比增长大于10%，"
            "2026年三季报经营活动现金流净额大于0，资产负债率小于55%，"
            "2025年ROE大于8%，总市值80亿到600亿，2026年以来涨跌幅小于10%"
        ),
    },
    "S5": {
        "name": "选股_S5_低PB营收利润双增修复",
        "label": "低PB双增修复",
        "query": (
            "非ST，非金融，非房地产，市净率PB小于2.0，2025年ROE大于10%，"
            "市盈率PE(TTM)大于6且小于18，2026年三季报营业收入同比增长大于5%，"
            "2026年三季报扣非净利润同比增长大于5%，2026年三季报经营活动现金流净额大于归母净利润，"
            "资产负债率小于55%，2026年以来涨跌幅小于15%，总市值大于100亿"
        ),
    },
}

MODE_MAP = {
    "all": ["S1", "S4", "S5"],
    "dividend": ["S1"],
    "rerating": ["S4", "S5"],
    "steady": ["S2b"],
}


def norm_code(raw):
    m = re.search(r"(\d{6})", str(raw or ""))
    return m.group(1) if m else ""


def to_float(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except Exception:
        return None


def read_quota():
    if not LEDGER.exists():
        return {"used": 0, "prior": 0, "avail": BUDGET}
    d = json.loads(LEDGER.read_text("utf-8-sig"))
    budget = int(d.get("budget", BUDGET))
    used = int(d.get("used", 0))
    prior = int(d.get("prior_unlogged", 0) or 0)
    return {"used": used, "prior": prior, "avail": budget - used - prior, "budget": budget}


def load_latest_book():
    cash_floor = config_loader.get_cash_floor_yuan()
    files = sorted(BOOK_DIR.glob("账本快照_*.json"))
    if not files:
        return {
            "date": "未知",
            "cash": 0.0,
            "total_asset": 0.0,
            "cash_floor": cash_floor,
            "dry_powder": 0.0,
            "holdings": {},
        }
    latest = files[-1]
    data = json.loads(latest.read_text("utf-8-sig"))
    agg = data.get("aggregate", {})
    holdings = {}
    for acc in (data.get("accounts") or {}).values():
        for h in acc.get("holdings") or []:
            c = norm_code(h.get("code"))
            if c:
                holdings[c] = h.get("name", "")
    cash = float(agg.get("availableFunds") or 0.0)
    total_asset = float(agg.get("totalAsset") or 0.0)
    return {
        "date": data.get("date", latest.stem.split("_")[-1]),
        "cash": cash,
        "total_asset": total_asset,
        "cash_floor": cash_floor,
        "dry_powder": max(0.0, cash - cash_floor),
        "holdings": holdings,
    }


def load_pool_status():
    """解析候选池跟踪清单 §〇 的代码与状态"""
    pool = {}
    if not POOL_DOC.exists():
        return pool
    in_sec0 = False
    for line in POOL_DOC.read_text("utf-8").splitlines():
        if line.startswith("## 〇、"):
            in_sec0 = True
            continue
        if in_sec0 and line.startswith("## ") and not line.startswith("## 〇、"):
            break
        if not in_sec0 or not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 3 or cells[0] in ("#", ":--"):
            continue
        code = norm_code(cells[1])
        if code:
            pool[code] = {"name": cells[1], "status": cells[2]}
    return pool


def derive_overlap_rules(holdings):
    """根据当前实际持仓动态生成同业/同名重叠关键字，不写死任何实盘代码"""
    rules = []
    for code, name in (holdings or {}).items():
        clean = re.sub(r"(股份|集团|控股|ETF|基金|A|H)$", "", str(name or "")).strip()
        if len(clean) >= 2:
            rules.append((f"与持仓 {name}({code}) 同名/关联", [clean]))
    return rules


def check_overlap(industry, name, overlap_rules):
    hits = []
    text = f"{industry or ''} {name or ''}"
    for label, kws in overlap_rules:
        if any(kw in text for kw in kws):
            hits.append(label)
    return hits


def run_ifind_strategy(strat_id, out_name, query, today_dir, reuse=False):
    csv_path = today_dir / f"{out_name}.csv"
    used_api = False
    if not (reuse and csv_path.is_file()):
        cmd = [
            sys.executable, str(IFIND_PY), "raw", "stock", "search_stocks", query,
            "--name", out_name, "--rows", "5",
        ]
        res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
        if res.returncode != 0:
            print(f"[WARN] {strat_id} 调用失败：{res.stderr or res.stdout}")
            return [], False
        used_api = True

    if not csv_path.is_file():
        return [], used_api

    rows = []
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            code = norm_code(r.get("股票代码"))
            if not code:
                continue
            rows.append({
                "code": code,
                "thscode": r.get("股票代码", ""),
                "name": r.get("股票简称", ""),
                "industry": r.get("所属同花顺行业", ""),
                "raw": r,
            })
    return rows, used_api


def run_fuyao_val(codes, today_dir):
    """每批 10 只调用 fuyao.py val 并聚合结果（不扣 iFinD 配额）"""
    val_map = {}
    val_file = today_dir / "fuyao_val.json"
    for i in range(0, len(codes), 10):
        batch = codes[i:i + 10]
        cmd = [sys.executable, str(FUYAO_PY), "val", ",".join(batch)]
        res = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
        if res.returncode == 0 and val_file.is_file():
            try:
                data = json.loads(val_file.read_text("utf-8"))
                for it in (data.get("data") or {}).get("item") or []:
                    c = norm_code(it.get("ticker") or it.get("thscode"))
                    if c:
                        val_map[c] = it
            except Exception:
                pass
        time.sleep(0.3)
    return val_map


def run_fuyao_div(code, today_dir):
    """拉取 2018 年以来分红除息流水并按自然年汇总，判定 D3 连续性"""
    matches = sorted(today_dir.glob(f"fuyao_div_{code}*.csv"))
    if not matches:
        cmd = [sys.executable, str(FUYAO_PY), "div", code, "--from", "2018-01-01"]
        subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8")
        time.sleep(0.3)
        matches = sorted(today_dir.glob(f"fuyao_div_{code}*.csv"))
    if not matches:
        return {"years": {}, "seq": "未取到", "d3_flag": "unknown"}
    csv_file = matches[0]

    years = {}
    with csv_file.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for r in reader:
            d = (r.get("除权除息日") or "")[:4]
            amt = to_float(r.get("每股现金分红(税前)")) or 0.0
            if d.isdigit() and amt > 0:
                years[int(d)] = round(years.get(int(d), 0.0) + amt, 4)

    if not years:
        return {"years": {}, "seq": "无现金分红", "d3_flag": "no_div"}

    sorted_ys = sorted(years.keys())
    tail = sorted_ys[-4:]
    seq = " → ".join(f"{str(y)[2:]}:{years[y]:.2f}" for y in tail)

    d3_flag = "pass"
    cur_year = dt.date.today().year
    check_ys = [y for y in sorted_ys if y <= cur_year]
    if len(check_ys) >= 2:
        for y1, y2 in zip(check_ys[-3:], check_ys[-3:][1:]):
            if years[y1] > 0:
                chg = (years[y2] - years[y1]) / years[y1]
                if chg < -0.20:
                    d3_flag = f"cut({y1}→{y2}: {chg*100:.0f}%)"
                    break
                elif chg < -0.10 and d3_flag == "pass":
                    d3_flag = f"warn({y1}→{y2}: {chg*100:.0f}%)"
    return {"years": years, "seq": seq, "d3_flag": d3_flag}


def pick_metrics(raw):
    """提取通用展示字段（不同策略列名略有差异，兼容取值）"""
    div_rate = None
    roe_prev = None
    q3_profit_yoy = None
    q3_kfq_yoy = None
    ytd_chg = None
    debt = None
    for k, v in raw.items():
        if "股息率" in k and div_rate is None:
            div_rate = to_float(v)
        elif "roe" in k.lower() and re.search(r"20\d{2}1231", k) and roe_prev is None:
            roe_prev = to_float(v)
        elif "扣非" in k and "同比增长率" in k and q3_kfq_yoy is None:
            q3_kfq_yoy = to_float(v)
        elif "归属于母公司所有者的净利润同比增长率" in k and q3_profit_yoy is None:
            q3_profit_yoy = to_float(v)
        elif "区间涨跌幅" in k and ytd_chg is None:
            ytd_chg = to_float(v)
        elif "资产负债率" in k and debt is None:
            debt = to_float(v)
    return {
        "div_rate": div_rate,
        "roe_prev": roe_prev,
        "q3_yoy": q3_kfq_yoy if q3_kfq_yoy is not None else q3_profit_yoy,
        "ytd_chg": ytd_chg,
        "debt": debt,
    }


def main():
    ap = argparse.ArgumentParser(description="同花顺 iFinD 智能选股 ＋ fuyao 三道排雷")
    ap.add_argument("--mode", default="all", choices=["all", "dividend", "rerating", "steady"],
                    help="all=S1+S4+S5 | dividend=S1 | rerating=S4+S5 | steady=S2b")
    ap.add_argument("--with-s2b", action="store_true", help="配合 --mode all 时加跑 S2b")
    ap.add_argument("--query", help="自定义同花顺自然语言选股条件")
    ap.add_argument("--reuse", action="store_true", help="优先复用今日已落盘的选股 CSV，减少配额消耗")
    ap.add_argument("--max-div", type=int, default=45, help="最多对多少只非重叠候选拉取 8 年分红历史（默认 45）")
    ap.add_argument("--no-fuyao", action="store_true", help="跳过 fuyao 估值与分红排雷")
    args = ap.parse_args()

    today_str = dt.date.today().strftime("%Y%m%d")
    today_dir = SNAP_ROOT / today_str
    today_dir.mkdir(parents=True, exist_ok=True)

    quota_before = read_quota()
    book = load_latest_book()
    floor_wan = book["cash_floor"] / 1e4
    pool = load_pool_status()
    overlap_rules = derive_overlap_rules(book["holdings"])

    if args.query:
        run_list = [("CUSTOM", "选股_自定义", "自定义选股", args.query)]
    else:
        keys = list(MODE_MAP[args.mode])
        if args.mode == "all" and args.with_s2b and "S2b" not in keys:
            keys.append("S2b")
        run_list = [(k, STRATEGIES[k]["name"], STRATEGIES[k]["label"], STRATEGIES[k]["query"]) for k in keys]

    if not args.reuse and quota_before["avail"] < 200:
        print(f"⚠️ 配额提示：当前 iFinD 实际可支配仅剩 {quota_before['avail']} (<200)，请谨慎或改用 --reuse。")

    # 1) 跑同花顺选股并合并去重
    merged = {}
    api_calls = 0
    for sid, out_name, label, query in run_list:
        rows, used_api = run_ifind_strategy(sid, out_name, query, today_dir, reuse=args.reuse)
        if used_api:
            api_calls += 1
            time.sleep(1.0)
        for r in rows:
            c = r["code"]
            if c not in merged:
                merged[c] = {
                    "code": c,
                    "thscode": r["thscode"],
                    "name": r["name"],
                    "industry": r["industry"],
                    "hits": [],
                    "metrics": pick_metrics(r["raw"]),
                }
            if sid not in merged[c]["hits"]:
                merged[c]["hits"].append(sid)
            m_new = pick_metrics(r["raw"])
            for mk, mv in m_new.items():
                if merged[c]["metrics"].get(mk) is None and mv is not None:
                    merged[c]["metrics"][mk] = mv

    # 2) 初分类
    clean_codes = []
    for c, item in merged.items():
        item["in_holding"] = c in book["holdings"]
        item["in_pool"] = pool.get(c)
        item["overlaps"] = check_overlap(item["industry"], item["name"], overlap_rules)
        if not item["in_holding"] and not item["overlaps"]:
            clean_codes.append(c)

    val_map, div_map = {}, {}
    if not args.no_fuyao and clean_codes:
        val_map = run_fuyao_val(clean_codes, today_dir)
        div_targets = sorted(
            clean_codes,
            key=lambda c: (-len(merged[c]["hits"]), to_float((val_map.get(c) or {}).get("pe_ttm")) or 999.0),
        )[:args.max_div]
        for c in div_targets:
            div_map[c] = run_fuyao_div(c, today_dir)

    # 3) 综合排雷分类
    passed, rejected, overlapped = [], [], []
    for c, item in merged.items():
        if item["in_holding"] or item["overlaps"] or (item["in_pool"] and "❌" in item["in_pool"]["status"]):
            reasons = []
            if item["in_holding"]:
                reasons.append("已持仓")
            if item["overlaps"]:
                reasons.extend(item["overlaps"])
            if item["in_pool"]:
                reasons.append(f"候选池:{item['in_pool']['status']}")
            item["reasons"] = "；".join(reasons)
            overlapped.append(item)
            continue

        v = val_map.get(c, {})
        d = div_map.get(c, {"seq": "未拉取", "d3_flag": "unknown"})
        pe_ttm = to_float(v.get("pe_ttm"))
        pb_mrq = to_float(v.get("pb_mrq"))
        pcf_ttm = to_float(v.get("pcf_ttm"))
        item["val"] = {"pe_ttm": pe_ttm, "pb_mrq": pb_mrq, "pcf_ttm": pcf_ttm}
        item["div"] = d

        fail_reasons = []
        div_note = ""
        if pcf_ttm is not None:
            if pcf_ttm <= 0:
                fail_reasons.append(f"PCF≤0({pcf_ttm:.1f})")
            elif pcf_ttm > 20 or (pe_ttm and pe_ttm > 0 and pcf_ttm > pe_ttm * 2.0):
                fail_reasons.append(f"PCF虚高/疑似非主业现金流({pcf_ttm:.1f} vs PE {pe_ttm:.1f})")
        if d["d3_flag"].startswith("cut"):
            if any(h in ("S1", "S2b") for h in item["hits"]):
                fail_reasons.append(f"D3分红大幅缩水[{d['d3_flag']}]")
            else:
                div_note = f" 🟡({d['d3_flag']})"
        item["div_note"] = div_note

        if fail_reasons:
            item["reasons"] = "；".join(fail_reasons)
            rejected.append(item)
        else:
            passed.append(item)

    passed.sort(key=lambda x: (-len(x["hits"]), x["val"]["pe_ttm"] or 999.0))
    quota_after = read_quota()

    # 4) 生成控制台与快照报告
    lines = []
    lines.append(f"# 同花顺智能选股与排雷汇总（{dt.datetime.now().strftime('%Y-%m-%d %H:%M')}）")
    lines.append("")
    lines.append(
        f"- **账本基准**：{book['date']}｜总资产 {book['total_asset']/1e4:.2f} 万｜"
        f"总现金 {book['cash']/1e4:.2f} 万｜**干火药（现金−{floor_wan:g}万）{book['dry_powder']/1e4:.2f} 万**"
    )
    lines.append(
        f"- **运行模式**：`{args.mode}`" + ("（复用今日快照）" if args.reuse else "") +
        f"｜本次实耗 iFinD {api_calls} 次｜实际可支配剩余 **{quota_after['avail']}/{quota_after.get('budget', BUDGET)}**"
    )
    lines.append(
        f"- **初筛统计**：合并去重 {len(merged)} 只 → 通过三道排雷 **{len(passed)}** 只｜"
        f"排雷警示 **{len(rejected)}** 只｜已持仓/同业重叠/已证伪 **{len(overlapped)}** 只"
    )
    lines.append("")
    lines.append("## 一、通过三道排雷的候选线索（供挑 1–2 只转 `/research-company` 深研）")
    lines.append("")
    lines.append("| 代码 | 名称 | 策略 | 行业 | PE-TTM | PB | PCF | 股息% | 报告期增% | 年内% | 近4年分红(税前) | 池状态 |")
    lines.append("|:---|:---|:---|:---|---:|---:|---:|---:|---:|---:|:---|:---|")
    for it in passed:
        v, m, d = it["val"], it["metrics"], it["div"]
        pe_s = f"{v['pe_ttm']:.2f}" if v["pe_ttm"] is not None else "—"
        pb_s = f"{v['pb_mrq']:.2f}" if v["pb_mrq"] is not None else "—"
        pcf_s = f"{v['pcf_ttm']:.2f}" if v["pcf_ttm"] is not None else "—"
        div_s = f"{m['div_rate']:.2f}" if m["div_rate"] is not None else "—"
        q3_s = f"{m['q3_yoy']:+.1f}" if m["q3_yoy"] is not None else "—"
        ytd_s = f"{m['ytd_chg']:+.1f}" if m["ytd_chg"] is not None else "—"
        pool_s = it["in_pool"]["status"] if it["in_pool"] else "未入池"
        d_tag = it.get("div_note") or (" 🟡" if d["d3_flag"].startswith("warn") else "")
        lines.append(
            f"| {it['code']} | {it['name']} | {','.join(it['hits'])} | {it['industry']} | "
            f"{pe_s} | {pb_s} | {pcf_s} | {div_s} | {q3_s} | {ytd_s} | {d['seq']}{d_tag} | {pool_s} |"
        )

    lines.append("")
    lines.append("## 二、三道排雷剔除/警示名单")
    lines.append("")
    for it in rejected:
        lines.append(f"- **{it['code']} {it['name']}**（{','.join(it['hits'])}｜{it['industry']}）：{it['reasons']}｜分红 {it['div']['seq']}")
    if not rejected:
        lines.append("- 无")

    lines.append("")
    lines.append("## 三、已持仓 / 同业重叠 / 池内已证伪（自动隔离）")
    lines.append("")
    for it in overlapped:
        lines.append(f"- **{it['code']} {it['name']}**（{','.join(it['hits'])}｜{it['industry']}）：{it['reasons']}")
    if not overlapped:
        lines.append("- 无")

    out_md = today_dir / f"选股汇总_{args.mode}.md"
    out_md.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"\n汇总落盘：{out_md.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main() or 0)
