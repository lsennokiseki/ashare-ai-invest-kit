# -*- coding: utf-8 -*-
"""同花顺金融数据 API（fuyao）取数封装 —— 与 fetch.py / ifind.py 并列的第三个出口。

分工（见 方法论/工具说明/数据取数规范.md）：
  · ifind.py   → L8 行业高频（EDB 宏观行业、企业、法律）
  · fuyao.py   → L7 复权因子事件流（除权除息平移）、行情快照第三校验源、全市场 dump

用法：
  python 工具/取数/fuyao.py search "中国神华"
  python 工具/取数/fuyao.py div 601088                    # 复权因子事件流（除权除息日 + 每股派息 + 送股）
  python 工具/取数/fuyao.py div 601088 --from 2024-01-01
  python 工具/取数/fuyao.py quote 601088,510300,510880    # 行情快照（含昨收/涨跌幅/时间戳）
  python 工具/取数/fuyao.py dump adj                      # 全市场复权因子 dump（≈0.3 MB）
  python 工具/取数/fuyao.py dump k10d                     # 最近 10 交易日全市场日K（≈1 MB）
  python 工具/取数/fuyao.py dump k --keep                 # 10 年全市场日K（≈174 MB，默认只报大小）

密钥：`HITHINK_FINANCE_API_KEY` 环境变量，或 %APPDATA%\\hithink-finance\\credentials.env
     （官方约定路径，不写进项目、不进 Git）。
计量：官方文档称不限制累计调用次数，只限频率（429 / code=4001）；本脚本串行 + 间隔 0.3s。

⚠️ 时间戳口径（实测 2026-11-20）：ex_date_ms / date_ms 是 **UTC 毫秒**，
   必须 +8 小时才是北京时间当日零点。直接按 UTC 格式化会差一天，
   除权日错一天 = 触发位平移错一天，所以本脚本统一走 to_cst()。
"""
import argparse
import csv
import datetime as dt
import json
import os
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[2]
SNAP_ROOT = ROOT / "数据快照"
DUMP_DIR = SNAP_ROOT / "dump"
BASE = "https://fuyao.aicubes.cn"


# ---------- 鉴权 ----------
_KEY_CACHE = None


def load_key():
    global _KEY_CACHE
    if _KEY_CACHE:
        return _KEY_CACHE
    k = os.environ.get("HITHINK_FINANCE_API_KEY") or os.environ.get("FUYAO_TOKEN") or os.environ.get("API_KEY")
    if k:
        _KEY_CACHE = k.strip()
        return _KEY_CACHE
    env_prefix = "HITHINK_FINANCE_API_KEY" + "="
    for p in [pathlib.Path(os.environ.get("APPDATA", "")) / "hithink-finance" / "credentials.env",
              pathlib.Path.home() / ".config" / "hithink-finance" / "credentials.env"]:
        if p.is_file():
            for line in p.read_text("utf-8-sig").splitlines():
                if line.strip().startswith(env_prefix):
                    _KEY_CACHE = line.split("=", 1)[1].strip()
                    return _KEY_CACHE
    print(
        "未找到 fuyao API Key（可选进阶数据源）：\n"
        "请设置环境变量 HITHINK_FINANCE_API_KEY，或在 %APPDATA%\\hithink-finance\\credentials.env"
        "（Linux/macOS 为 ~/.config/hithink-finance/credentials.env）中写入 HITHINK_FINANCE_API_KEY=<你的Key>。\n"
        "日常纯免费复盘无需 fuyao，请保持 workspace_config.json 中 integrations.fuyao_enabled=false。",
        file=sys.stderr,
    )
    sys.exit(1)


def api(path, params=None, raw=False):
    key = load_key()
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"X-api-key": key, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            body = r.read()
    except urllib.error.HTTPError as e:
        sys.exit(f"HTTP {e.code}：{e.read().decode('utf-8', 'ignore')[:400]}")
    if raw:
        return body
    js = json.loads(body.decode("utf-8"))
    if js.get("code") not in (0, "0"):
        sys.exit(f"接口返回 code={js.get('code')} message={js.get('message')}")
    time.sleep(0.3)
    return js


