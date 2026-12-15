# -*- coding: utf-8 -*-
"""iFinD MCP（L8 行业高频）取数封装 —— 与 fetch.py 并列的取数出口。

用法：
  python 工具/取数/ifind.py edb "现货价:磷酸一铵"
  python 工具/取数/ifind.py edb "SCFI:综合指数" --days 60 --name G9_SCFI
  python 工具/取数/ifind.py edb "现货价:Brent原油" --from 2026-11-10 --to 2026-11-20
  python 工具/取数/ifind.py edb "SCFI:综合指数" --force   # 无视缓存，强制联网（数据被修订时用）
  python 工具/取数/ifind.py --all                          # 配置中的高频指标一次全刷（建议每周五收盘后）
  python 工具/取数/ifind.py search "钾肥 港口库存"
  python 工具/取数/ifind.py raw future future_quotes "沪金连续、沪铜连续在2026-11-20的收盘价"
  python 工具/取数/ifind.py tools edb          # 列工具（不扣配额）

硬约束（见 方法论/工具说明/数据取数规范.md 硬规则 11、12）：
  1. 一次只查一个指标——多指标用「、」拼接，接口只返回第一个，其余静默丢弃；
  2. query 必须带完整年月——本脚本自动拼「2026年8月20日至2026年11月20日」，
     不再手写出「202608-202611」这种会被解析成上一年数据的写法；
  3. 取到即落盘 数据快照/YYYYMMDD/，复盘读本地，不重复请求同一区间；
  4. 每次 tools/call 记一笔到 数据快照/iFinD配额台账.json（试用版总额度 2000）；
  5. 指标名照 方法论/工具说明/iFinD指标名对照表.md 抄，不要为已知指标跑 search。

节流器（2026-11-22 加 · 诊断 O-6，频度表＝工具/取数/hf_freq.json）
  · 每次联网前依次过两道闸：
      ① **缓存闸** cache_get：距上次成功取数不超过 ttl_days 且没加 --force → 直接读
         `数据快照/hf_cache/<指标>.json`，**不联网、不扣配额**，控制台打印「（缓存，N 天前）」；
      ② **配额闸** quota_guard：剩余额度（budget − used）< quota_floor(200) 时，
         priority≥2 的指标**禁止联网**（priority=1 照常放行——它是证伪线原料）。
  · 联网成功后写 `数据快照/hf_cache/<指标>.json`（含 fetched_date／value／rows），再记台账。
  · 按频度表一次全刷：`--all`（周频项自动按 60 天窗口取）。回滚办法：把 hf_freq.json
    里全部 ttl_days 改成 0，即退回"每次联网"的旧行为。

返回：控制台给表 + 最新值/前值/变化；盘里给 <name>.csv（utf-8-sig，Excel 直开）+ <name>.json（原文）。
退出码：0＝成功（含缓存命中）｜1＝接口报错｜2＝被配额闸拦下（未联网）
"""
import argparse
import csv
import datetime as dt
import json
import os
import pathlib
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve()
ROOT = HERE.parents[2]                      # 工具/取数/ifind.py → 工作区根
SNAP_ROOT = ROOT / "数据快照"
LEDGER = SNAP_ROOT / "iFinD配额台账.json"
HF_FREQ = HERE.parent / "hf_freq.json"        # 频度/优先级表（2026-11-22 建 · O-6）
HF_CACHE = SNAP_ROOT / "hf_cache"             # 缓存目录（每个指标一份 json）
QUOTA_FLOOR = 200                             # 剩余额度低于此值时，priority>=2 禁联网
BUDGET = 2000
_IFIND_CALL = None
_IFIND_LIST_TOOLS = None


