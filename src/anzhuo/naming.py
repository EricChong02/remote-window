"""给对话起短名字：头一轮做完后，按你要做的事和它的回复，用 GPT Luna 起一个短名字，失败保留原名。"""
from __future__ import annotations

import logging
import re

from . import helpers

log = logging.getLogger(__name__)

SYSTEM = """给一段对话起极简短名，像侧栏目录标题一样一眼看懂主题。只输出名字本身，不要引号、标点结尾或解释。
简体中文，严格 4 到 6 个字（最多不超过 7 个汉字宽）；只留核心对象和动作，如“U盘测速”“移除Claude”“省模考偏差”“文本框编辑”“多窗口支持”“问候交流”。
去掉“问题”“功能”“分析”“相关”“完成”“一下”“关于”“讨论”“对话”等冗余词，不用标点、引号和“·”。"""


_BAD = re.compile(r"会话|名字|标题|对话名|起名|title|here", re.I)


def _visual_len(text: str) -> float:
    """估算中文字符宽度：汉字算 1，英文/数字算 0.5，空格忽略。"""
    return sum(1.0 if "\u4e00" <= ch <= "\u9fff" else 0.5 for ch in text if not ch.isspace())


def _clean(raw: str) -> str:
    t = raw.strip().splitlines()[0] if raw.strip() else ""
    t = re.sub(r"^.{0,8}?(?:名字|标题|名称)\s*[:：]\s*", "", t)   # “大会话名字：问候打招呼” → “问候打招呼”
    t = re.sub(r"^[#*\s“\"'《]*", "", t).strip(" “”\"'。.，,》")
    t = re.sub(r"[·•。，,、：:；;！？?!]", "", t)
    return re.sub(r"\s+", " ", t).strip()[:24]


def valid(name: str) -> bool:
    """像个简短名字：3–8 个汉字宽（允许夹短英文词）、含足够中文，不是没起好的占位文本。"""
    t = (name or "").strip()
    compact = t.replace(" ", "")
    cjk = sum(1 for c in compact if "\u4e00" <= c <= "\u9fff")
    vlen = _visual_len(t)
    return 2.5 <= vlen <= 8.5 and cjk >= 2 and cjk * 3 >= len(compact) and not _BAD.search(t)


async def short_title(asked: str, answer: str, timeout: float = 60) -> str:
    prompt = f"用户交代的事：\n{asked[:400]}\n\n助手的回复（节选）：\n{answer[:400]}"
    try:
        raw = await helpers.luna_text(SYSTEM, prompt, timeout=timeout, purpose='naming')
    except Exception as exc:
        log.warning('自动起名失败，保留原名：%s', type(exc).__name__)
        return ""
    t = _clean(raw)
    if valid(t):
        return t
    if t and not _BAD.search(t) and _visual_len(t) > 8.5:
        try:
            shorter = await helpers.luna_text(
                SYSTEM, f"把下面这个标题压缩成 4 到 6 个字的极简短名，只输出短名本身：\n{t}",
                timeout=min(timeout, 20), purpose='naming',
            )
            t2 = _clean(shorter)
            if valid(t2):
                return t2
        except Exception:
            pass
    return ""
