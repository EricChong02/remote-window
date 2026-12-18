"""引擎目录：引擎名 → 实现与能力；“选的模型”（网页菜单、话里的“用 gpt”、定时任务）→ 引擎。
Claude 的型号表 MODELS 和深度表 EFFORTS 也放这里，网页查它们不用反过来 import app。"""
from __future__ import annotations

from .. import acp as acp_conn
from .acp import AcpEngine
from .base import Engine
from .claude import ClaudeEngine
from .codex import CodexEngine
from .codex import LunaEngine

MODELS = {"sonnet": "claude-sonnet-5-5", "opus": "claude-opus-5-5", "fable": "claude-fable-5-2"}
HELPER_MODEL = "claude-haiku-5-5"   # 兼容旧扩展；内置辅助任务已不再调用 Claude
EFFORTS = {"低": "low", "中": "medium", "高": "high", "很高": "xhigh", "最高": "max", "极限": "ultra", "持续": "persistent", "默认": None}

CLAUDE = ClaudeEngine()
CODEX = CodexEngine()
LUNA = LunaEngine()
_acp: dict[str, AcpEngine] = {}


def is_acp(engine: str | None) -> bool:
    return bool(engine) and engine in acp_conn.ENGINES


def get(engine: str | None) -> Engine:
    """对话登记的引擎名 → 实现。未知默认 Codex。"""
    if engine == CLAUDE.name:
        return CLAUDE
    if engine == CODEX.name or not engine:
        return CODEX
    if engine in ("deepseek", LUNA.key):
        return LUNA
    if is_acp(engine):
        return _acp.setdefault(engine, AcpEngine(engine))
    return CODEX


def known() -> list[Engine]:
    """登记的引擎列表。"""
    return [CLAUDE, CODEX, LUNA, *(get(k) for k in acp_conn.ENGINES)]


def by_key(key: str | None) -> Engine | None:
    if key == "deepseek":  # 已保存的模型选择
        return LUNA
    return next((e for e in known() if e.key == key), None) if key else None


def engine_of(pick: str | None) -> str | None:
    """选的“模型”→ 要换成的引擎名：gpt → codex，gemini → gemini，kimi → kimi。"""
    e = by_key(pick)
    return e.name if e and e.pick_model != "menu" else None


def switches(pick: str | None, engine: str) -> bool:
    """选的模型要用另一家引擎（已有对话不能中途换家）。"""
    target = engine_of(pick) or (CLAUDE.name if pick in MODELS or pick == CLAUDE.key else CODEX.name)
    return target != get(engine).name


def can_switch_model(engine: str, pick: str | None) -> bool:
    """这个对话中途能不能换成这个型号：只有按型号表选的（Claude）能换，而且不能换成别家。"""
    return get(engine) is CLAUDE and (pick in MODELS or pick in MODELS.values())