def _load_ifind_skill():
    """延迟加载 iFinD 技能插件，缺失时给出友好降级提示。"""
    global _IFIND_CALL, _IFIND_LIST_TOOLS
    if _IFIND_CALL is not None and _IFIND_LIST_TOOLS is not None:
        return _IFIND_CALL, _IFIND_LIST_TOOLS

    skill_root = pathlib.Path(os.environ.get("IFIND_SKILL_DIR", "")) if os.environ.get("IFIND_SKILL_DIR") else None
    if skill_root is None:
        for cand in [ROOT / ".dsh/skills/ifind-finance-data",
                     pathlib.Path.home() / ".dsh/skills/ifind-finance-data"]:
            if (cand / "scripts" / "call.py").is_file():
                skill_root = cand
                break
    if skill_root is None:
        print(
            "未启用或未找到 iFinD 技能插件（可选进阶数据源）。\n"
            "如需使用：请将 iFinD 技能置于 <工作区>/.dsh/skills/ifind-finance-data "
            "或设置环境变量 IFIND_SKILL_DIR；日常纯免费复盘无需 iFinD，"
            "请保持 workspace_config.json 中 integrations.ifind_enabled=false。",
            file=sys.stderr,
        )
        sys.exit(1)

    if str(skill_root) not in sys.path:
        sys.path.insert(0, str(skill_root))
    try:
        from scripts.call import call as ifind_call, list_tools as ifind_list_tools  # noqa: E402
    except Exception as exc:  # pragma: no cover
        print(
            f"无法加载 iFinD 技能插件（{skill_root}）：{exc}\n"
            "请检查个人凭据与 MCP 配置（如 mcp_config.json），或关闭 integrations.ifind_enabled 降级使用免费数据源。",
            file=sys.stderr,
        )
        sys.exit(1)
    _IFIND_CALL = ifind_call
    _IFIND_LIST_TOOLS = ifind_list_tools
    return _IFIND_CALL, _IFIND_LIST_TOOLS


# ---------- 配额台账 ----------
def ledger_read():
    data = {"budget": BUDGET, "used": 0, "log": []}
    if LEDGER.exists():
        try:
            data = json.loads(LEDGER.read_text("utf-8-sig"))
        except Exception:
            pass
    data.setdefault("budget", BUDGET)
    data.setdefault("log", [])
    return data


def ledger_add(entry):
    data = ledger_read()
    data["used"] = int(data.get("used", 0)) + 1
    data["log"].append(entry)
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    LEDGER.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    return data["used"], data["budget"] - data["used"]


# ---------- 节流器：频度表 / 缓存 / 配额闸（2026-11-22 加 · O-6）----------
def load_freq():
    """→ 频度表；缺文件就返回空表（＝全部按"不缓存、priority 2"的保守口径走）"""
    if not HF_FREQ.exists():
        return {}
    try:
        return json.loads(HF_FREQ.read_text("utf-8"))
    except Exception as exc:
        print(f"⚠ 频度表解析失败（{exc}）→ 本轮按不缓存处理：{HF_FREQ.name}")
        return {}


def hf_spec(name):
    """指标 → {'freq','ttl_days','priority','unit','note','known'}；表里没有就按保守默认"""
    tab = load_freq()
    ind = (tab.get("indicators") or {})
    floor = int(tab.get("quota_floor", QUOTA_FLOOR))
    if name in ind:
        d = dict(ind[name])
        d["known"] = True
        d["floor"] = floor
        return d
    return {"freq": "?", "ttl_days": 0, "priority": 2, "unit": "", "known": False,
            "floor": floor,
            "note": "不在 hf_freq.json 里 → 按 ttl=0（不缓存）、priority=2（额度紧张时禁网）处理；"
                    "确认指标全名后请补进频度表"}


def cache_get(name, ttl_days):
    """→ (hit, rows, meta)。ttl_days<=0 表示不缓存。

    命中的判据是 **抓取日期距今 ≤ ttl_days 个自然日**（ttl=6 即"一周内复用"）。
    """
    if ttl_days <= 0:
        return False, None, None
    p = HF_CACHE / f"{slug(name)}.json"
    if not p.exists():
        return False, None, None
    try:
        d = json.loads(p.read_text("utf-8"))
        age = (dt.date.today() - dt.date.fromisoformat(d["fetched_date"])).days
    except Exception:
        return False, None, None
    if age <= ttl_days:
        return True, d.get("rows"), {"cached": True, "age_days": age,
                                     "fetched_date": d["fetched_date"],
                                     "value": d.get("value"), "path": p}
    return False, None, None


def cache_put(name, spec, rows, value, params):
    """联网成功后落缓存。存 rows 与 value，并留 fetched_date／fetched_at 供下游判断新旧。"""
    HF_CACHE.mkdir(parents=True, exist_ok=True)
    p = HF_CACHE / f"{slug(name)}.json"
    now = dt.datetime.now()
    payload = {"name": name, "fetched_date": now.date().isoformat(),
               "fetched_at": now.isoformat(timespec="seconds"),
               "freq": spec.get("freq"), "ttl_days": spec.get("ttl_days"),
               "priority": spec.get("priority"), "unit": spec.get("unit", ""),
               "value": value, "rows": rows, "params": params,
               "source": "iFinD edb·get_edb_data"}
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=1), "utf-8")
    return p


