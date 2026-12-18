"""Claude Code 原生会话。主账号可开启韩语教学场景，权限与目录限制由工具钩子执行。"""
from __future__ import annotations

import asyncio
import base64
import json
import logging
import mimetypes
import os
import re
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

from claude_agent_sdk import (
    AssistantMessage, ClaudeAgentOptions, ClaudeSDKClient, HookMatcher, ResultMessage, StreamEvent, SystemMessage, TextBlock,
    ThinkingBlock, ToolUseBlock,
)
from claude_agent_sdk.types import RateLimitEvent, TaskNotificationMessage, TaskProgressMessage, TaskStartedMessage, TaskUpdatedMessage

from ..cards import step_label
from ..folders import display
from .. import claude_translate
from . import fence as fence_mod
from . import policy
from .base import COMPACT, CONFIRM_WAIT, Engine, check_folders, role

if TYPE_CHECKING:
    from ..report import Turn
    from ..sessions import Job, Runner, Session

log = logging.getLogger(__name__)

# 受限对话能用的工具，其他工具一律拦下。
USER_TOOLS = {"Read", "Write", "Edit", "MultiEdit", "NotebookEdit", "Glob", "Grep", "LS", "Bash", "BashOutput", "KillShell",
              "KillBash", "TaskOutput", "TaskStop", "WebFetch", "WebSearch", "TodoWrite", "Task", "Agent", "ExitPlanMode",
              "AskUserQuestion", "ToolSearch"}
PATH_KEYS = ("file_path", "notebook_path", "path")
EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
AGENT_WAIT = 20 * 60   # 主对话说完后，最多再等后台助手这么久
DONE = {"completed", "failed", "stopped", "killed", "error", "cancelled"}
NOISE = re.compile(r"^\s*(No response requested\.?)?\s*$", re.I)   # 空结果也算：后台通知有时连一句话都不答就出结果


