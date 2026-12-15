"""工作区配置统一加载模块。

加载优先级：
1. 显式传入的 config_path
2. <ROOT>/workspace_config.json
3. <ROOT>/workspace_config.example.json（向 stderr 打印一次性回退提示）
4. 二者均不存在时抛出 FileNotFoundError
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

_FALLBACK_WARNED = False


def get_workspace_root() -> Path:
    """返回工作区根目录（工具/ 的上一级目录）。"""
    return Path(__file__).resolve().parent.parent


def load_config(config_path: str | Path | None = None) -> dict:
    """加载工作区配置字典。"""
    global _FALLBACK_WARNED
    root = get_workspace_root()

    if config_path is not None:
        target = Path(config_path)
        if not target.is_absolute():
            target = root / target
        if not target.exists():
            raise FileNotFoundError(
                f"未找到指定的配置文件: {target}。"
                "请检查路径，或复制 workspace_config.example.json 为 workspace_config.json。"
            )
        return json.loads(target.read_text(encoding="utf-8"))

    primary = root / "workspace_config.json"
    if primary.exists():
        return json.loads(primary.read_text(encoding="utf-8"))

    example = root / "workspace_config.example.json"
    if example.exists():
        if not _FALLBACK_WARNED:
            print(
                "[config_loader] 未找到 workspace_config.json，已回退使用 workspace_config.example.json",
                file=sys.stderr,
            )
            _FALLBACK_WARNED = True
        return json.loads(example.read_text(encoding="utf-8"))

    raise FileNotFoundError(
        "未找到 workspace_config.json 或 workspace_config.example.json，"
        "请复制 workspace_config.example.json 为 workspace_config.json。"
    )


def _ensure_cfg(cfg: dict | None) -> dict:
    return cfg if cfg is not None else load_config()


def get_data_mode(cfg: dict | None = None) -> str:
    """返回账本数据源模式（'excel' 或 'mcp'）。"""
    data = _ensure_cfg(cfg)
    mode = str(data.get("data_mode", "excel")).strip().lower()
    return mode if mode in ("excel", "mcp") else "excel"


def get_accounts(cfg: dict | None = None) -> list[dict]:
    """返回原始 accounts 列表。"""
    return list(_ensure_cfg(cfg).get("accounts", []))


def get_account_map(cfg: dict | None = None) -> dict[str, str]:
    """返回 {code: name} 映射。"""
    result: dict[str, str] = {}
    for acc in get_accounts(cfg):
        code = str(acc.get("code", "")).strip()
        name = str(acc.get("name", "")).strip()
        if code:
            result[code] = name or code
    return result


def get_cash_floor_yuan(cfg: dict | None = None) -> float:
    """返回账户保留现金底线（元）= cash_floor_wan * 10000.0。"""
    rc = _ensure_cfg(cfg).get("risk_controls", {})
    floor_wan = float(rc.get("cash_floor_wan", 3.0))
    return floor_wan * 10000.0


def get_closed_positions(cfg: dict | None = None) -> dict[str, str]:
    """返回已清仓禁止再入标的字典 {code: name}。"""
    rc = _ensure_cfg(cfg).get("risk_controls", {})
    raw = rc.get("closed_positions", {})
    return {str(k).strip(): str(v).strip() for k, v in raw.items()}


def get_exposure_groups(cfg: dict | None = None) -> list[dict]:
    """返回暴露度分组列表。"""
    return list(_ensure_cfg(cfg).get("exposure_groups", []))


def get_trailing_stops(cfg: dict | None = None) -> list[dict]:
    """返回移动止盈配置列表。"""
    return list(_ensure_cfg(cfg).get("trailing_stops", []))


def get_time_exits(cfg: dict | None = None) -> list[dict]:
    """返回时间出口配置列表。"""
    return list(_ensure_cfg(cfg).get("time_exits", []))


def get_hf_monitor(cfg: dict | None = None) -> dict:
    """返回高频跟踪配置字典。"""
    return dict(_ensure_cfg(cfg).get("hf_monitor", {}))


def get_lint_thresholds(cfg: dict | None = None) -> dict:
    """返回 review_lint 动态阈值配置字典。"""
    return dict(_ensure_cfg(cfg).get("lint_thresholds", {}))


def get_integrations(cfg: dict | None = None) -> dict:
    """返回外部进阶集成启用状态字典。"""
    return dict(_ensure_cfg(cfg).get("integrations", {}))