# ---------- 工具函数 ----------
def to_cst(ms):
    """UTC 毫秒 → 北京时间日期（必须 +8，勿直接按 UTC 格式化）。"""
    return (dt.datetime(1970, 1, 1) + dt.timedelta(milliseconds=int(ms)) + dt.timedelta(hours=8)).strftime("%Y-%m-%d")


def norm_code(c):
    c = c.strip().upper()
    if re.fullmatch(r"\d{6}", c):
        return c + (".SH" if c[0] in "56" else ".SZ")
    return c


def out_dir():
    d = SNAP_ROOT / dt.datetime.now().strftime("%Y%m%d")
    d.mkdir(parents=True, exist_ok=True)
    return d


def save(tag, data):
    p = out_dir() / f"fuyao_{tag}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    return p


# ---------- 子命令 ----------
def cmd_search(args):
    js = api("/api/meta/tickers/search", {"q": args.q})
    items = js.get("data", {}).get("item", [])
    print(f"{'thscode':<12}{'名称':<12}{'类型':<10}交易所")
    for it in items[:20]:
        print(f"{it.get('thscode',''):<12}{it.get('name',''):<12}{it.get('asset_type',''):<10}{it.get('exchange','')}")
    save("search_" + re.sub(r"\W+", "_", args.q), js)
    print(f"\n共 {len(items)} 条")


def cmd_div(args):
    code = norm_code(args.code)
    params = {"thscode": code}
    if args.frm:
        params["from"] = args.frm
    if args.to:
        params["to"] = args.to
    js = api("/api/a-share/corporate-actions/adjustment-factors", params)
    items = js.get("data", {}).get("item", [])
    rows = [["除权除息日", "每股现金分红(税前)", "每股送股", "事件类型"]]
    for it in items:
        div, bonus = it.get("dividend_per_share", 0) or 0, it.get("per_share_bonus", 0) or 0
        kind = []
        if div:
            kind.append("现金分红")
        if bonus:
            kind.append("送股")
        rows.append([to_cst(it["ex_date_ms"]), f"{div:g}", f"{bonus:g}", "+".join(kind) or "其他"])

    for r in rows[: args.rows]:
        print("  ".join(str(c).ljust(18) for c in r).rstrip())
    if len(rows) - 1 > args.rows:
        print(f"  …（共 {len(rows)-1} 个事件，完整表见 CSV）")

    p = out_dir() / f"fuyao_div_{code.replace('.', '')}.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
    save(f"div_{code.replace('.', '')}", js)
    print(f"\n落盘：{p.relative_to(ROOT)}")

    if rows[1:]:
        d, div, bonus, _ = rows[1]
        print(f"最新事件：{d}  每股派息 {div}  送股 {bonus}")
        print("→ 该日起全部价格触发位按每股派息等额下调（送股另按比例调整），"
              "除息次日自然下移不算触发。")


def cmd_quote(args):
    codes = ",".join(norm_code(c) for c in args.codes.split(","))
    js = api("/api/a-share/prices/snapshot", {"thscodes": codes})
    d = js.get("data", {})
    print(f"快照时间：{to_cst(d.get('timestamp', 0)) if d.get('timestamp') else '—'}  "
          f"（原始毫秒 {d.get('timestamp')}）")
    print(f"{'代码':<12}{'最新价':>9}{'涨跌':>8}{'涨跌幅%':>9}{'昨收':>9}{'最高':>9}{'最低':>9}")
    for it in d.get("item", []):
        print(f"{it.get('thscode',''):<12}{it.get('last_price',0):>9.3f}{it.get('price_change',0):>8.2f}"
              f"{it.get('price_change_ratio_pct',0):>9.3f}{it.get('prev_price',0):>9.3f}"
              f"{it.get('high_price',0):>9.3f}{it.get('low_price',0):>9.3f}")
    print(f"\n共 {d.get('total')} 只；落盘：{save('quote', js).relative_to(ROOT)}")
    print("用途：腾讯为一号源，本接口作交叉校验第三源（差异 >0.5% 记冲突）。")
    print("⚠️ data.timestamp 是快照时间，不是逐只最后成交时间；本接口无逐只成交时间字段，")
    print("   「能否称收盘价」仍以腾讯时间戳 ≥15:00 为准。ETF 不在 A 股快照内，用 etf 子命令。")