def ledger_remain():
    """→ (台账剩余, 未逐条登记的历史消耗, 实际可支配)

    为什么要三个数：`used` 只记**本脚本经手**的联网笔数，早期建库／首轮验证／候选池
    财务等消耗没有逐条进 log，记在 `prior_unlogged` 里。只看 `used` 会把余额高估
    几十次（2026-11-22 实测：used=16，但用户报的页面读数是 90/2000）。
    → 门限判断一律用**实际可支配**（budget − used − prior_unlogged）。
    """
    led = ledger_read()
    budget = int(led.get("budget", BUDGET))
    used = int(led.get("used", 0))
    prior = int(led.get("prior_unlogged", 0) or 0)
    return budget - used, prior, budget - used - prior


def quota_line():
    """一行配额口径（台账剩余／未登记／实际可支配），供每次取数后打印"""
    remain_led, prior, avail = ledger_remain()
    led = ledger_read()
    return (f"配额：台账已用 {led.get('used')}/{led.get('budget')}（剩余 {remain_led}）"
            f"｜另有未登记的 {prior} 次｜实际可支配 {avail}")


def quota_guard(priority):
    """→ (allow, reason)。**实际可支配**余额不足时只放行 priority=1。"""
    remain_led, prior, avail = ledger_remain()
    floor = int(load_freq().get("quota_floor", QUOTA_FLOOR))
    if avail < floor and int(priority) >= 2:
        return False, (f"配额仅剩 {avail}（台账剩余 {remain_led} − 未登记 {prior}），"
                       f"priority={priority} 不联网")
    return True, ""



# ---------- 解包 ----------
def _content_text(resp):
    blocks = resp.get("data", {}).get("result", {}).get("content", [])
    return "\n".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def _parse_md_table(md):
    rows = []
    for line in md.splitlines():
        line = line.strip()
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if all(re.fullmatch(r":?-{2,}:?", c) for c in cells if c):
            continue
        rows.append(cells)
    return rows


def _from_search_text(text):
    """search_edb 返回的是『说明文字 + ```json [ {...} ] ```』。"""
    m = re.search(r"```json\s*(\[.*?\])\s*```", text, re.S)
    if not m:
        return None, text
    items = json.loads(m.group(1))
    rows = [["指标ID", "指标全名", "单位", "频度", "数据来源", "起始日期", "截止日期", "所属节点"]]
    for it in items:
        rows.append([
            it.get("displayId", it.get("id", "")),
            it.get("indexName", ""),
            it.get("unit", ""),
            {"D": "日", "W": "周", "M": "月", "Q": "季", "Y": "年"}.get(it.get("freq", ""), it.get("freq", "")),
            it.get("dataSource", ""),
            it.get("startDate", ""),
            it.get("endDate", ""),
            it.get("node", ""),
        ])
    return rows, None


def unwrap(resp):
    """→ (rows, meta, plain_text)"""
    text = _content_text(resp)
    meta = {}
    try:
        outer = json.loads(text)
    except Exception:
        return None, meta, text

    payload = outer.get("data", outer)
    if isinstance(payload, str):
        payload_str = payload
        payload = None
    else:
        payload_str = None

    rows = None
    plain = None

    if isinstance(payload, dict):
        for key in ("indicator_description", "indicators_params"):
            if key in payload:
                meta[key] = payload[key]
        if "tables" in payload and payload["tables"]:
            rows = [[str(c) for c in payload["tables"][0]]] + [[str(c) for c in r] for r in payload["tables"][1:]]
        inner = payload.get("answer")
        if inner is None and isinstance(payload.get("data"), str):
            inner = payload["data"]
        if rows is None and isinstance(inner, str):
            if inner.lstrip().startswith("["):
                try:
                    news = json.loads(inner)
                    rows = [["日期", "公告/资讯标题", "内容片段"]]
                    for n in news:
                        body = (n.get("公告片段内容") or n.get("内容") or n.get("content") or "").replace("\n", " ").strip()
                        rows.append([n.get("日期", n.get("date", "")),
                                     n.get("公告标题", n.get("标题", n.get("title", ""))),
                                     body])
                except Exception:
                    plain = inner
            else:
                rows = _parse_md_table(inner)
                if not rows:
                    plain = inner

    if rows is None and payload_str is not None:
        rows, plain = _from_search_text(payload_str)
        if rows is None:
            plain = payload_str

    if rows is None and plain is None:
        plain = text
    return rows, meta, plain