class ClaudeEngine(Engine):
    name, label, key = "claude", "Claude", "claude"
    pick_model = "menu"
    history = "transcript"
    can_steer = can_rewind = can_fork = has_quota = fenced_ok = cache_hint = cum_usage = True
    context_window: int | None = None   # None = 上下文百分比照 Claude Code 报的；它不认识的后端（DeepSeek）要自己给窗口大小

    def limits(self, runner: "Runner") -> dict:
        from ..quota import unexpired
        return unexpired(runner.limits)

    async def halt(self, conn: Any) -> None:
        await conn.interrupt()

    # ---------- 中途插话：连上了就直接交给它；刚开工还没连上就等几秒 ----------
    def steer(self, runner, s, turn, job):
        client = runner.live.get(s.num)
        return self._inject(runner, s, turn, client, job) if client else self._inject_when_ready(runner, s, turn, job)

    async def _inject_when_ready(self, runner: "Runner", s: "Session", turn: "Turn", job: "Job") -> None:
        for _ in range(180):
            if turn.interrupted:
                return
            if runner.turns.get(s.num) is not turn or not turn.accepting:
                break
            if client := runner.live.get(s.num):
                return await self._inject(runner, s, turn, client, job)
            await asyncio.sleep(0.5)
        if not turn.interrupted:
            runner.requeue(s.num, job)   # 没赶上这一轮：排到下一轮

    async def _inject(self, runner: "Runner", s: "Session", turn: "Turn", client: ClaudeSDKClient, job: "Job") -> None:
        if turn.interrupted:
            return
        if runner.turns.get(s.num) is not turn or not turn.accepting or runner.live.get(s.num) is not client:
            runner.requeue(s.num, job)
            return
        try:
            await client.query(self.prompt(job, turn))
            if job.personal and turn and turn is runner.turns.get(s.num):
                turn.memory_inputs.append(job.text)
            job.finished = True
        except Exception:  # noqa: BLE001 - 插不进去就排到下一轮
            if not turn.interrupted:
                log.warning("插话给 #%s 失败，排到下一轮", s.num)
                runner.requeue(s.num, job)

    @staticmethod
    async def prompt(job: "Job", turn: "Turn | None" = None):
        content: list[dict] = []
        for p in job.images:
            mt = mimetypes.guess_type(p.name)[0] or "image/png"
            content.append({"type": "image", "source": {"type": "base64", "media_type": mt,
                                                         "data": base64.b64encode(p.read_bytes()).decode()}})
        if job.text and job.text != COMPACT and job.ko is None:
            raise claude_translate.TranslationError("缺少韩文译文，消息未发给 Claude。")
        body = job.ko if job.ko is not None else job.text
        if turn and body != job.text:
            turn.claude_originals.append((claude_translate.digest(body), job.text))
        if body:
            content.append({"type": "text", "text": body})
        yield {"type": "user", "message": {"role": "user", "content": content}, "parent_tool_use_id": None}

    @staticmethod
    async def rewind_files(s: "Session", user_uuid: str) -> str:
        """把文件退回到你说某句话之前的样子（Claude 自己的改动记录，只有开了记录之后的轮次有）。返回空 = 成功，否则是原因。"""
        options = ClaudeAgentOptions(cwd=s.cwd, add_dirs=s.add_dirs, resume=s.claude_id, setting_sources=[],
                                     permission_mode="bypassPermissions", enable_file_checkpointing=True,
                                     extra_args={"replay-user-messages": None}, stderr=None)
        client = ClaudeSDKClient(options=options)
        try:
            await asyncio.wait_for(client.connect(), 90)
            await asyncio.wait_for(client.rewind_files(user_uuid), 90)
            return ""
        except Exception as e:  # noqa: BLE001 - 退不回就告诉你原因，对话照样回到那里
            log.warning("#%s 退回文件失败：%s", s.num, e)
            return "文件没退回（没有改动记录）"
        finally:
            try:
                await client.disconnect()
            except Exception:  # noqa: BLE001
                pass

    # ---------- 钩子 ----------
    @staticmethod
    def guard(runner: "Runner", s: "Session", turn: "Turn"):
        """Bash 跑之前：危险的交给 policy 问人；同意就明确放行，不同意就拒并告诉它别绕过去。"""
        async def hook(data, tool_use_id, context):
            if data.get('tool_name') == 'Monitor':
                return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                        'permissionDecisionReason': 'Monitor 不可用。'}}
            if (data.get('tool_input') or {}).get('run_in_background'):
                return {'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny',
                        'permissionDecisionReason': '不支持后台命令。'}}
            cmd = str((data.get("tool_input") or {}).get("command") or "")
            allow = await policy.approve(runner, s, turn, policy.EXECUTE, cmd)
            if allow is None:
                return {}
            why = turn.reviews[-1]["why"] if turn.reviews and turn.reviews[-1]["cmd"] == cmd[:300] else ""
            out = {"hookEventName": "PreToolUse"}
            if allow:
                out.update(permissionDecision="allow", permissionDecisionReason="审核通过，可以执行")
            else:
                out.update(permissionDecision="deny", permissionDecisionReason=why or "权限审核未通过。")
            return {"hookSpecificOutput": out}
        return hook

    @staticmethod
    def deny(names: set[str], reason: str = ""):
        """不让这个对话用某些工具。"""
        async def hook(data, tool_use_id, context):
            name = str(data.get("tool_name") or "")
            if name not in names:
                return {}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": reason or f"这个工具（{name}）在这里不能用。"}}
        return hook

    @staticmethod
    def fence(s: "Session", extra_read: list = (), tmp: Path | None = None):
        """受限对话的护栏：只放行 USER_TOOLS；带路径的工具，路径必须在它的文件夹里（跟着符号链接算真实位置）。
        自己的临时目录可读写；extra_read（账号的 read_dirs）只读。"""
        root = Path(s.root).expanduser().resolve()
        write_ok = [root] + ([tmp.resolve()] if tmp else [])
        read_ok = write_ok + [Path(d).resolve() for d in extra_read]

        def resolve(raw: str) -> Path:
            p = Path(str(raw)).expanduser()
            return (p if p.is_absolute() else Path(s.cwd) / p).resolve()

        async def hook(data, tool_use_id, context):
            name = str(data.get("tool_name") or "")
            args = data.get("tool_input") or {}
            why = ""
            if name not in USER_TOOLS:
                why = f"这个工具（{name}）在这里不能用。"
            else:
                paths = [args[k] for k in PATH_KEYS if args.get(k)]
                if name in {"mcp__anzhuo__send_images", "mcp__anzhuo__send_files"}:
                    paths.extend(args.get("paths") or [])
                pat = str(args.get("pattern") or "") if name == "Glob" else ""
                if pat.startswith(("/", "~")):
                    paths.append(pat.split("*")[0] or "/")
                allowed = write_ok if name in EDIT_TOOLS else read_ok
                if any(not fence_mod.inside(resolve(p), allowed) for p in paths):
                    why = (f"只能在 {display(root)} 里面读写" + ("（另有几个只读参考文件夹）" if extra_read else "")
                           + "，这个路径在外面。")
            if not why:
                return {}
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": why}}
        return hook

    @staticmethod
    def fence_options(s: "Session", extra_read: list = (), tmp: Path | None = None) -> dict:
        """受限对话额外的设置：命令在沙箱里跑（只能写自己的文件夹和临时目录、连不上本机端口），家目录里别的东西读写都拒绝；
        extra_read 和本机工具链只读放行。admin 的 /tmp/claude-<uid> 和别的账号的临时目录读不到。"""
        root = Path(s.root).expanduser().resolve()
        home = Path.home().resolve()
        deny: list[str] = []
        readable = [root, *[Path(d).resolve() for d in extra_read], *fence_mod.tool_dirs()]
        if root.is_relative_to(home):
            no_read = fence_mod.siblings_to_deny(readable, home)
        else:
            under = [p for p in readable if p.is_relative_to(home)]
            no_read = fence_mod.siblings_to_deny(under, home) if under else [home]
        no_read += [Path("/Volumes"), Path("/Users/Shared")]
        for p in no_read:
            deny += [f"Read(/{p})", f"Read(/{p}/**)"]
        outside = [Path("/Volumes"), Path("/Users/Shared")]
        if root.is_relative_to(home):   # 从文件夹往上到家目录，每一层的兄弟都挡掉
            cur = root
            while cur != home:
                try:
                    outside += [p for p in cur.parent.iterdir() if p.name != cur.name]
                except OSError:
                    pass
                cur = cur.parent
        else:
            outside.append(home)
        for p in outside:
            deny += [f"Edit(/{p})", f"Edit(/{p}/**)"]
        uid = os.getuid()
        fs = {"denyRead": [f"/private/tmp/claude-{uid}", f"/tmp/claude-{uid}", str(fence_mod.TMP_BASE)]}
        if tmp:
            fs |= {"allowWrite": [str(tmp)], "allowRead": [str(tmp)]}
        return {
            "sandbox": {"enabled": True, "autoAllowBashIfSandboxed": True, "allowUnsandboxedCommands": False, "filesystem": fs},
            "settings": json.dumps({"permissions": {"deny": deny}}),
        }

    async def run(self, runner: "Runner", s: "Session", job: "Job", turn: "Turn") -> None:
        if job.via not in ("web", "dingtalk", "feedback") or job.schedule_id:
            raise RuntimeError("Claude 仅支持手动发送")
        await check_folders(s)
        fenced = bool(s.root)
        if fenced:   # 受限账号：文件夹、引擎都固定，就算登记里被改过也按这里来
            s.cwd, s.add_dirs = str(Path(s.root).expanduser()), []
            Path(s.cwd).mkdir(parents=True, exist_ok=True)
        hooks = [HookMatcher(matcher="Bash|Monitor", hooks=[self.guard(runner, s, turn)], timeout=CONFIRM_WAIT + 60)]
        rl = role(runner, s)
        extra_read, tmp = [], None
        if fenced:
            extra_read = fence_mod.read_dirs((getattr(runner.cfg, "accounts", None) or {}).get(s.owner))
            tmp = fence_mod.ensure_tmp(s.owner)
            hooks.insert(0, HookMatcher(matcher=None, hooks=[self.fence(s, extra_read, tmp)], timeout=60))
        if rl.get("disallowed"):   # 光靠 disallowed_tools 挡不住（bypassPermissions 下照样执行），用钩子拒掉
            hooks.insert(0, HookMatcher(matcher=None, hooks=[self.deny(set(rl["disallowed"]), rl.get("deny_reason", ""))], timeout=60))
        model, effort = job.claude_choice or runner.claude_choice(s, job.model_override)
        # 编辑第一句从全新原生会话开始。拿到新会话前仍可撤销回退。
        resume = None if s.rewind_at == "__start__" else s.claude_id
        prompt = {"type": "preset", "preset": "claude_code"}
        teaching = s.owner == "admin" and not fenced and getattr(getattr(runner, "cfg", None), "claude_teacher_ko", False)
        if teaching:
            from ..sessions import APPEND
            prompt["append"] = APPEND
        options = ClaudeAgentOptions(
            cwd=s.cwd,
            add_dirs=s.add_dirs,
            model=model,
            effort=effort,
            resume=resume,
            resume_session_at=(s.rewind_at or None) if resume else None,   # 你点过“回到这里”：从那条接着，后面的不带上
            fork_session=bool(s.forking and resume),   # 分叉：从原对话那条接着，但另起一个对话编号，原对话不受影响
            enable_file_checkpointing=True,   # 记下每轮改了哪些文件，“回到这里”时能把文件一起退回
            setting_sources=[],
            permission_mode="bypassPermissions",
            system_prompt=prompt,
            disallowed_tools=[*rl.get("disallowed", []), "CronCreate"],
            tools=rl.get("builtin"),   # 只给这几个内置工具；None = 照常全给
            strict_mcp_config=True,
            env={"ENABLE_CLAUDEAI_MCP_SERVERS": "false", "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
                 "DISABLE_AUTOUPDATER": "1",
                 **({"TMPDIR": str(tmp), "CLAUDE_CODE_TMPDIR": str(tmp), "PATH": fence_mod.path_env()} if fenced else {})},
            max_buffer_size=64 * 1024 * 1024,  # 默认 1MB：Claude 看一张大截图就超，整轮报错（10-25 #6 实际遇到）
            thinking={"type": "adaptive", "display": "summarized"},
            include_partial_messages=True,  # 接收进度，正文回译后展示
            # 删东西、推代码、改数据库这类先问你（见 policy.py）；等你点的时间算在钩子里，超时就当不同意
            hooks={"PreToolUse": hooks},
            **(self.fence_options(s, extra_read, tmp) if fenced else {}),
        )
        last_text = ""
        if turn.interrupted:
            return
        async with ClaudeSDKClient(options=options) as client:
            if turn.interrupted:
                return
            runner.live[s.num] = client
            draft = claude_translate.Draft(turn) if teaching else None
            try:
                last_text, results = await self._read(client, s, job, turn, draft=draft)
                try:
                    usage = await client.get_context_usage()
                    s.context_tokens = int(usage.get("totalTokens") or 0) or None
                    turn.context_pct = s.context_pct = self.context_pct(usage)
                except Exception:  # noqa: BLE001 - 拿不到上下文用量不影响报告
                    log.debug("取上下文用量失败", exc_info=True)
            finally:
                if draft:
                    draft.close()
                runner.live.pop(s.num, None)
                for a in turn.agents.values():
                    if a.get('kind') == '命令' and a.get('status') == 'running':
                        a.update(status='stopped', t1=time.time(), last='连接已结束，未取得完整退出结果')
                        turn.is_error = True
                        turn.error = '后台命令中断，没有完整验收结果'
        turn.final_text = "\n\n---\n\n".join(dict.fromkeys(results)) if len(results) > 1 else last_text
        turn.effort = effort

    def context_pct(self, usage: dict) -> float:
        """上下文用了百分之几：照 Claude Code 报的算；窗口另有大小的引擎（context_window）按 token 数自己折。"""
        if self.context_window and (used := int(usage.get("totalTokens") or 0)):
            return min(100.0, 100.0 * used / self.context_window)
        return float(usage["percentage"])

    async def _read(self, client: ClaudeSDKClient, s: "Session", job: "Job", turn: "Turn", subagent_model: str = "",
                    *, draft: claude_translate.Draft | None = None) -> tuple[str, list[str]]:
        """把你的话送进去，逐条读事件翻成步骤、说明、回复，直到这一轮真正结束。返回 (最后一段话, 各次结果)。"""
        await client.query(self.prompt(job, turn))
        last_text = ""
        results: list[str] = []
        seen_injected = 0
        continuing = False
        after_result = False
        wait_more = 4
        stream = client.receive_messages().__aiter__()
        while True:
            try:
                # 插过话又出了结果：再等几秒，插的话若没赶上这一轮，它会接着开一轮，要接着读完
                msg = await (asyncio.wait_for(stream.__anext__(), wait_more) if after_result else stream.__anext__())
            except (StopAsyncIteration, asyncio.TimeoutError):
                break
            after_result = False
            turn.last_at = time.time()
            if isinstance(msg, (TaskStartedMessage, TaskProgressMessage, TaskNotificationMessage, TaskUpdatedMessage)):
                track_agent(turn, msg)
            elif isinstance(msg, RateLimitEvent):
                info = msg.rate_limit_info
                if (info.rate_limit_type in ("five_hour", "seven_day", "seven_day_fable", "seven_day_opus", "seven_day_sonnet")
                        and info.utilization is not None and 0 <= info.utilization <= 1):
                    reset = time.strftime("%m月%d日 %H:%M", time.localtime(info.resets_at)) if info.resets_at else None
                    turn.claude_limits[info.rate_limit_type] = (info.utilization, reset)
            elif isinstance(msg, SystemMessage):
                if "compact" in msg.subtype:
                    turn.compacted = True
                elif msg.subtype == "init" and not turn.model:
                    turn.model = str(msg.data.get("model") or "")
            elif isinstance(msg, StreamEvent):
                # 边写边看：只接主对话的正文增量（思考多是英文，等写完译好再出，免得读着换字）
                ev = msg.event or {}
                if msg.parent_tool_use_id is None:
                    if ev.get("type") == "content_block_start":
                        if (ev.get('content_block') or {}).get('type') == 'text' and not continuing:
                            turn.partial = ""
                    elif ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
                        if draft:
                            draft.feed(ev["delta"].get("text", ""))
                        else:
                            turn.partial = "正在生成回复…"
            elif isinstance(msg, AssistantMessage):
                main = msg.parent_tool_use_id is None
                if main:
                    if draft:
                        draft.reset()
                    turn.partial = ""
                if msg.model and msg.parent_tool_use_id is None:
                    turn.model = msg.model
                elif msg.model:
                    for agent in turn.agents.values():
                        if agent.get("tool") == msg.parent_tool_use_id:
                            agent.update(model=msg.model, model_source="observed")
                for b in msg.content:
                    if isinstance(b, ThinkingBlock) and b.thinking.strip():
                        turn.timeline.append({"t": time.time(), "kind": "think", "text": b.thinking[:4000],
                                              **({'sub': sub_name(turn, msg.parent_tool_use_id)} if not main else {})})
                sub = sub_name(turn, msg.parent_tool_use_id)
                texts = [b.text for b in msg.content if isinstance(b, TextBlock) and b.text.strip()]
                if texts:
                    text = "\n\n".join(texts)
                    if main:
                        last_text = last_text + '\n\n' + text if continuing else text
                        continuing = True
                    turn.timeline.append({"t": time.time(), "kind": "say", "text": text,
                                          **({'sub': sub} if sub else {})})
                for b in msg.content:
                    if isinstance(b, ToolUseBlock):
                        if main:
                            continuing = False
                        remember_agent_tool(turn, b, subagent_model or turn.model or s.model)
                        if label := step_label(b.name, b.input or {}):
                            turn.steps.append(label)
                            e = {"t": time.time(), "kind": "do", "text": label, "detail": _tool_detail(b.name, b.input or {})}
                            if sub:
                                e["sub"] = sub   # 助手做的步骤：过程里缩进、标上是哪个助手
                            turn.timeline.append(e)
                        if b.name in EDIT_TOOLS:
                            fp = b.input.get("file_path") or b.input.get("notebook_path")
                            if fp:
                                turn.changed_files.append(fp)
                        elif b.name == "Bash":
                            turn.commands.append(str(b.input.get("command", ""))[:200])
            elif isinstance(msg, ResultMessage):
                turn.accepting = False
                # 这一轮的消耗：CLI 报的是这个进程累计的（一轮一个进程），取最后一次
                if msg.model_usage or msg.total_cost_usd:
                    turn.usage = {"cost": float(msg.total_cost_usd or 0), "models": dict(msg.model_usage or {})}
                if msg.session_id and (not msg.is_error or msg.session_id == s.claude_id):
                    s.claude_id = msg.session_id
                    s.rewind_at = s.rewind_note = ""   # 已经从那条接着说了，回到这里落定
                    s.forking = False   # 分叉出来的已经有了自己的对话编号
                if not msg.is_error and NOISE.match(msg.result or ""):
                    # 上一轮留下的后台任务通知先被答了一句“No response requested.”，你这句还排在后面：接着读，别当成回复
                    after_result, wait_more = True, 60
                    continue
                if running_agents(turn) and not turn.interrupted and not msg.is_error:
                    # 主对话先说完了，但还有助手在后台跑：这一轮一结束它们就被关掉，所以接着等，助手做完它会接着汇总
                    after_result, wait_more = True, AGENT_WAIT
                    turn.accepting = True   # 这一轮还没真正结束（Claude 进程还在、助手还在跑）：你这时说的话照常插进去，别排到助手做完之后才看到
                    continue
                wait_more = 4
                if msg.is_error and not turn.interrupted:
                    turn.is_error = True
                    turn.error = (msg.result or "; ".join(msg.errors or []) or msg.subtype or "未知错误")[:300]
                    if "not logged in" in turn.error.lower():
                        turn.error = "Claude 还没登录，请先在 Mac 完成 Claude Code 的订阅账号授权。"
                        last_text = ""
                elif msg.result:
                    if not continuing or not last_text:
                        last_text = msg.result
                    results.append(last_text)
                    continuing = False
                if turn.injected > seen_injected and not turn.interrupted:
                    seen_injected = turn.injected
                    after_result = True
                    continue
                break
        return last_text, results