def cmd_etf(args):
    codes = ",".join(norm_code(c) for c in args.codes.split(","))
    js = api("/api/fund/market/snapshot", {"thscode": codes})
    d = js.get("data", {})
    print(f"{'代码':<12}{'最新价':>9}{'涨跌':>8}{'涨跌幅%':>9}{'昨收':>9}{'最高':>9}{'最低':>9}{'换手%':>8}")
    for it in d.get("item", []):
        print(f"{it.get('thscode',''):<12}{it.get('last_price',0):>9.3f}{it.get('price_change',0) or 0:>8.3f}"
              f"{it.get('price_change_ratio_pct',0) or 0:>9.3f}{it.get('prev_price',0):>9.3f}"
              f"{it.get('high_price',0):>9.3f}{it.get('low_price',0):>9.3f}"
              f"{it.get('turnover_ratio_pct',0) or 0:>8.2f}")
    print(f"\n共 {len(d.get('item', []))} 只；落盘：{save('etf', js).relative_to(ROOT)}")
    print("口径：场内 ETF/LOF 交易价（非基金净值）；净值走 ifind.py raw fund get_fund_market_performance。")


DUMP_KINDS = {    "adj": ("adjustment-factors", "复权因子全量"),
    "k10d": ("daily-k-10d", "最近 10 交易日日K"),
    "k": ("daily-k", "10 年全市场日K"),
}