# ---------- 输出 ----------
def print_table(rows, limit=None):
    show = rows if limit is None else rows[:limit]
    widths = {}
    for r in show:
        for i, c in enumerate(r):
            widths[i] = max(widths.get(i, 0), min(len(c), 60))
    for r in show:
        cells = []
        for i, c in enumerate(r):
            w = widths.get(i, 0)
            c2 = c if len(c) <= w else c[: w - 1] + "…"
            cells.append(c2.ljust(w))
        print("  ".join(cells).rstrip())
    if limit is not None and len(rows) > limit:
        print(f"  …（共 {len(rows) - 1} 行，已显示前 {limit} 行，完整表在 CSV 里）")


def series_stats(rows):
    """两列（日期|值）表时算最新/前值/变化。接口返回的行序不固定（有时升序有时降序），
    所以按日期排序后取最后两条，不按位置取。"""
    if not rows or len(rows) < 3:
        return None
    if len(rows[0]) != 2:
        return None

    def num(s):
        try:
            return float(str(s).replace(",", "").replace("%", "").strip())
        except Exception:
            return None

    def key(r):
        d = re.sub(r"\D", "", str(r[0]))
        return d

    data = [r for r in rows[1:] if key(r)]
    if len(data) < 2:
        return None
    data.sort(key=key)
    last, prev = data[-1], data[-2]
    v1, v0 = num(last[1]), num(prev[1])
    out = {"日期": last[0], "值": last[1], "前值日期": prev[0], "前值": prev[1]}
    if v1 is not None and v0 not in (None, 0):
        out["变化"] = v1 - v0
        out["变化率%"] = (v1 - v0) / abs(v0) * 100
    return out


def slug(name):
    s = re.sub(r"[^\w\u4e00-\u9fa5]+", "_", name).strip("_")
    return s[:48] or "iFinD"


