# -*- coding: utf-8 -*-
"""研究报告派生指标表生成器（2026-11-21 建 · 2026-11-27 升级：集成 L9 历史分位 + 反向 DCF）

目的：**同一个数字只算一次**。⓪ 数据底座阶段跑一次，把 PB/PS/PE/BPS/同行中位数/
L9 历史分位/反向 DCF/锚价/250日区间全部算定并落盘；①～⑦ 角色与汇总只允许引用这张表，禁止各自重算。

用法：
  python 工具/取数/derive.py 000100
  python 工具/取数/derive.py 000100 --date 20261127 --shares 219.46 --equity 578.0 --rev-ttm 1650.0
  python 工具/取数/derive.py 601012 --exclude 688303     # 手动指定剔除同业异常值
  python 工具/取数/derive.py 000100 --no-l9 --no-dcf     # 纯离线模式（不请求东财 datacenter）
  python 工具/取数/derive.py 601318 --financial          # 标记金融股（跳过反向 DCF）

参数说明（不填就输出「待填」，且**不计算依赖它的锚价**——宁缺勿错）：
  --shares    总股本（亿股），来源须写进报告（定期报告"股本"或同花顺 F10）
  --equity    归母权益（亿元），来源：定期报告资产负债表"归属于母公司所有者权益合计"
  --rev-ttm   营业收入 TTM（亿元），= 最新累计 +（上年全年 − 上年同期累计）
"""
import argparse
import csv
import datetime as dt
import json
import pathlib
import re
import sys
import time
import urllib.parse
import urllib.request

sys.stdout.reconfigure(encoding="utf-8")
ROOT = pathlib.Path(__file__).resolve().parents[2]
SNAP = ROOT / "数据快照"
DC = "https://datacenter.eastmoney.com/securities/api/data/v1/get"

INCOME_F = ["营业总收入", "营业成本", "研发费用", "销售费用", "管理费用", "营业利润", "净利润", "归母净利", "EPS"]
BALANCE_F = ["资产总计", "流动资产合计", "货币资金", "应收账款", "负债合计", "所有者权益合计"]
CASH_F = ["经营现金流", "投资现金流", "筹资现金流", "购建固定资产", "分配股利付息", "现金净增加"]


def num(s):
    """'1,488.32亿' / '-0.6200元' / '10.5万' → float（单位：亿）"""
    if s is None:
        return None
    s = str(s).strip().replace(",", "")
    if s in ("", "—", "None", "null"):
        return None
    mult = 1.0
    if s.endswith("亿"):
        s = s[:-1]
    elif s.endswith("万"):
        s, mult = s[:-1], 0.0001
    elif s.endswith("元"):
        s = s[:-1]
        mult = 1e-8
    try:
        return float(s) * mult
    except ValueError:
        return None


def load_fin(code, day):
    p = SNAP / day / f"fuyao_fin_{code}SH.csv"
    if not p.is_file():
        p = SNAP / day / f"fuyao_fin_{code}SZ.csv"
    if not p.is_file():
        cands = list((SNAP / day).glob(f"fuyao_fin_{code}*.csv"))
        if not cands:
            return None, None, None, None
        p = cands[0]
    inc, bal, csh, ind = [], [], [], {}
    with open(p, encoding="utf-8-sig") as f:
        for row in csv.reader(f):
            if not row:
                continue
            kind, tag, vals = row[0], row[1], row[2:]
            if kind == "利润表":
                inc.append((tag, dict(zip(INCOME_F, vals))))
            elif kind == "资产负债表":
                bal.append((tag, dict(zip(BALANCE_F, vals))))
            elif kind == "现金流量表":
                csh.append((tag, dict(zip(CASH_F, vals))))
            elif kind == "财务指标":
                ind = dict(v.split("=", 1) for v in row[2:] if "=" in v)
    return inc, bal, csh, ind


def quarter_of(tag):
    m = re.match(r"(\d{4})Q(\d)", tag)
    return (int(m.group(1)), int(m.group(2))) if m else (0, 0)