def cmd_dump(args):
    kind, label = DUMP_KINDS[args.kind]
    js = api(f"/api/dump/market-dumps/{kind}/download-url")
    url = js["data"]["presigned_url"]
    DUMP_DIR.mkdir(parents=True, exist_ok=True)
    target = DUMP_DIR / f"{kind}_{dt.datetime.now():%Y%m%d}.parquet"

    req = urllib.request.Request(url, headers={"Range": "bytes=0-1"})
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers["Content-Range"].split("/")[1])
    mb = total / 1024 / 1024
    print(f"{label}（{kind}）：{mb:.1f} MB，预签名链接 5 分钟有效")

    if not args.keep:
        print("未下载（加 --keep 才落盘）。")
        return

    print(f"下载到 {target.relative_to(ROOT)} …")
    t0 = time.time()
    with urllib.request.urlopen(urllib.request.Request(url), timeout=600) as r, open(target, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    print(f"完成，{target.stat().st_size/1024/1024:.1f} MB，用时 {time.time()-t0:.0f}s")

    try:
        import pyarrow.parquet as pq
    except ModuleNotFoundError:
        print("未装 pyarrow，跳过摘要（python -m pip install pyarrow）")
        return
    pf = pq.ParquetFile(str(target))
    print(f"行数 {pf.metadata.num_rows:,}；列：{', '.join(pf.schema_arrow.names)}")
    is_adj = "ex_date_ms" in pf.schema_arrow.names
    if args.code:
        import pyarrow.compute as pc
        code = norm_code(args.code)
        tbl = pq.read_table(str(target), filters=[("thscode", "=", code)])
        print(f"\n{code} 共 {tbl.num_rows} 行")
        for row in tbl.to_pylist()[:20]:
            if is_adj:
                print("  ", to_cst(row["ex_date_ms"]), "分红/股", row.get("dividend_per_share"),
                      "送股/股", row.get("per_share_bonus"))
            else:
                print("  ", to_cst(row["date_ms"]), "收", row.get("close_price"), "高", row.get("high_price"),
                      "低", row.get("low_price"))


# ---------- 研究报告用：三表 / 指标 / 估值 / K线 / 板块 ----------
INCOME_F = [("operating_income", "营业总收入"), ("operating_costs", "营业成本"),
            ("research_and_development_expenses", "研发费用"), ("sales_fee", "销售费用"),
            ("manage_fee", "管理费用"), ("operating_profit", "营业利润"),
            ("net_profit", "净利润"), ("parent_holder_net_profit", "归母净利"),
            ("basic_eps", "基本EPS")]
BALANCE_F = [("assets_total", "资产总计"), ("total_current_assets", "流动资产合计"),
             ("cash", "货币资金"), ("accounts_receivable", "应收账款"),
             ("total_debt", "负债合计"), ("holder_equity_total", "所有者权益合计")]
CASH_F = [("act_cash_flow_net", "经营现金流净额"), ("invest_cash_flow_net", "投资现金流净额"),
          ("financing_cash_flow_net", "筹资现金流净额"), ("pay_fixed_assets_etc_cash", "购建固定资产等"),
          ("pay_dividends_profits_interest_cash", "分配股利利润及付息"), ("cash_equivalents_net_addition", "现金净增加")]
IND_MAP = [("index_weighted_avg_roe", "ROE(加权)"), ("index_deduct_weighted_avg_roe", "ROE(扣非)"),
           ("sale_gross_margin", "毛利率"), ("sale_net_interest_ratio", "净利率"),
           ("assets_debt_ratio", "资产负债率"), ("current_ratio", "流动比率"),
           ("quick_ratio", "速动比率"), ("earned_interest_multiple", "利息保障倍数"),
           ("inventory_turnover_ratio", "存货周转"), ("receive_account_turnover_ratio", "应收周转"),
           ("total_assets_turnover_ratio", "总资产周转"),
           ("calculate_operating_income_yoy_growth_ratio", "营收同比"),
           ("calculate_parent_holder_net_profit_yoy_growth_ratio", "归母同比"),
           ("total_assets_growth_ratio", "总资产同比")]


def _yi(v):
    try:
        return f"{float(v)/1e8:,.2f}亿"
    except Exception:
        return "—"


def _fmt(key, v):
    """金额按亿显示；EPS 按元显示。"""
    if v is None:
        return "—"
    if key == "basic_eps":
        try:
            return f"{float(v):.4f}元"
        except Exception:
            return "—"
    return _yi(v)


def norm_report(s):
    """'2026-09-30' / '2026Q3' / '2026-3' → '2026-3'（接口要求 yyyy-季）"""
    s = str(s).upper().replace("Q", "-").strip()
    m = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})$", s)
    if m:
        q = (int(m.group(2)) - 1) // 3 + 1
        return f"{m.group(1)}-{q}"
    m = re.match(r"^(\d{4})-(\d)$", s)
    return f"{m.group(1)}-{m.group(2)}" if m else s