def write_files(name, rows, meta, plain, raw_text):
    day = dt.datetime.now().strftime("%Y%m%d")
    outdir = SNAP_ROOT / day
    outdir.mkdir(parents=True, exist_ok=True)
    base = outdir / name
    if rows:
        with open(str(base) + ".csv", "w", newline="", encoding="utf-8-sig") as f:
            csv.writer(f).writerows(rows)
    payload = {"meta": meta, "rows": rows, "plain": plain, "raw_text": raw_text}
    Path(str(base) + ".json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), "utf-8")
    return base


# ---------- 主流程 ----------
def do_call(server, tool, params, name, args):
    """执行一次 tools/call（会扣配额）。→ dict（ok／rows／meta／plain／used／left／base）"""
    ifind_call, _ = _load_ifind_skill()
    try:
        resp = ifind_call(server, tool, params)
    except Exception as exc:
        used, left = ledger_add({"ts": dt.datetime.now().isoformat(timespec="seconds"), "server": server,
                                 "tool": tool, "params": params, "ok": False, "err": str(exc)})
        print(f"调用失败：{exc}\n配额已用 {used}/{BUDGET}，剩余 {left}")
        return {"ok": False, "rows": None, "meta": {}, "plain": None,
                "used": used, "left": left, "base": None, "err": str(exc)}

    ok = bool(resp.get("ok"))
    rows, meta, plain = unwrap(resp)
    used, left = ledger_add({"ts": dt.datetime.now().isoformat(timespec="seconds"), "server": server,
                             "tool": tool, "params": params, "ok": ok,
                             "rows": (len(rows) - 1) if rows else 0})

    if not ok:
        print("接口返回错误：", json.dumps(resp.get("error"), ensure_ascii=False)[:600])
        print(f"配额已用 {used}/{BUDGET}，剩余 {left}")
        return {"ok": False, "rows": None, "meta": meta, "plain": plain,
                "used": used, "left": left, "base": None}

    if meta.get("indicator_description"):
        d = meta["indicator_description"][0] if isinstance(meta["indicator_description"], list) else {}
        print(f"指标：{d.get('指标名称','')}  单位：{d.get('单位','')}  频度：{d.get('频率','')}  "
              f"来源：{d.get('数据来源','')}  截止：{d.get('终止日期','')}")
    if rows:
        print_table(rows, limit=args.rows)
        st = series_stats(rows)
        if st and "变化率%" in st:
            print(f"\n最新 {st['日期']} = {st['值']}（前值 {st['前值日期']} = {st['前值']}，"
                  f"变化 {st['变化']:+.4g}，{st['变化率%']:+.2f}%）")
    elif plain:
        print(plain[: args.chars])

    base = write_files(name, rows, meta, plain, _content_text(resp))
    print(f"\n落盘：{base.relative_to(ROOT)}.csv / .json")
    print(quota_line())
    return {"ok": True, "rows": rows, "meta": meta, "plain": plain,
            "used": used, "left": left, "base": base}


def latest_value(rows):
    """从两列表里取最新值（供缓存 meta 用）"""
    st = series_stats(rows) if rows else None
    return st.get("值") if st else None


def run_edb(subject, args, force=False):
    """取一个 EDB 指标：缓存闸 → 配额闸 → 联网 → 落缓存。

    → dict（status: 'cached' | 'fetched' | 'blocked' | 'failed'）
    """
    spec = hf_spec(subject)
    name = args.name or slug(subject)
    tag = f"priority={spec['priority']}" + ("" if spec["known"] else "（不在频度表，按保守口径）")

    # ① 缓存闸：命中即返回，不联网、不扣配额
    if not force:
        hit, rows, meta = cache_get(subject, int(spec.get("ttl_days") or 0))
        if hit:
            print(f"{subject} → 命中本地缓存（缓存，{meta['age_days']} 天前）"
                  f"｜抓取日 {meta['fetched_date']}｜ttl={spec['ttl_days']} 天｜未联网、未扣配额")
            if rows:
                print_table(rows, limit=args.rows)
                st = series_stats(rows)
                if st and "变化率%" in st:
                    print(f"\n最新 {st['日期']} = {st['值']}（前值 {st['前值日期']} = {st['前值']}，"
                          f"变化 {st['变化']:+.4g}，{st['变化率%']:+.2f}%）")
            print(f"缓存文件：{meta['path'].relative_to(ROOT)}"
                  f"（要强制刷新加 --force，会扣 1 次配额）")
            return {"status": "cached", "rows": rows, "meta": meta, "spec": spec}

    # ② 配额闸：额度不够时，priority>=2 一律不许联网
    allow, reason = quota_guard(spec["priority"])
    if not allow:
        print(f"已拦截：{subject}（{tag}）→ {reason}")
        print("处理：等下一轮（或改频度表 ttl 复用缓存）；priority=1 的指标不受此限。")
        return {"status": "blocked", "reason": reason, "spec": spec}

    # ③ 联网
    s, e = build_window(args)
    q = f"{subject} {s.year}年{s.month}月{s.day}日至{e.year}年{e.month}月{e.day}日"
    if force and int(spec.get("ttl_days") or 0) > 0:
        print(f"--force：忽略缓存，强制联网（{subject}）")
    res = do_call("edb", "get_edb_data", {"query": q}, name, args)
    if res["ok"] and res["rows"]:
        v = latest_value(res["rows"])
        p = cache_put(subject, spec, res["rows"], v, {"query": q})
        print(f"缓存已更新：{p.relative_to(ROOT)}（fetched_date={dt.date.today().isoformat()}，"
              f"ttl={spec['ttl_days']} 天，最新值 {v}）")
    res["status"] = "fetched" if res["ok"] else "failed"
    res["spec"] = spec
    return res


def run_all(args, force=False):
    """配置中的高频指标一次全刷（建议每周五收盘后跑）。周频项自动按 60 天窗口取。"""
    tab = load_freq()
    ind = tab.get("indicators") or {}
    if not ind:
        print(f"FAIL: 频度表为空或缺失：{HF_FREQ}")
        return 1
    led = ledger_read()
    print(f"全刷 {len(ind)} 个指标｜台账 已用 {led.get('used')}/{led.get('budget')}"
          f"｜剩余 {int(led.get('budget', BUDGET)) - int(led.get('used', 0))}"
          f"｜{'强制联网' if force else '走缓存闸'}")
    tally = {"cached": 0, "fetched": 0, "blocked": 0, "failed": 0}
    detail = []
    for subj, spec in ind.items():
        print("\n" + "═" * 60)
        a = argparse.Namespace(**vars(args))
        a.days = 60 if spec.get("freq") == "W" else args.days
        a.name = None
        r = run_edb(subj, a, force=force)
        tally[r["status"]] += 1
        detail.append((subj, spec.get("freq"), spec.get("priority"), r["status"]))
    print("\n" + "═" * 60)
    print(f"全刷完成：联网 {tally['fetched']}｜缓存命中 {tally['cached']}"
          f"｜被配额闸拦下 {tally['blocked']}｜失败 {tally['failed']}")
    led2 = ledger_read()
    print(f"台账：已用 {led2.get('used')}/{led2.get('budget')}"
          f"（本次消耗 {int(led2.get('used', 0)) - int(led.get('used', 0))} 次）")
    for subj, fq, pr, st in detail:
        print(f"  [{st:7}] {subj}（{fq}／P{pr}）")
    return 1 if tally["failed"] else (2 if tally["blocked"] and not tally["fetched"] else 0)



def build_window(args):
    end = dt.date.fromisoformat(args.to) if args.to else dt.date.today()
    start = dt.date.fromisoformat(args.frm) if args.frm else end - dt.timedelta(days=args.days)
    return start, end


def main():
    ap = argparse.ArgumentParser(description="iFinD L8 行业高频取数（fetch.py 的兄弟出口）")
    ap.add_argument("mode", nargs="?", default="",
                    choices=["edb", "search", "raw", "tools"], help="edb/search/raw/tools；配合 --all 时可省略")
    ap.add_argument("subject", nargs="?", default="", help="edb: 指标全名；search: 模糊需求；raw: 第 3 个参数（query 或 JSON）")
    ap.add_argument("extra", nargs="*", help="raw 模式：<server> <tool> <query>")
    ap.add_argument("--days", type=int, default=30, help="edb 默认回看天数（30）")
    ap.add_argument("--from", dest="frm", help="起始日 YYYY-MM-DD")
    ap.add_argument("--to", dest="to", help="截止日 YYYY-MM-DD")
    ap.add_argument("--name", help="落盘文件名（默认按指标名生成）")
    ap.add_argument("--rows", type=int, default=15, help="控制台显示行数（默认 15）")
    ap.add_argument("--chars", type=int, default=1200, help="纯文本/搜结果的截断字符数")
    ap.add_argument("--force", action="store_true", help="忽略缓存强制联网（数据被修订时用，会扣配额）")
    ap.add_argument("--all", action="store_true", help="配置中的高频指标一次全刷（建议每周五收盘后跑）")
    args = ap.parse_args()

    if args.all:
        return run_all(args, force=args.force)

    if args.mode == "edb":
        if not args.subject:
            sys.exit('用法：ifind.py edb "指标全名" [--days 30 | --from YYYY-MM-DD --to YYYY-MM-DD]'
                     ' [--force]  ／  ifind.py --all')
        r = run_edb(args.subject, args, force=args.force)
        if r["status"] == "blocked":
            return 2
        return 0 if r["status"] in ("cached", "fetched") else 1

    elif args.mode == "search":
        if not args.subject:
            sys.exit('用法：ifind.py search "模糊需求，如 钾肥 港口库存"')
        r = do_call("edb", "search_edb", {"query": args.subject},
                    args.name or ("搜索_" + slug(args.subject)), args)
        return 0 if r["ok"] else 1

    elif args.mode == "raw":
        parts = ([args.subject] if args.subject else []) + args.extra
        if len(parts) < 3:
            sys.exit('用法：ifind.py raw <server> <tool> "<query 或 JSON>"')
        server, tool, arg = parts[0], parts[1], " ".join(parts[2:])
        try:
            params = json.loads(arg)
        except Exception:
            params = {"query": arg}
        r = do_call(server, tool, params, args.name or f"{server}_{tool}", args)
        return 0 if r["ok"] else 1

    else:  # tools
        server = args.subject or "edb"
        _, list_tools = _load_ifind_skill()
        r = list_tools(server)
        tools = r.get("data", {}).get("result", {}).get("tools", [])
        print(f"{server} 共 {len(tools)} 个工具（tools/list 不扣配额）：")
        for t in tools:
            print(f"  - {t.get('name')}: {(t.get('description') or '')[:100]}")
        return 0


if __name__ == "__main__":
    sys.exit(main() or 0)

