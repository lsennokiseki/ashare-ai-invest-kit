# -*- coding: utf-8 -*-
"""研究报告数值自检器（2026-11-21 建）

起因：研究报告中易出现 5 类可规则化的数值错误——
① 配额写成"台账 14/2000"（真实累计 ≈69）② PB 1.77／1.78 同报告并存
③ 净现金含租赁 140.33／141.33 并存 ④ 中位数换了样本却不声明 ⑤ 期望股价算不出来。

用法：
  python 工具/取数/report_lint.py 复盘与计划/研究报告/示例公司/研究_示例公司_20261214.md
  python 工具/取数/report_lint.py <report.md> --json

检查项（FAIL 阻断交付 / WARN 需解释）：
  L1 配额口径     —— "台账 X/2000" 与 iFinD配额台账.json 的 prior_unlogged+used 是否一致
  L2 同一指标多值 —— PB / PS / PE-TTM / 净现金 / BPS / 归母权益 在同一报告出现两个不同值
  L3 中位数样本   —— 出现"中位"但附近没写样本（含/剔/家）
  L4 算式留痕     —— "期望股价/加权"附近没有 × ＋ 形式的算式
  L5 单位陷阱     —— EPS 用"亿"、单季数没写倒算方式

约定：带「修订」字样的行（勘误注）不参与检查，避免注释里的旧值反复报警。
"""
import argparse
import json
import pathlib
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[2]
LEDGER = ROOT / "数据快照" / "iFinD配额台账.json"

# 指标 → (正则, 合理区间下限, 上限)
METRICS = {
    "PB": (r"PB[ \*＝=:：]{0,2}(-?\d+\.\d+)", 0.2, 30.0),
    "PS-TTM": (r"PS(?:-TTM)?[ \*＝=:：]{0,2}(-?\d+\.\d+)", 0.1, 30.0),
    "PE-TTM": (r"PE-?TTM[ \*＝=:：]{0,2}(−?-?\d+\.\d+)", -200, 200),
    "净现金": (r"净现金[^\n\d]{0,6}(-?\d+\.\d+)\s*亿", 0, 2000),
    "每股净资产": (r"每股净资产[^\n\d]{0,6}(-?\d+\.\d+)", 0.2, 200),
    "归母权益": (r"归母(?:股东)?权益[^\n\d]{0,6}(-?\d+\.\d+)\s*亿", 1, 20000),
}


def load_quota():
    if not LEDGER.is_file():
        return None
    d = json.loads(LEDGER.read_text("utf-8-sig"))
    used = int(d.get("used", 0))
    prior = int(d.get("prior_unlogged", 0))
    return used, prior, used + prior, int(d.get("budget", 2000))


def skip_set(lines):
    """带『修订』的勘误行不参与检查（它们会引用旧值）。"""
    return {i for i, ln in enumerate(lines, 1) if "修订" in ln}


def check_quota(lines, skipped, findings):
    q = load_quota()
    for i, ln in enumerate(lines, 1):
        if i in skipped:
            continue
        for m in re.finditer(r"台账\s*(\d+)\s*/\s*(\d{3,})", ln):
            if not q:
                findings.append(("WARN", "L1", i, "台账文件不存在，无法核对配额"))
                continue
            used, prior, total, budget = q
            if int(m.group(1)) != total:
                findings.append(("FAIL", "L1", i,
                                 f"配额写「台账 {m.group(1)}/{budget}」，实际累计 {total}"
                                 f"（used={used}+prior_unlogged={prior}）；应写「本次 X 次，累计 {total}/{budget}」"))


def check_metric_multi(lines, skipped, findings):
    for name, (pat, lo, hi) in METRICS.items():
        hits = []
        for i, ln in enumerate(lines, 1):
            if i in skipped:
                continue
            if any(k in ln for k in ("情景", "档", "阈值", "≤", "≥", "支撑", "带内", "锚", "×")):
                continue
            for m in re.finditer(pat, ln):
                raw = m.group(1).replace("−", "-")
                try:
                    v = float(raw)
                except ValueError:
                    continue
                if not (lo <= v <= hi):
                    continue
                tail = ln[m.end():m.end() + 1]
                if tail in ("–", "－", "~", "×", "÷", "/"):   # 区间或倍数，不是独立读数
                    continue
                hits.append((round(v, 3), i))
        distinct = []
        for v, _ in sorted(set(hits)):
            if not distinct or abs(v - distinct[-1]) >= 0.05:
                distinct.append(v)
        if len(distinct) > 1:
            where = "、".join(f"{v}（行{l}）" for v, l in hits[:6])
            findings.append(("WARN", "L2", hits[0][1],
                             f"{name} 出现 {len(distinct)} 个不同值 {distinct} —— {where}；"
                             f"若为口径差异（fuyao vs 自算）须就地注明，否则统一为一个数"))


