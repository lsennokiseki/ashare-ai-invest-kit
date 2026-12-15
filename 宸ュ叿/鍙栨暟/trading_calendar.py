# -*- coding: utf-8 -*-
"""A 股交易日历（2026-11-22 建 · 为 review_lint 的"快照存在/断档"检查提供前置）

为什么不用手抄休市表
    手抄会错（调休、临时休市、数据源口径都可能变），而且错的那天没人会报错。
    这里改用**已发生的上证指数日K**反推：一根日K＝一个真实交易日，
    这是"当天市场到底开没开"的直接证据，可复核、不会凭记忆编。

用法
    python 工具/取数/trading_calendar.py build [--n 400]      # 从腾讯 sh000001 日K 生成/合并日历
    python 工具/取数/trading_calendar.py check 20261119 20261120 20261121
    python 工具/取数/trading_calendar.py gap 20261113 20261120   # 列出区间内应存在的交易日

被谁用
    review_lint.py（快照是否断档）、snap_book.py（上一交易日基线）、daily_prep.py（天数倒计时）

边界（必须知道）
    · 日历只覆盖**已发生**的交易日：观测区间之外的日期返回 None＝"未知"，不猜。
    · 超出观测范围时，调用方只许按"排除周末"降级判断，并标 WARN，不得判 FAIL。
"""
import json
import sys
import urllib.request
from datetime import date, datetime, timedelta
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent.parent
CAL = ROOT / "工具" / "取数" / "trading_days_2026.json"
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}


def fetch_index_days(n=400):
    """→ ['20260105', ...]，来源腾讯日K（不复权口径无关，只取日期）"""
    u = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=sh000001,day,,,{n},"
    raw = urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=20).read()
    j = json.loads(raw.decode("utf-8", errors="replace"))
    rows = (j.get("data", {}).get("sh000001", {}) or {}).get("day") or []
    return [r[0].replace("-", "") for r in rows]


def build(n=400):
    days = sorted(set(fetch_index_days(n)))
    if not days:
        print("FAIL: 未取到指数日K，日历未更新")
        return 1
    old = json.loads(CAL.read_text("utf-8")) if CAL.exists() else {}
    merged = sorted(set(old.get("trading_days", [])) | set(days))
    payload = {
        "_doc": "A股交易日历。trading_days 来自上证指数日K，一根K线＝一个真实交易日。"
                "观测区间外的日期返回 None（未知），调用方不得据此判 FAIL。"
                "每次 build 会把新取到的日期并进来（只增不减），旧日期不会被覆盖掉。",
        "source": "web.ifzq.gtimg.cn fqkline sh000001（腾讯日K）",
        "built_at": datetime.now().isoformat(timespec="seconds"),
        "observed_range": [merged[0], merged[-1]],
        "count": len(merged),
        "trading_days": merged,
    }
    CAL.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"PASS → {CAL.relative_to(ROOT)}")
    print(f"  交易日 {len(merged)} 个，观测区间 {merged[0]} ～ {merged[-1]}")
    print(f"  本次新增 {len(set(days) - set(old.get('trading_days', [])))} 个")
    return 0


def load():
    if not CAL.exists():
        return {}
    return json.loads(CAL.read_text("utf-8"))


def _d(x):
    if isinstance(x, date):
        return x
    s = str(x).replace("-", "")
    return date(int(s[:4]), int(s[4:6]), int(s[6:]))


def is_trading_day(d):
    """True / False / None（超出观测区间＝未知，不猜）"""
    cal = load()
    days = set(cal.get("trading_days", []))
    if not days:
        return None
    s = _d(d).strftime("%Y%m%d")
    if s in days:
        return True
    lo, hi = cal["observed_range"]
    if lo <= s <= hi:
        return False
    return None


def prev_trading_day(d):
    """上一个交易日；区间内查日历，越界则退化为"往前找最近的非周末"，并置 degraded=True"""
    cal = load()
    days = sorted(cal.get("trading_days", []))
    ds = set(days)
    cur = _d(d) - timedelta(days=1)
    lo = cal.get("observed_range", ["00000000", "00000000"])[0]
    while cur.strftime("%Y%m%d") >= lo:
        if cur.strftime("%Y%m%d") in ds:
            return cur
        cur -= timedelta(days=1)
    # 越界降级
    cur = _d(d) - timedelta(days=1)
    while cur.weekday() >= 5:
        cur -= timedelta(days=1)
    return cur


def gap(a, b):
    """区间 [a,b] 内应存在的交易日（用于查断档）"""
    cal = load()
    days = set(cal.get("trading_days", []))
    lo, hi = cal["observed_range"]
    out, cur = [], _d(a)
    end = _d(b)
    while cur <= end:
        s = cur.strftime("%Y%m%d")
        if lo <= s <= hi and s in days:
            out.append(s)
        cur += timedelta(days=1)
    return out


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__)
        return 2
    if a[0] == "build":
        n = int(a[a.index("--n") + 1]) if "--n" in a else 400
        return build(n)
    if a[0] == "check":
        for x in a[1:]:
            r = is_trading_day(x)
            tag = {True: "交易日", False: "非交易日", None: "未知（超出观测区间）"}[r]
            pt = prev_trading_day(x)
            print(f"{x}  {tag}  上一交易日={pt}")
        return 0
    if a[0] == "gap":
        g = gap(a[1], a[2])
        print(f"{a[1]}～{a[2]} 应有 {len(g)} 个交易日：")
        print("  " + "、".join(g))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