def cmd_fin(args):
    code = norm_code(args.code)
    rows_out = []
    if args.statements in ("all", "income"):
        js = api("/api/a-share/financials/income-statements",
                 {"thscode": code, "period": args.period, "limit": args.limit})
        items = js["data"]["item"]
        print(f"\n【利润表】{code}  期数={len(items)}  口径={args.period}")
        print(f"{'报告期':<12}" + "".join(f"{lab:>16}" for _, lab in INCOME_F))
        for it in items:
            tag = f"{it['fiscal_year']}{it['fiscal_period']}"
            rows_out.append(["利润表", tag] + [_fmt(k, it.get(k)) for k, _ in INCOME_F])
            print(f"{tag:<12}" + "".join(f"{_fmt(k, it.get(k)):>16}" for k, _ in INCOME_F))
    if args.statements in ("all", "balance"):
        js = api("/api/a-share/financials/balance-sheets",
                 {"thscode": code, "period": args.period, "limit": args.limit})
        items = js["data"]["item"]
        print(f"\n【资产负债表】")
        print(f"{'报告期':<12}" + "".join(f"{lab:>18}" for _, lab in BALANCE_F))
        for it in items:
            tag = f"{it['fiscal_year']}{it['fiscal_period']}"
            rows_out.append(["资产负债表", tag] + [_yi(it.get(k)) for k, _ in BALANCE_F])
            print(f"{tag:<12}" + "".join(f"{_yi(it.get(k)):>18}" for k, _ in BALANCE_F))
    if args.statements in ("all", "cash"):
        js = api("/api/a-share/financials/cash-flow-statements",
                 {"thscode": code, "period": args.period, "limit": args.limit})
        items = js["data"]["item"]
        print(f"\n【现金流量表】")
        for it in items:
            tag = f"{it['fiscal_year']}{it['fiscal_period']}"
            print(f"  {tag}: " + "  ".join(f"{lab} {_yi(it.get(k))}" for k, lab in CASH_F))
            rows_out.append(["现金流量表", tag] + [_yi(it.get(k)) for k, _ in CASH_F])
    if args.indicators:
        rep = norm_report(args.report) if args.report else None
        if not rep:
            sys.exit("--indicators 需要 --report（如 2026-3 或 2026-09-30）")
        js = api("/api/a-share/financials/indicators", {"thscode": code, "report": rep})
        flat = {}
        for ab in js["data"].get("abilities", []):
            for ind in ab.get("indicators", []):
                flat[ind["index_id"]] = ind["value"]
        print(f"\n【财务指标】报告期 {rep}")
        for k, lab in IND_MAP:
            if k in flat:
                print(f"  {lab:<12}{flat[k]}")
        rows_out.append(["财务指标", rep] + [f"{lab}={flat.get(k, '')}" for k, lab in IND_MAP])
    p = out_dir() / f"fuyao_fin_{code.replace('.', '')}.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows_out)
    print(f"\n落盘：{p.relative_to(ROOT)}")
    print("口径：fuyao 合并报表；资产负债表字段少于东财（无少数股东权益/存货明细），"
          "做深度拆解时回东财或巨潮原文。")


def cmd_val(args):
    codes = ",".join(norm_code(c) for c in args.codes.split(","))
    js = api("/api/a-share/valuations/snapshot", {"thscodes": codes})
    items = js["data"].get("item", [])
    print(f"{'代码':<12}{'名称':<10}{'PE-TTM':>9}{'PE-MRQ':>9}{'PB-MRQ':>9}{'PS-TTM':>9}{'PCF-TTM':>9}")
    for it in items:
        print(f"{it.get('thscode',''):<12}{it.get('name',''):<10}{it.get('pe_ttm') or 0:>9.2f}"
              f"{it.get('pe_mrq') or 0:>9.2f}{it.get('pb_mrq') or 0:>9.2f}"
              f"{it.get('ps_ttm') or 0:>9.2f}{it.get('pcf_ttm') or 0:>9.2f}")
    print(f"\n共 {len(items)} 只；落盘：{save('val', js).relative_to(ROOT)}")
    print("⚠️ 这是**当日快照**。历史估值分位（L9）走东财 RPT_VALUEANALYSIS_DET，不要用快照拼分位。")


def cmd_kline(args):
    code = norm_code(args.code)
    now = int(time.time() * 1000)
    start = now - args.days * 86400000 * 2  # 留足非交易日余量
    js = api("/api/a-share/prices/historical",
             {"thscode": code, "interval": "1d", "adjust": args.adjust, "start": start, "end": now})
    items = js["data"].get("item", [])[-args.days:]
    if not items:
        sys.exit("返回空序列，检查代码或时间窗")
    highs = [it["high_price"] for it in items if it.get("high_price")]
    lows = [it["low_price"] for it in items if it.get("low_price")]
    closes = [it["close_price"] for it in items if it.get("close_price")]
    h, l, c = max(highs), min(lows), closes[-1]
    print(f"{code}  前复权={args.adjust}  样本 {len(items)} 个交易日"
          f"（{to_cst(items[0]['date_ms'])} → {to_cst(items[-1]['date_ms'])}）")
    print(f"  区间最高 {h:.3f}（{to_cst(items[highs.index(h)]['date_ms'])}）")
    print(f"  区间最低 {l:.3f}（{to_cst(items[lows.index(l)]['date_ms'])}）")
    print(f"  最新收盘 {c:.3f}   距最高 {(c / h - 1) * 100:+.2f}%   区间涨幅 {(c / closes[0] - 1) * 100:+.2f}%")
    rows = [["日期", "开", "高", "低", "收", "成交量"]] + [
        [to_cst(it["date_ms"]), it["open_price"], it["high_price"], it["low_price"],
         it["close_price"], it.get("volume")] for it in items]
    p = out_dir() / f"fuyao_kline_{code.replace('.', '')}.csv"
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
    print(f"落盘：{p.relative_to(ROOT)}")