def check_median_sample(lines, skipped, findings):
    for i, ln in enumerate(lines, 1):
        if i in skipped or "中位" not in ln:
            continue
        window = " ".join(lines[max(0, i - 4): i + 4])
        if any(k in window for k in ("含", "剔", "家", "样本", "同行")):
            continue
        findings.append(("WARN", "L3", i, f"提到「中位」但附近未声明样本：{ln.strip()[:60]}…"))


def check_formula(lines, skipped, findings):
    for i, ln in enumerate(lines, 1):
        if i in skipped:
            continue
        if "期望股价" not in ln:
            continue
        end = next((j for j in range(i, len(lines)) if lines[j].startswith("## ")), len(lines))
        window = "\n".join(lines[max(0, i - 3): min(end, i + 30)])
        if not (re.search(r"[×*]", window) and ("+" in window or "＋" in window)):
            findings.append(("WARN", "L4", i, f"加权/期望值附近无算式留痕：{ln.strip()[:60]}…"))


def check_units(lines, skipped, findings):
    for i, ln in enumerate(lines, 1):
        if i in skipped:
            continue
        if re.search(r"EPS[^\n]{0,12}\d+\.\d+\s*亿", ln):
            findings.append(("FAIL", "L5", i, "EPS 用了「亿」单位（应为元/股）"))


def check_scenario_prob(lines, skipped, findings):
    """L6：检测情景估值表中各档概率之和是否为 100%（仅报 WARN，不阻断）。"""
    i = 0
    n = len(lines)
    while i < n:
        ln = lines[i]
        if (i + 1) not in skipped and ln.strip().startswith("|") and "情景" in ln and "概率" in ln:
            # 找概率列索引
            cols = [c.strip() for c in ln.strip().strip("|").split("|")]
            prob_idx = next((idx for idx, c in enumerate(cols) if "概率" in c), None)
            if prob_idx is not None:
                probs = []
                start_line = i + 1
                j = i + 2
                while j < n and lines[j].strip().startswith("|"):
                    row = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                    if len(row) > prob_idx:
                        m = re.findall(r"(\d+(?:\.\d+)?)\s*%", row[prob_idx])
                        if len(m) == 1:
                            probs.append(float(m[0]))
                    j += 1
                if len(probs) >= 3 and abs(sum(probs) - 100.0) > 1.0:
                    findings.append(("WARN", "L6", start_line,
                                     f"情景估值表概率合计 {sum(probs):.1f}%（≠100%）：{probs}"))
                i = j
                continue
        i += 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("report")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    p = pathlib.Path(args.report)
    if not p.is_absolute():
        p = ROOT / p
    lines = p.read_text("utf-8-sig", errors="ignore").splitlines()
    skipped = skip_set(lines)

    findings = []
    check_quota(lines, skipped, findings)
    check_metric_multi(lines, skipped, findings)
    check_median_sample(lines, skipped, findings)
    check_formula(lines, skipped, findings)
    check_units(lines, skipped, findings)
    check_scenario_prob(lines, skipped, findings)
    findings.sort(key=lambda f: (f[1], f[2]))

    fails = [f for f in findings if f[0] == "FAIL"]
    warns = [f for f in findings if f[0] == "WARN"]

    if args.json:
        print(json.dumps({"report": str(p), "fail": len(fails), "warn": len(warns),
                          "findings": [{"level": a, "rule": b, "line": c, "msg": d} for a, b, c, d in findings]},
                         ensure_ascii=False, indent=1))
    else:
        rel = p.relative_to(ROOT) if str(p).startswith(str(ROOT)) else p
        print(f"报告：{rel}")
        print(f"结果：FAIL {len(fails)} 条，WARN {len(warns)} 条"
              f"（已跳过 {len(skipped)} 行『修订』勘误注）\n")
        for level, rule, line, msg in findings:
            print(f"{'❌' if level == 'FAIL' else '⚠️'} [{rule}] 行 {line}\n   {msg}")
        if not findings:
            print("✅ 五类检查全部通过")
        else:
            print("\n处理规则：FAIL 必须改完才能交付；WARN 要么改，要么在报告里就地写明为什么这么取。")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
