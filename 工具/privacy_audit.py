#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""开源仓库隐私、凭据与版权红线审计器

用法：
    python 工具/privacy_audit.py                # 扫描整个工作区
    python 工具/privacy_audit.py <path1> ...    # 仅扫描指定文件或目录

退出码：
    0 = 零违规
    1 = 命中任意红线（输出规则号、文件、行号与脱敏片段）
"""
import argparse
import hashlib
import re
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
SELF_PATH = Path(__file__).resolve()

SKIP_DIRS = {".git", "__pycache__", ".venv", "venv"}
BINARY_EXTS = {
    ".pyc", ".pyo", ".pyd", ".so", ".dll", ".exe",
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp",
    ".xlsx", ".xls", ".xlsm", ".pdf", ".woff", ".woff2", ".ttf", ".eot",
}
MAX_FILE_BYTES = 2 * 1024 * 1024  # 2 MB

# R1 凭据与密钥
R1_PATTERNS = [
    ("JWT Token", re.compile(r"eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}")),
    ("Bearer Token", re.compile(r"Bearer\s+[A-Za-z0-9._-]{16,}")),
    ("auth_token", re.compile(r'"auth_token"\s*:\s*"(?!YOUR_|<)[^"]{12,}"')),
    ("HITHINK_FINANCE_API_KEY", re.compile(r"HITHINK_FINANCE_API_KEY\s*=\s*(?!YOUR_|<)\S+")),
]

# R2 本机身份与路径（大小写不敏感）
R2_PATTERNS = [
    ("本机用户名", re.compile(r"ruby", re.IGNORECASE)),
    ("Users路径", re.compile(r"[A-Za-z]:[/\\]+Users[/\\]+", re.IGNORECASE)),
    ("Program_Files路径", re.compile(r"D:[/\\]+Program_Files", re.IGNORECASE)),
    ("L盘路径", re.compile(r"L:[/\\]+", re.IGNORECASE)),
    ("外部工具目录", re.compile(r"_外部工具", re.IGNORECASE)),
    ("私有反思目录", re.compile(r"心情感悟", re.IGNORECASE)),
    ("私有备份目录", re.compile(r"投资与心情感悟备份", re.IGNORECASE)),
]

# R3 账本 ID SHA-256 哈希指纹（源码禁止出现明文 ID）
BLOCKED_ACCOUNT_HASHES = {
    "de5b8a2000832e92a36d1e182f12c0d1ad91c79aaad0f753e27c210638e72578",
    "ad0ecef10a4ee21baeeb6384e8f3a57933eef1b534afdd22638bafc4815c59d3",
    "27aff296a45dccc322859058d38d03aa78618f4677ea8a0930f97c8054acaf46",
}
R3_NUM_RE = re.compile(r"(?<!\d)\d{7,10}(?!\d)")

# R4 实盘持仓与券商关键词（排除公募基金名称「华泰柏瑞」误报）
R4_PATTERNS = [
    ("华泰", re.compile(r"华泰(?!柏瑞)")),
] + [
    (kw, re.compile(re.escape(kw)))
    for kw in [
        "中山", "华西",
        "云铝", "宏桥", "春秋航空", "中远海控", "中概互联",
        "159605", "水星家纺", "603365", "512000", "515450", "159928", "159869",
    ]
]

# R5 第三方版权引用词
R5_KEYWORDS = ["价投小猪仔", "小猪仔", "素材库/", "素材库\\"]

# R6 黑名单文件/目录
R6_BLACKLIST_PATHS = [
    ".dsh/skills/ifind-finance-data/config/mcp_config.json",
    ".agents/mcp_config.json",
    ".agents/迁移说明_DSH到Antigravity.md",
    "个人投资目标",
    "素材库",
    "_归档",
    "数据快照/iFinD配额台账.json",
    "工具/backup_to_L.py",
]

# R7 .gitignore 必须包含的条目
R7_GITIGNORE_REQUIRED = [
    "workspace_config.json",
    "mcp_config.json",
    "数据快照/",
    "复盘与计划/账本快照/",
]


def _redact(text: str, start: int, end: int) -> str:
    lo = max(0, start - 20)
    hi = min(len(text), end + 20)
    prefix = text[lo:start].replace("\n", " ")
    suffix = text[end:hi].replace("\n", " ")
    matched = text[start:end]
    mask = (matched[:2] + "***" + matched[-2:]) if len(matched) >= 6 else "***"
    return f"{prefix}[{mask}]{suffix}".strip()


def _should_skip(p: Path) -> bool:
    if any(part in SKIP_DIRS for part in p.parts):
        return True
    if p.suffix.lower() in BINARY_EXTS:
        return True
    if p.resolve() == SELF_PATH:
        return True
    return False


def scan_text_file(fp: Path, rel: str, findings: list):
    try:
        raw = fp.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            raw = fp.read_text(encoding="utf-8-sig")
        except Exception:
            return
    except Exception:
        return

    for lineno, line in enumerate(raw.splitlines(), 1):
        # R1
        for label, pat in R1_PATTERNS:
            for m in pat.finditer(line):
                findings.append(("R1", rel, lineno, f"{label}: {_redact(line, m.start(), m.end())}"))

        # R2
        for label, pat in R2_PATTERNS:
            for m in pat.finditer(line):
                findings.append(("R2", rel, lineno, f"{label}: {_redact(line, m.start(), m.end())}"))

        # R3
        for m in R3_NUM_RE.finditer(line):
            val = m.group(0)
            digest = hashlib.sha256(val.encode("utf-8")).hexdigest()
            if digest in BLOCKED_ACCOUNT_HASHES:
                findings.append(("R3", rel, lineno, f"命中受保护账本ID哈希: {_redact(line, m.start(), m.end())}"))

        # R4
        for kw, pat in R4_PATTERNS:
            for m in pat.finditer(line):
                findings.append(("R4", rel, lineno, f"命中实盘词「{kw}」: {_redact(line, m.start(), m.end())}"))

        # R5
        for kw in R5_KEYWORDS:
            idx = line.find(kw)
            if idx >= 0:
                findings.append(("R5", rel, lineno, f"命中第三方版权词「{kw}」: {_redact(line, idx, idx + len(kw))}"))


def check_repo_rules(findings: list):
    # R6 黑名单路径与 *.zip
    for rel_p in R6_BLACKLIST_PATHS:
        target = ROOT / rel_p
        if target.exists():
            findings.append(("R6", rel_p, 0, f"存在禁止提交的黑名单路径：{rel_p}"))
    for zp in ROOT.rglob("*.zip"):
        if any(part in SKIP_DIRS for part in zp.parts):
            continue
        rel = str(zp.relative_to(ROOT)).replace("\\", "/")
        findings.append(("R6", rel, 0, f"存在压缩包文件：{rel}"))

    # R7 .gitignore 校验与 >2MB 大文件拦截
    gi = ROOT / ".gitignore"
    if not gi.is_file():
        findings.append(("R7", ".gitignore", 0, "缺少根目录 .gitignore"))
    else:
        gi_txt = gi.read_text(encoding="utf-8", errors="ignore")
        for req in R7_GITIGNORE_REQUIRED:
            if req not in gi_txt:
                findings.append(("R7", ".gitignore", 0, f".gitignore 缺少必需规则：{req}"))

    for p in ROOT.rglob("*"):
        if not p.is_file() or any(part in SKIP_DIRS for part in p.parts):
            continue
        try:
            sz = p.stat().st_size
        except OSError:
            continue
        if sz > MAX_FILE_BYTES:
            rel = str(p.relative_to(ROOT)).replace("\\", "/")
            findings.append(("R7", rel, 0, f"文件体积 {sz / 1024 / 1024:.2f} MB 超过 2 MB 限制"))


def main():
    ap = argparse.ArgumentParser(description="开源仓库隐私、凭据与版权红线审计")
    ap.add_argument("targets", nargs="*", help="可选：只扫描指定文件或目录（不传则扫描全仓）")
    args = ap.parse_args()

    findings = []
    scanned_files = 0

    if args.targets:
        for t in args.targets:
            p = Path(t)
            if not p.is_absolute():
                p = ROOT / p
            if p.is_file():
                if not _should_skip(p):
                    rel = str(p.relative_to(ROOT)).replace("\\", "/") if p.is_relative_to(ROOT) else str(p)
                    scan_text_file(p, rel, findings)
                    scanned_files += 1
            elif p.is_dir():
                for sub in sorted(p.rglob("*")):
                    if sub.is_file() and not _should_skip(sub):
                        rel = str(sub.relative_to(ROOT)).replace("\\", "/")
                        scan_text_file(sub, rel, findings)
                        scanned_files += 1
            else:
                findings.append(("R6", t, 0, f"指定扫描路径不存在：{t}"))
    else:
        check_repo_rules(findings)
        for p in sorted(ROOT.rglob("*")):
            if p.is_file() and not _should_skip(p):
                rel = str(p.relative_to(ROOT)).replace("\\", "/")
                scan_text_file(p, rel, findings)
                scanned_files += 1

    print(f"隐私与版权审计：扫描 {scanned_files} 个文本文件｜命中 {len(findings)} 条")
    if findings:
        for rule, rel, ln, msg in findings:
            loc = f"{rel}:{ln}" if ln else rel
            print(f"FAIL [{rule}] {loc} -> {msg}")
        return 1

    print("PASS：R1～R7 全部通过，零隐私/凭据/实盘/版权红线命中")
    return 0


if __name__ == "__main__":
    sys.exit(main())
