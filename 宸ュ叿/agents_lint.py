#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""规则体系联合完整性自检（脱敏通用版）

检查范围：
  1. AGENTS.md（常驻精简壳：2,000～10,000 字节，含工作区配置引用、永久立场 §三、路由索引）
  2. .agents/rules/01-review-spec.md（每日复盘唯一规则真源：含 §2.1 A～H 八小节及核心锚点）
  3. .agents/rules/02-want-to-buy.md（常驻防追高规则：含 R-悔-1～3）
  4. .agents/rules/03-workspace-index.md（目录索引存在且非空）
  5. .dsh/skills/daily-review/SKILL.md（瘦身编排技能：含 5 步流与双门禁命令）
  6. CLAUDE.md 若存在只能作兼容指针，不得承载规则

用法：
    python 工具/agents_lint.py
    python 工具/agents_lint.py --json
"""
import json
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parent.parent

AGENTS = ROOT / "AGENTS.md"
SPEC = ROOT / ".agents" / "rules" / "01-review-spec.md"
WANT = ROOT / ".agents" / "rules" / "02-want-to-buy.md"
INDEX = ROOT / ".agents" / "rules" / "03-workspace-index.md"
SKILL = ROOT / ".dsh" / "skills" / "daily-review" / "SKILL.md"
CLAUDE = ROOT / "CLAUDE.md"

AGENTS_MIN_BYTES = 2000
AGENTS_MAX_BYTES = 10000

AGENTS_ANCHORS = [
    "workspace_config.json",
    "## 三、用户已确认的决定",
    "### 3.1 永久立场",
    "不加杠杆",
    "01-review-spec.md",
    "02-want-to-buy.md",
]

REQ_21 = ["#### A.", "#### B.", "#### C.", "#### D.", "#### E.", "#### F.", "#### G.", "#### H."]
SPEC_ANCHORS = [
    "当前生效计划_总表.md",
    "持仓退出标准_六类机制总表.md",
    "snap_book.py",
    "render_daily_review.py",
    "复盘核心摘要.md",
    "25 条硬规则",
    "已实现盈亏台账",
    "两层呈现",
]

WANT_ANCHORS = ["R-悔-1", "R-悔-2", "R-悔-3"]
SKILL_ANCHORS = ["flash", "daily_prep.py", "render_daily_review.py", "plan_lint.py", "review_lint.py"]


def main():
    as_json = "--json" in sys.argv
    fail, warn, stats = [], [], {}

    # 1) AGENTS.md
    if not AGENTS.exists():
        fail.append("找不到 AGENTS.md")
    else:
        src = AGENTS.read_text(encoding="utf-8")
        sz = AGENTS.stat().st_size
        stats["agents"] = {"bytes": sz, "chars": len(src), "lines": len(src.splitlines())}
        if sz < AGENTS_MIN_BYTES:
            fail.append(f"AGENTS.md 体积 {sz} B < 下限 {AGENTS_MIN_BYTES} B → 疑似过度截断")
        if sz > AGENTS_MAX_BYTES:
            fail.append(f"AGENTS.md 体积 {sz} B > 上限 {AGENTS_MAX_BYTES} B → 常驻规则过胖")
        for a in AGENTS_ANCHORS:
            if a not in src:
                fail.append(f"AGENTS.md 缺关键锚点 `{a}`")

    # 2) 01-review-spec.md
    if not SPEC.exists():
        fail.append("找不到 .agents/rules/01-review-spec.md")
    else:
        sp = SPEC.read_text(encoding="utf-8")
        stats["review_spec"] = {"bytes": SPEC.stat().st_size, "chars": len(sp), "lines": len(sp.splitlines())}
        miss21 = [k for k in REQ_21 if not re.search(r"^" + re.escape(k), sp, re.M)]
        if miss21:
            fail.append(f"01-review-spec.md 缺 §2.1 小节：{'、'.join(miss21)}")
        for a in SPEC_ANCHORS:
            if a not in sp:
                fail.append(f"01-review-spec.md 缺关键锚点 `{a}`")

    # 3) 02-want-to-buy.md
    if not WANT.exists():
        fail.append("找不到 .agents/rules/02-want-to-buy.md")
    else:
        wt = WANT.read_text(encoding="utf-8")
        stats["want_to_buy"] = {"bytes": WANT.stat().st_size, "chars": len(wt)}
        if "trigger: model_decision" in wt[:200]:
            fail.append("02-want-to-buy.md 不得改为 model_decision，必须保持常驻生效")
        for a in WANT_ANCHORS:
            if a not in wt:
                fail.append(f"02-want-to-buy.md 缺关键锚点 `{a}`")

    # 4) 03-workspace-index.md
    if not INDEX.exists() or INDEX.stat().st_size < 500:
        fail.append("03-workspace-index.md 缺失或过短")
    else:
        stats["workspace_index"] = {"bytes": INDEX.stat().st_size}

    # 5) SKILL.md
    if not SKILL.exists():
        fail.append("找不到 .dsh/skills/daily-review/SKILL.md")
    else:
        sk = SKILL.read_text(encoding="utf-8")
        sk_sz = SKILL.stat().st_size
        stats["daily_review_skill"] = {"bytes": sk_sz, "chars": len(sk)}
        if sk_sz > 6000:
            warn.append(f"daily-review/SKILL.md 体积 {sk_sz} B 偏大（建议 ≤5 KB）")
        for a in SKILL_ANCHORS:
            if a not in sk:
                fail.append(f"daily-review/SKILL.md 缺关键锚点 `{a}`")

    # 6) CLAUDE.md 防双真源漂移
    if CLAUDE.exists():
        c = CLAUDE.read_text(encoding="utf-8")
        if "## 一、每日复盘工作流" in c or "硬规则" in c:
            fail.append("CLAUDE.md 里出现了规则内容（应只作兼容指针）")

    if as_json:
        print(json.dumps({"fail": fail, "warn": warn, "stats": stats}, ensure_ascii=False, indent=1))
    else:
        print(
            f"规则联合体检：AGENTS.md {stats.get('agents', {}).get('bytes', 0):,} B"
            f"｜01-review-spec {stats.get('review_spec', {}).get('bytes', 0):,} B"
            f"｜02-want-to-buy {stats.get('want_to_buy', {}).get('bytes', 0):,} B"
            f"｜SKILL.md {stats.get('daily_review_skill', {}).get('bytes', 0):,} B"
        )
        print("— 检查结果 —")
        for w in warn:
            print("WARN:", w)
        if fail:
            for f in fail:
                print("FAIL:", f)
            print(f"共 {len(fail)} 项 FAIL")
        else:
            print("PASS：AGENTS.md 瘦身合规 / 01-review-spec 八小节与锚点齐 / 02-want-to-buy 常驻完整 / SKILL.md 精简齐 / 无 CLAUDE.md 漂移")
    return 1 if fail else 0


if __name__ == "__main__":
    sys.exit(main())