def remember_agent_tool(turn, block, default_model="") -> None:
    """先记工具调用元数据，task_started 用 tool_use_id 对应，不能把命令冒充助手。"""
    if block.name not in ("Agent", "Task", "Bash"):
        return
    from . import MODELS
    inp = block.input or {}
    if block.name == "Bash":
        meta = {"kind": "命令", "name": inp.get("description") or "后台命令"}
    else:
        model = inp.get("model") or default_model or ""
        if model == "inherit":
            model = default_model or ""
        meta = {"kind": "助手", "name": inp.get("name") or inp.get("description") or "助手",
                "model": MODELS.get(model, model), "model_source": "configured" if model else ""}
        from ..agent_models import fingerprint
        meta["prompt_hash"] = fingerprint(inp.get("prompt"))
    turn.agent_tools[block.id] = meta
    for agent in turn.agents.values():
        if agent.get("tool") == block.id:
            agent.update(meta)


def track_agent(turn, msg) -> None:
    """记下派出去的助手：开始、做到哪一步、结束。网页“在做”卡片和过程里按这个显示。"""
    a = turn.agents.get(msg.task_id)
    if isinstance(msg, TaskStartedMessage):
        meta = turn.agent_tools.get(msg.tool_use_id, {})
        tool_id = msg.tool_use_id
        if not meta:
            hits = [(key, value) for key, value in turn.agent_tools.items() if value.get('name') == msg.description]
            if len(hits) == 1:
                tool_id, meta = hits[0]
        kind = meta.get("kind") or ("命令" if any(x in (msg.task_type or "").lower() for x in ("bash", "command", "shell")) else "助手")
        turn.agents[msg.task_id] = {"name": meta.get("name") or msg.description or "助手", "kind": kind,
                                    "model": meta.get("model", ""), "model_source": meta.get("model_source", ""),
                                    "t0": time.time(), "t1": 0, "status": "running", "last": "", "tool": tool_id}
        return
    if a is None:
        return
    if isinstance(msg, TaskProgressMessage):
        if msg.last_tool_name:
            a["last"] = (step_label(msg.last_tool_name, {}) or "").rstrip("：")
        return
    status = msg.status if isinstance(msg, TaskNotificationMessage) else (msg.status or (msg.patch or {}).get("status"))
    if status in DONE and a["status"] == "running":
        a["status"], a["t1"] = ("done" if status == "completed" else "failed" if status in ("failed", "error") else "stopped"), time.time()


def running_agents(turn) -> list[dict]:
    # 只等子代理；后台命令（开着的预览服务、Monitor 之类）可能永远不结束，等它会把对话卡住、你说的话一直排队
    return [a for a in turn.agents.values() if a["status"] == "running" and a.get("kind") == "助手"]


def sub_name(turn, parent_id) -> str:
    if not parent_id:
        return ""
    return next((a["name"] for a in turn.agents.values() if a.get("tool") == parent_id), "助手")


def _short_desc(t: str) -> str:
    t = " ".join(str(t or "").split())
    return t if len(t) <= 16 else t[:15] + "…"


def _tool_detail(name: str, inp: dict) -> str:
    """过程页里一步的细节：命令原文、文件路径、搜索词等。"""
    if name == "Bash":
        return str(inp.get("command", ""))[:3000]
    for key in ("file_path", "notebook_path", "pattern", "query", "url", "description", "skill"):
        if inp.get(key):
            return str(inp[key])[:500]
    return json.dumps(inp, ensure_ascii=False)[:500]