def cmd_sector(args):
    """该接口每次只接受一个 thscode，多个代码循环取。"""
    for c in args.codes.split(","):
        code = norm_code(c)
        js = api("/api/a-share-index/constituents/ths-index-list-by-stock", {"thscode": code})
        for blk in js["data"].get("item", []):
            lst = blk.get("index_list", [])
            print(f"\n{blk.get('thscode')} 属于 {len(lst)} 个板块/指数：")
            by_type = {}
            for it in lst:
                by_type.setdefault(it.get("type", ""), []).append(f"{it.get('name')}({it.get('thscode')})")
            for typ, names in by_type.items():
                print(f"  [{typ}] " + "、".join(names))
    print("\n用途：同因子多标的的集中度监控，以及行业归属核对。")


def main():
    ap = argparse.ArgumentParser(description="同花顺金融数据API（fuyao）取数")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("search", help="标的消歧 → thscode")
    s.add_argument("q")
    s.set_defaults(func=cmd_search)

    s = sub.add_parser("div", help="复权因子事件流（除权除息日 / 每股派息 / 送股）")
    s.add_argument("code")
    s.add_argument("--from", dest="frm")
    s.add_argument("--to", dest="to")
    s.add_argument("--rows", type=int, default=12)
    s.set_defaults(func=cmd_div)

    s = sub.add_parser("quote", help="行情快照（第三校验源）")
    s.add_argument("codes", help="逗号分隔，6 位代码或带后缀")
    s.set_defaults(func=cmd_quote)

    s = sub.add_parser("etf", help="ETF/LOF 场内行情快照")
    s.add_argument("codes", help="逗号分隔，最多 100 个")
    s.set_defaults(func=cmd_etf)

    s = sub.add_parser("dump", help="全市场 Parquet dump（adj / k10d / k）")
    s.add_argument("kind", choices=list(DUMP_KINDS))
    s.add_argument("--keep", action="store_true", help="真的下载（默认只报大小）")
    s.add_argument("--code", help="只打印该标的数据（配合 --keep）")
    s.set_defaults(func=cmd_dump)

    s = sub.add_parser("fin", help="三表 + 财务指标（研究公司主用）")
    s.add_argument("code")
    s.add_argument("--statements", choices=["all", "income", "balance", "cash"], default="all")
    s.add_argument("--period", choices=["quarterly", "annual"], default="quarterly")
    s.add_argument("--limit", type=int, default=4)
    s.add_argument("--indicators", action="store_true", default=True, help="同时取财务指标（默认开）")
    s.add_argument("--no-indicators", dest="indicators", action="store_false")
    s.add_argument("--report", help="指标报告期，如 2026-3 或 2026-09-30（默认取三表最新一期）")
    s.set_defaults(func=cmd_fin)

    s = sub.add_parser("val", help="估值快照 PE/PB/PS/PCF（批量最多 10）")
    s.add_argument("codes")
    s.set_defaults(func=cmd_val)

    s = sub.add_parser("kline", help="历史日K + 区间高低（默认前复权 250 日）")
    s.add_argument("code")
    s.add_argument("--days", type=int, default=250)
    s.add_argument("--adjust", choices=["forward", "none", "backward"], default="forward")
    s.set_defaults(func=cmd_kline)

    s = sub.add_parser("sector", help="个股反查板块/概念（批量）")
    s.add_argument("codes")
    s.set_defaults(func=cmd_sector)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