def single_quarter(inc):
    """最新累计行 − 上一行（同年上一季）→ 单季"""
    if len(inc) < 2:
        return None
    (t1, v1), (t0, v0) = inc[0], inc[1]
    y1, q1 = quarter_of(t1)
    y0, q0 = quarter_of(t0)
    if y1 != y0 or q1 - q0 != 1:
        return None
    out = {"期": t1}
    for k in INCOME_F:
        a, b = num(v1.get(k)), num(v0.get(k))
        out[k] = None if (a is None or b is None) else round(a - b, 2)
    return out


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return None
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def quantile(xs, q):
    """线性插值分位数（xs 须非空正数列表，0<=q<=1）"""
    xs = sorted(xs)
    n = len(xs)
    if n == 0:
        return None
    idx = (n - 1) * q
    lo = int(idx)
    hi = min(lo + 1, n - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (idx - lo)


def pctile_rank(series, x):
    s = [v for v in series if v is not None and v > 0]
    if not s or x is None or x <= 0:
        return None
    return sum(1 for v in s if v < x) / len(s) * 100.0


def pick_day(arg):
    if arg:
        return arg
    dirs = sorted([d.name for d in SNAP.iterdir() if d.is_dir() and re.fullmatch(r"\d{8}", d.name)])
    return dirs[-1] if dirs else None


# ---------- 东财 Datacenter：L9 历史分位 & 反向 DCF ----------
def _dc_get(params, timeout=30):
    q = urllib.parse.urlencode(params, safe="()=", encoding="utf-8")
    req = urllib.request.Request(
        DC + "?" + q,
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://data.eastmoney.com/"},
    )
    for _ in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                js = json.loads(r.read().decode("utf-8"))
                return (js.get("result") or {}).get("data") or []
        except Exception:
            time.sleep(0.8)
    return None


def fetch_l9_valhist(code6, day):
    """拉取东财 RPT_VALUEANALYSIS_DET（L9 历史估值序列，2018-01 起）并落盘缓存。"""
    cache = SNAP / day / f"l9_valhist_{code6}.json"
    if cache.is_file():
        return json.loads(cache.read_text("utf-8-sig")), cache
    data = _dc_get(
        dict(
            reportName="RPT_VALUEANALYSIS_DET",
            columns="TRADE_DATE,PE_TTM,PB_MRQ,TOTAL_MARKET_CAP,TOTAL_SHARES",
            filter=f'(SECURITY_CODE="{code6}")',
            pageNumber=1,
            pageSize=3000,
            sortColumns="TRADE_DATE",
            sortTypes=1,
        )
    )
    if data:
        cache.write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    return data, cache


def fetch_dcf_raw(code6, day):
    """拉取东财三表用于反向 DCF（所有者盈余、净现金、5 年营收 CAGR）并落盘缓存。"""
    cache = SNAP / day / f"dcf_raw_{code6}.json"
    if cache.is_file():
        return json.loads(cache.read_text("utf-8-sig")), cache
    secucode = f"{code6}.{'SH' if code6[0] in '56' else 'SZ'}"
    inc = _dc_get(
        dict(
            reportName="RPT_F10_FINANCE_GINCOME",
            columns="REPORT_DATE,TOTAL_OPERATE_INCOME,PARENT_NETPROFIT",
            filter=f'(SECUCODE="{secucode}")',
            pageNumber=1,
            pageSize=40,
            sortColumns="REPORT_DATE",
            sortTypes=-1,
        )
    )
    cf = _dc_get(
        dict(
            reportName="RPT_F10_FINANCE_GCASHFLOW",
            columns="REPORT_DATE,NETCASH_OPERATE,CONSTRUCT_LONG_ASSET",
            filter=f'(SECUCODE="{secucode}")',
            pageNumber=1,
            pageSize=40,
            sortColumns="REPORT_DATE",
            sortTypes=-1,
        )
    )
    bal = _dc_get(
        dict(
            reportName="RPT_F10_FINANCE_GBALANCE",
            columns="ALL",
            filter=f'(SECUCODE="{secucode}")',
            pageNumber=1,
            pageSize=3,
            sortColumns="REPORT_DATE",
            sortTypes=-1,
        )
    )
    if inc is None and cf is None and bal is None:
        return None, cache
    pack = {"inc": inc or [], "cf": cf or [], "bal": bal or []}
    cache.write_text(json.dumps(pack, ensure_ascii=False), "utf-8")
    return pack, cache


def _dcf_ev(s0, g, r=0.10, term=0.02, years=5):
    pv = 0.0
    s = s0
    for n in range(1, years + 1):
        s *= 1.0 + g
        pv += s / ((1.0 + r) ** n)
    tv = s * (1.0 + term) / (r - term)
    return pv + tv / ((1.0 + r) ** years)


def implied_growth(s0, target_ev, r=0.10, term=0.02, years=5):
    if s0 is None or target_ev is None or s0 <= 0 or target_ev <= 0:
        return None
    lo, hi = -0.60, 3.0
    if _dcf_ev(s0, lo, r, term, years) > target_ev:
        return None
    for _ in range(120):
        m = (lo + hi) / 2.0
        if _dcf_ev(s0, m, r, term, years) < target_ev:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2.0


def implied_return(s0, target_ev, g, term=0.02, years=5):
    """给定 5 年增速 g 与终值增速 term，反解现价对应的年化内含回报率 r。"""
    if s0 is None or target_ev is None or s0 <= 0 or target_ev <= 0 or g is None:
        return None
    lo, hi = term + 0.002, 1.0
    if _dcf_ev(s0, g, hi, term, years) > target_ev:
        return hi
    if _dcf_ev(s0, g, lo, term, years) < target_ev:
        return lo
    for _ in range(120):
        m = (lo + hi) / 2.0
        if _dcf_ev(s0, g, m, term, years) > target_ev:
            lo = m
        else:
            hi = m
    return (lo + hi) / 2.0


def detect_outliers(peers, manual_exclude):
    """统一异常值判定：优先用户 --exclude；否则自动识别 <=0 或高于组内中位 5 倍的极端离群值。"""
    if manual_exclude:
        return set(manual_exclude), "用户显式指定"
    pb_vals = [p["pb_mrq"] for p in peers if p.get("pb_mrq") and p["pb_mrq"] > 0]
    ps_vals = [p["ps_ttm"] for p in peers if p.get("ps_ttm") and p["ps_ttm"] > 0]
    pb_med = median(pb_vals) if pb_vals else None
    ps_med = median(ps_vals) if ps_vals else None
    odd = set()
    for p in peers:
        t = p["ticker"]
        pb = p.get("pb_mrq")
        ps = p.get("ps_ttm")
        if pb is not None and (pb <= 0 or (pb_med and pb > pb_med * 5)):
            odd.add(t)
        if ps is not None and (ps <= 0 or (ps_med and ps > ps_med * 5)):
            odd.add(t)
    return odd, "自动规则（≤0 或高于组内中位 5 倍）"


def main():
    ap = argparse.ArgumentParser(description="研究报告派生指标表生成器（含 L9 历史分位与反向 DCF）")
    ap.add_argument("code")
    ap.add_argument("--date")
    ap.add_argument("--shares", type=float, help="总股本（亿股）")
    ap.add_argument("--equity", type=float, help="归母权益（亿元）")
    ap.add_argument("--rev-ttm", dest="rev", type=float, help="营收 TTM（亿元）")
    ap.add_argument("--exclude", help="手动剔除的同行 6 位代码，逗号分隔")
    ap.add_argument("--no-l9", action="store_true", help="跳过东财 L9 历史分位")
    ap.add_argument("--no-dcf", action="store_true", help="跳过东财反向 DCF")
    ap.add_argument("--financial", action="store_true", help="标记金融股（跳过反向 DCF）")
    ap.add_argument("--check", action="store_true", help="校验模式（只打印不覆写已有派生表）")
    args = ap.parse_args()

    code6 = re.sub(r"\D", "", args.code)[:6]
    day = pick_day(args.date)
    if not day:
        sys.exit("找不到数据快照目录")
    (SNAP / day).mkdir(parents=True, exist_ok=True)

    inc, bal, csh, ind = load_fin(code6, day)
    if inc is None:
        sys.exit(f"{day} 下没有 fuyao_fin_{code6}*.csv，先跑 fuyao.py fin")

    val_path = SNAP / day / "fuyao_val.json"
    items = json.loads(val_path.read_text("utf-8-sig"))["data"]["item"] if val_path.is_file() else []
    me = next((x for x in items if x["ticker"] == code6), None)
    peers = [x for x in items if x["ticker"] != code6] if me else []

    # 收盘价：优先腾讯快照（带 is_close），次选 fuyao kline
    qp = sorted((SNAP / day).glob("quotes_*.json"))
    price, ts, is_close, price_src = None, None, None, None
    if qp:
        q = json.loads(qp[-1].read_text("utf-8-sig"))
        key = ("sh" if code6[0] in "56" else "sz") + code6
        if key in q.get("quotes", {}):
            price = q["quotes"][key]["price"]
            ts, is_close = q.get("data_ts"), q.get("is_close")
            price_src = f"腾讯 `qt.gtimg.cn` · data_ts={ts} · is_close={is_close}"
    kp = list((SNAP / day).glob(f"fuyao_kline_{code6}*.csv"))
    hi = lo = hi_d = lo_d = None
    if kp:
        rows = list(csv.DictReader(open(kp[0], encoding="utf-8-sig")))
        if rows:
            hrow = max(rows, key=lambda r: float(r["高"]))
            lrow = min(rows, key=lambda r: float(r["低"]))
            hi, hi_d, lo, lo_d = float(hrow["高"]), hrow["日期"], float(lrow["低"]), lrow["日期"]
            if price is None:
                price = float(rows[-1]["收"])
                price_src = f"fuyao 前复权日K 最新收盘（{rows[-1]['日期']}）"

    # 拉取 L9 历史分位（可选）
    l9_data, l9_cache = (None, None)
    if not args.no_l9:
        l9_data, l9_cache = fetch_l9_valhist(code6, day)

    # 总市值：优先 现价×股本，次选 L9 最新 TOTAL_MARKET_CAP
    mcap = None
    if price and args.shares:
        mcap = price * args.shares
    elif l9_data and l9_data[-1].get("TOTAL_MARKET_CAP"):
        mcap = l9_data[-1]["TOTAL_MARKET_CAP"] / 1e8

    L = []
    L.append(f"# 派生指标表 · {me['name'] if me else code6}（{code6}）· {day}")
    L.append("")
    L.append("> **本表是全报告唯一的派生数值来源。** ①～⑦ 角色与汇总只允许**引用**，禁止自行重算；")
    L.append("> 需要新增派生指标（期望股价、情景、锚价带）时，**先回填本表再引用**。")
    L.append("> 每个数字都带「来源·口径」；填不了的写「待填」并说明缺口，不用估计值顶替。")
    L.append("")
    L.append("## 一、价格与规模")
    L.append("")
    L.append("| 指标 | 取值 | 来源·口径 |")
    L.append("|---|---|---|")
    L.append(f"| 收盘价 | {price if price else '待填'} | {price_src or '未取到'} |")
    L.append(f"| 总股本（亿股） | {args.shares if args.shares else '待填'} | 定期报告「股本」／F10 |")
    if price and args.shares:
        L.append(f"| 总市值（亿元） | {price * args.shares:.2f} | 收盘价 × 总股本 |")
    elif mcap:
        L.append(f"| 总市值（亿元） | {mcap:.2f} | 东财 L9 最新交易日总市值（待 `--shares` 复核） |")
    else:
        L.append("| 总市值（亿元） | 待填 | 需要股本 |")

    # 二、三表
    t_inc, v_inc = inc[0]
    sq = single_quarter(inc)
    t_bal, v_bal = bal[0] if bal else (None, {})
    t_csh, v_csh = csh[0] if csh else (None, {})
    L.append("")
    L.append(f"## 二、财务（{t_inc} 累计 / {sq['期'] if sq else '—'} 单季，单位：亿元）")
    L.append("")
    L.append("| 项目 | 累计 | 单季 | 来源·口径 |")
    L.append("|---|---:|---:|---|")
    for k in ["营业总收入", "营业成本", "归母净利", "净利润", "营业利润"]:
        L.append(f"| {k} | {num(v_inc.get(k))} | {(sq or {}).get(k, '—')} | fuyao 三表（**累计口径，单季＝累计差**） |")
    if v_inc.get("营业总收入"):
        rev_c, cost_c = num(v_inc.get("营业总收入")), num(v_inc.get("营业成本"))
        if rev_c and cost_c:
            L.append(f"| 毛利率（累计） | {(rev_c - cost_c) / rev_c * 100:.2f}% | — | (营收−营业成本)/营收 |")
    if sq and sq.get("营业总收入") and sq.get("营业成本"):
        L.append(f"| 毛利率（单季） | — | {(sq['营业总收入'] - sq['营业成本']) / sq['营业总收入'] * 100:.2f}% | 同上，单季口径 |")
    for k in ["经营现金流", "购建固定资产"]:
        L.append(f"| {k} | {num(v_csh.get(k))} | — | fuyao 现金流（累计） |")
    L.append(f"| 资产总计 | {num(v_bal.get('资产总计'))} | — | fuyao 资产负债表 |")
    L.append(f"| 负债合计 | {num(v_bal.get('负债合计'))} | — | 同上 |")
    L.append(f"| 所有者权益合计 | {num(v_bal.get('所有者权益合计'))} | — | 同上（含少数股东） |")
    L.append(f"| **归母权益** | {args.equity if args.equity else '待填'} | — | 定期报告「归属于母公司所有者权益合计」 |")
    if ind:
        L.append("")
        L.append("| 关键指标 | 值 | 口径 |")
        L.append("|---|---:|---|")
        for k in ["ROE(加权)", "ROE(扣非)", "毛利率", "净利率", "资产负债率", "速动比率", "存货周转", "营收同比", "归母同比"]:
            if k in ind:
                L.append(f"| {k} | {ind[k]} | fuyao indicators（**报告期累计，未年化**） |")

    # 三、估值快照
    L.append("")
    L.append("## 三、估值快照（fuyao 同一时点）")
    L.append("")
    L.append("| 指标 | 本标的 | 来源·口径 |")
    L.append("|---|---:|---|")
    if me:
        for k, lab in [("pe_ttm", "PE-TTM"), ("pe_mrq", "PE-MRQ"), ("pb_mrq", "PB-MRQ"), ("ps_ttm", "PS-TTM"), ("pcf_ttm", "PCF-TTM")]:
            L.append(f"| {lab} | {me.get(k)} | fuyao `/valuations/snapshot` |")
    else:
        L.append("| 快照 | 待填 | 缺少 `fuyao_val.json` 或未含本标的 |")
    if args.equity and args.shares:
        bps = args.equity / args.shares
        L.append(f"| **BPS（归母口径）** | {bps:.3f} 元 | 归母权益 ÷ 总股本 |")
        if me and price and me.get("pb_mrq"):
            bps2 = price / me["pb_mrq"]
            L.append(f"| BPS（fuyao 反推） | {bps2:.3f} 元 | 收盘 ÷ PB-MRQ；与归母口径差 {(bps2 / bps - 1) * 100:+.1f}% |")
    else:
        L.append("| BPS | 待填 | 需 `--shares` ＋ `--equity` |")

    # 四、L9 历史估值分位
    L.append("")
    L.append("## 四、L9 历史估值分位（东财 `RPT_VALUEANALYSIS_DET`，2018 起逐日）")
    L.append("")
    if args.no_l9:
        L.append("（已指定 `--no-l9`，跳过在线拉取）")
    elif l9_data:
        d0 = (l9_data[0].get("TRADE_DATE") or "")[:10]
        d1 = (l9_data[-1].get("TRADE_DATE") or "")[:10]
        pe_ser = [it.get("PE_TTM") for it in l9_data if it.get("PE_TTM") and it.get("PE_TTM") > 0]
        pb_ser = [it.get("PB_MRQ") for it in l9_data if it.get("PB_MRQ") and it.get("PB_MRQ") > 0]
        cur_pe = (me.get("pe_ttm") if me else None) or l9_data[-1].get("PE_TTM")
        cur_pb = (me.get("pb_mrq") if me else None) or l9_data[-1].get("PB_MRQ")
        L.append(f"样本区间：**{d0} → {d1}**（共 **{len(l9_data)}** 个交易日；原始落盘：`{l9_cache.relative_to(ROOT)}`）")
        L.append("")
        L.append("| 指标 | 当前值 | 中位数 | 30% 分位 | 70% 分位 | 历史区间（最小–最大） | 当前分位 | 有效样本 |")
        L.append("|---|---:|---:|---:|---:|:---:|---:|---:|")
        if pe_ser:
            p_pe = pctile_rank(pe_ser, cur_pe)
            cur_pe_s = f"{cur_pe:.2f}" if isinstance(cur_pe, (int, float)) else "—"
            L.append(
                f"| PE-TTM | {cur_pe_s} | {quantile(pe_ser, 0.5):.2f} | "
                f"{quantile(pe_ser, 0.3):.2f} | {quantile(pe_ser, 0.7):.2f} | "
                f"{min(pe_ser):.2f}–{max(pe_ser):.2f} | "
                f"**{p_pe:.1f}%** | {len(pe_ser)} 日（仅正值） |" if p_pe is not None else
                f"| PE-TTM | {cur_pe_s}（负/无） | {quantile(pe_ser, 0.5):.2f} | "
                f"{quantile(pe_ser, 0.3):.2f} | {quantile(pe_ser, 0.7):.2f} | "
                f"{min(pe_ser):.2f}–{max(pe_ser):.2f} | 不适用（当前为负） | {len(pe_ser)} 日（仅正值） |"
            )
        else:
            L.append("| PE-TTM | — | — | — | — | — | 无正值样本 | 0 |")
        if pb_ser:
            p_pb = pctile_rank(pb_ser, cur_pb)
            cur_pb_s = f"{cur_pb:.2f}" if isinstance(cur_pb, (int, float)) else "—"
            L.append(
                f"| PB-MRQ | {cur_pb_s} | {quantile(pb_ser, 0.5):.2f} | "
                f"{quantile(pb_ser, 0.3):.2f} | {quantile(pb_ser, 0.7):.2f} | "
                f"{min(pb_ser):.2f}–{max(pb_ser):.2f} | "
                f"**{p_pb:.1f}%** | {len(pb_ser)} 日 |" if p_pb is not None else
                f"| PB-MRQ | {cur_pb_s} | {quantile(pb_ser, 0.5):.2f} | "
                f"{quantile(pb_ser, 0.3):.2f} | {quantile(pb_ser, 0.7):.2f} | "
                f"{min(pb_ser):.2f}–{max(pb_ser):.2f} | — | {len(pb_ser)} 日 |"
            )
        L.append("")
        L.append("⚠️ 分位只是温度计，不是开关；若公司发生资产重组/注入/行业逻辑剧变，历史分位须标明作废。")
    else:
        L.append("未取到（东财 `RPT_VALUEANALYSIS_DET` 接口超时或无数据；请稍后重试，禁止用快照拼分位）")

    # 五、同行中位数
    L.append("")
    L.append("## 五、同行中位数（**两个口径都算，同表必须同一样本**）")
    L.append("")
    pb_med_all = pb_med_clean = ps_med_all = ps_med_clean = None
    if peers:
        manual_ex = [re.sub(r"\D", "", x)[:6] for x in (args.exclude or "").split(",") if x.strip()]
        odd, odd_rule = detect_outliers(peers, manual_ex)
        pbs = [(p["ticker"], p["pb_mrq"]) for p in peers if p.get("pb_mrq") is not None]
        pss = [(p["ticker"], p["ps_ttm"]) for p in peers if p.get("ps_ttm") is not None]
        pes = [(p["ticker"], p["pe_ttm"]) for p in peers if p.get("pe_ttm") is not None and 0 < p["pe_ttm"] <= 200]
        L.append(f"样本池：{len(peers)} 家 —— " + "、".join(f"{p['name']}({p['ticker']})" for p in peers))
        L.append(f"异常值剔除规则：{odd_rule}；本组剔除：{'、'.join(sorted(odd)) or '无'}")
        L.append("")
        L.append("| 指标 | 口径 | 中位 | 样本声明 |")
        L.append("|---|---|---:|---|")
        if pbs:
            pb_med_all = median([v for _, v in pbs])
            L.append(f"| PB-MRQ | 含全部同业 | {pb_med_all:.3f} | {len(pbs)} 家全含 |")
            keep_pb = [(t, v) for t, v in pbs if t not in odd]
            pb_med_clean = median([v for _, v in keep_pb]) if keep_pb else None
            L.append(f"| PB-MRQ | 剔异常值 | {f'{pb_med_clean:.3f}' if pb_med_clean is not None else '—'} | {len(keep_pb)} 家，剔 {'、'.join(sorted(odd)) or '无'} |")
        if pss:
            ps_med_all = median([v for _, v in pss])
            L.append(f"| PS-TTM | 含全部同业 | {ps_med_all:.3f} | {len(pss)} 家全含 |")
            keep_ps = [(t, v) for t, v in pss if t not in odd]
            ps_med_clean = median([v for _, v in keep_ps]) if keep_ps else None
            L.append(f"| PS-TTM | 剔异常值 | {f'{ps_med_clean:.3f}' if ps_med_clean is not None else '—'} | {len(keep_ps)} 家，剔 {'、'.join(sorted(odd)) or '无'} |")
        if pes:
            pe_med_all = median([v for _, v in pes])
            keep_pe = [(t, v) for t, v in pes if t not in odd]
            pe_med_clean = median([v for _, v in keep_pe]) if keep_pe else None
            L.append(f"| PE-TTM | 有效正值（0<PE≤200） | {pe_med_all:.2f} | {len(pes)} 家正值（自动剔负值/极值） |")
            if odd:
                L.append(f"| PE-TTM | 有效正值且剔异常 | {f'{pe_med_clean:.2f}' if pe_med_clean is not None else '—'} | {len(keep_pe)} 家，另剔 {'、'.join(sorted(odd))} |")
        else:
            L.append("| PE-TTM | 有效正值 | — | 同业全为负值或极值，不适用 |")
    else:
        L.append("（快照里没有同业，先跑 `fuyao.py val <本标的>,<同业2-4只>`）")

    # 六、反向 DCF（所有者盈余与隐含预期）
    L.append("")
    L.append("## 六、反向 DCF 体检（所有者盈余 · r=10% · 终值 g=2% · 5 年）")
    L.append("")
    if args.financial:
        L.append("（已标记金融股：金融业无「所有者盈余」概念，反向 DCF 不适用，请改用 PEV / PB-ROE ＋ 股息率）")
    elif args.no_dcf:
        L.append("（已指定 `--no-dcf`，跳过在线拉取）")
    else:
        pack, dcf_cache = fetch_dcf_raw(code6, day)
        if not pack or not mcap:
            L.append("未取到（东财三表接口超时或缺少总市值；不作估算顶替）")
        else:
            rev_y = {}
            for it in pack["inc"]:
                d = (it.get("REPORT_DATE") or "")[:10]
                if d.endswith("12-31") and it.get("TOTAL_OPERATE_INCOME"):
                    rev_y[int(d[:4])] = it["TOTAL_OPERATE_INCOME"]
            oe_y = {}
            for it in pack["cf"]:
                d = (it.get("REPORT_DATE") or "")[:10]
                if d.endswith("12-31"):
                    o, c = it.get("NETCASH_OPERATE"), it.get("CONSTRUCT_LONG_ASSET")
                    if o is not None and c is not None:
                        oe_y[int(d[:4])] = (o - c) / 1e8
            yrs = sorted(oe_y.keys())[-3:]
            oe3 = [oe_y[y] for y in yrs]
            oe_avg = sum(oe3) / len(oe3) if oe3 else None

            netcash, bs_date = None, None
            if pack["bal"]:
                b = pack["bal"][0]
                g = lambda k: (b.get(k) or 0)
                cash = g("MONETARYFUNDS") + g("TRADE_FINASSET_NOTFVTPL") + g("TRADE_FINASSET2FVTPL")
                debt = (g("SHORT_LOAN") + g("NONCURRENT_LIAB_1YEAR") + g("LONG_LOAN")
                        + g("BOND_PAYABLE") + g("LEASE_LIAB"))
                netcash = (cash - debt) / 1e8
                bs_date = (b.get("REPORT_DATE") or "")[:10]

            # 净现金为正用 EV，净负债用股权口径（避免重复扣负债）
            if netcash is not None and netcash > 0:
                target_ev, ev_mode = mcap - netcash, "EV（总市值 − 净现金）"
            else:
                target_ev, ev_mode = mcap, "股权口径（净负债不重复扣减）"

            rev_yrs = sorted(rev_y.keys())
            cagr5 = None
            if len(rev_yrs) >= 2:
                y_end = rev_yrs[-1]
                y_start = y_end - 5 if (y_end - 5) in rev_y else rev_yrs[0]
                span = y_end - y_start
                if span > 0 and rev_y[y_start] > 0 and rev_y[y_end] > 0:
                    cagr5 = (rev_y[y_end] / rev_y[y_start]) ** (1.0 / span) - 1.0

            L.append(f"原始落盘：`{dcf_cache.relative_to(ROOT)}`｜资产负债表日期：{bs_date or '—'}｜口径：**{ev_mode}**")
            L.append("")
            L.append("| 指标 | 数值 | 说明 |")
            L.append("|---|---:|:---|")
            L.append(f"| 近 3 年所有者盈余（{'/'.join(map(str, yrs)) or '—'}） | {' / '.join(f'{x:.1f}' for x in oe3) or '—'} 亿 | OCF − 购建固定资产等 |")
            L.append(f"| 三年平均所有者盈余 | {f'{oe_avg:.2f} 亿' if oe_avg is not None else '—'} | 反向 DCF 起点 S0 |")
            L.append(f"| 净现金（正=净现金/负=净负债） | {f'{netcash:+.2f} 亿' if netcash is not None else '—'} | 货币+交易性金融 − 全部有息含租赁 |")
            if oe_avg is not None and oe_avg > 0:
                cr = oe_avg / mcap * 100.0
                g_imp = implied_growth(oe_avg, target_ev)
                g_use = max(-0.03, min(0.25, cagr5)) if cagr5 is not None else None
                r_imp = implied_return(oe_avg, target_ev, g_use) if g_use is not None else None
                L.append(f"| 现金回报率（OE均值 ÷ 市值） | **{cr:.2f}%** | 每 1 元市值年产自由现金 |")
                L.append(f"| 现价隐含 5 年增速（r=10%） | **{f'{g_imp*100:+.1f}%' if g_imp is not None else '无解'}** | 支撑现价需连续 5 年达此增速 |")
                L.append(f"| 历史营收 CAGR（参考） | {f'{cagr5*100:+.1f}%' if cagr5 is not None else '—'} | 用于内含回报测算（截断在 -3%~25%） |")
                L.append(f"| **内含回报率** | **{f'{r_imp*100:.2f}%' if r_imp is not None else '—'}** | ≥15% 便宜 / 10–15% 合理 / <8% 贵（周期高点须打 6–7 折） |")
            else:
                L.append("| 反向 DCF 判定 | **不适用** | 近 3 年平均所有者盈余 ≤ 0（亏损或重扩张期），请改用 PB/PS/重置底 |")

    # 七、动态锚价
    L.append("")
    L.append("## 七、基础锚价（只允许用本表的 BPS / 动态同业中位 / 营收TTM 计算）")
    L.append("")
    if args.equity and args.shares and price:
        bps = args.equity / args.shares
        L.append("| 锚 | 算式 | 价格 | 相对现价 |")
        L.append("|---|---|---:|---:|")
        anchors = [(1.2, "PB 1.2"), (1.0, "PB 1.0（账面净资产）")]
        if pb_med_all is not None:
            anchors.insert(1, (pb_med_all, f"PB {pb_med_all:.2f}（同业中位·含全部）"))
        if pb_med_clean is not None and pb_med_clean != pb_med_all:
            anchors.insert(2, (pb_med_clean, f"PB {pb_med_clean:.2f}（同业中位·剔异常）"))
        for mult, lab in anchors:
            p = mult * bps
            L.append(f"| {lab} | {mult:.3f} × {bps:.3f} | **{p:.2f}** | {(p / price - 1) * 100:+.1f}% |")
        if args.rev and ps_med_all is not None:
            p = ps_med_all * args.rev / args.shares
            L.append(f"| PS 中位（含全部） | {ps_med_all:.3f} × {args.rev} ÷ {args.shares} | **{p:.2f}** | {(p / price - 1) * 100:+.1f}% |")
        if args.rev and ps_med_clean is not None and ps_med_clean != ps_med_all:
            p = ps_med_clean * args.rev / args.shares
            L.append(f"| PS 中位（剔异常） | {ps_med_clean:.3f} × {args.rev} ÷ {args.shares} | **{p:.2f}** | {(p / price - 1) * 100:+.1f}% |")
    else:
        L.append("待填：需要 `--shares` + `--equity`（PS 锚还需 `--rev-ttm`）。**缺参数时宁可不给锚价。**")

    # 八、250 日区间
    if hi:
        L.append("")
        L.append("## 八、250 日区间（fuyao 前复权日K）")
        L.append("")
        L.append(f"- 区间最高 **{hi}**（{hi_d}）、最低 **{lo}**（{lo_d}）")
        if price:
            L.append(f"- 现价距最高 **{(price / hi - 1) * 100:+.1f}%**，距最低 **{(price / lo - 1) * 100:+.1f}%**")

    L.append("")
    L.append("## 九、必须人工填、且必须写算式的两项")
    L.append("")
    L.append("| 项目 | 要求 |")
    L.append("|---|---|")
    L.append("| **期望股价** | 概率 × 各情景股价之和，**算式原样写进报告**（例：0.20×3.80＋0.35×4.50＋0.30×5.80＋0.15×6.80＝5.09） |")
    L.append("| **情景矩阵** | 每档写清主锚年份、核心假设（营收/毛利率/扣非净利等）、倍数及依据，且四档概率合计 100% |")
    L.append("")
    L.append(f"*生成时间 {dt.datetime.now():%Y-%m-%d %H:%M}；快照目录 `数据快照/{day}/`。*")

    out = SNAP / day / f"派生指标_{code6}_{day}.md"
    text = "\n".join(L)
    if args.check:
        if out.is_file():
            same = (out.read_text("utf-8-sig").splitlines()[:-1] == text.splitlines()[:-1])
            print(f"[check] 已有派生表与当前计算{'一致' if same else '存在差异'}：{out.relative_to(ROOT)}")
        else:
            print(f"[check] 尚未生成派生表：{out.relative_to(ROOT)}")
        return

    out.write_text(text, "utf-8")
    print(text)
    print(f"\n落盘：{out.relative_to(ROOT)}")
    print("下一步：①～⑦ 角色与汇总**只引用本表**；新派生指标先回填本表。")


if __name__ == "__main__":
    main()
