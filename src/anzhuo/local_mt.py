"""按需运行本机翻译器。私有 Unix socket，无 TCP 端口、工具、外部请求或对话历史。"""
from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from pathlib import Path
import tempfile
import time
from typing import Awaitable, Callable

import aiohttp

log = logging.getLogger(__name__)
BINARY = "llama-b13332/llama-server"
MODEL = "HY-MT1.5-1.8B-Q8_0.gguf"
IDLE = 600
server: LocalMT | None = None


class LocalMT:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.process: asyncio.subprocess.Process | None = None
        self.runtime = None
        self.idle: asyncio.TimerHandle | None = None
        self.lock = asyncio.Lock()
        self.retry_at = 0.0
        self.memo: dict[str, str] = {}
        self.pending: dict[str, asyncio.Task[str]] = {}

    async def remember(self, key: str, fetch: Callable[[], Awaitable[str]]) -> str:
        """同一段流式预览、网页和最终答复共享一次推理。只在内存保存已核验的短译文。"""
        if key in self.memo:
            return self.memo[key]
        if key not in self.pending:
            async def run():
                try:
                    value = await fetch()
                    if value:
                        if len(self.memo) >= 128:
                            self.memo.pop(next(iter(self.memo)))
                        self.memo[key] = value
                    return value
                finally:
                    self.pending.pop(key, None)
            self.pending[key] = asyncio.create_task(run())
        return await asyncio.shield(self.pending[key])

    @property
    def ready(self) -> bool:
        return (self.root / MODEL).is_file() and os.access(self.root / BINARY, os.X_OK)

    async def _start(self):
        if self.process and self.process.returncode is None:
            return
        await self._close()
        self.runtime = tempfile.TemporaryDirectory(dir=self.root, prefix="mt-")
        self.socket = str(Path(self.runtime.name) / "mt.sock")
        # 不让外部 LLAMA_ARG_*、代理、密钥或调试设置改变监听范围或记录输入。
        env = {k: os.environ[k] for k in ("HOME", "LANG", "PATH", "TMPDIR") if k in os.environ}
        self.process = await asyncio.create_subprocess_exec(
            str(self.root / BINARY), "-m", str(self.root / MODEL), "--host", self.socket,
            "--offline", "--no-webui", "--no-slots", "--log-disable", "--no-cache-prompt",
            "--cache-ram", "0", "-c", "4096", "-np", "1", "-t", "4", "--no-context-shift",
            "--sleep-idle-seconds", str(IDLE), cwd=self.root, env=env,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
        async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=self.socket)) as client:
            while self.process.returncode is None:
                with contextlib.suppress(aiohttp.ClientConnectionError):
                    async with client.get("http://localhost/health") as res:
                        if res.status == 200:
                            return
                await asyncio.sleep(.08)
        raise RuntimeError("本地翻译器未启动")

    async def _close(self):
        if self.idle:
            self.idle.cancel()
            self.idle = None
        proc, self.process = self.process, None
        if proc and proc.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 2)
                except TimeoutError:
                    proc.kill()
                    await proc.wait()
        if self.runtime:
            self.runtime.cleanup()
            self.runtime = None

    async def close(self):
        async with self.lock:
            await self._close()
            self.memo.clear()

    async def translate(self, prompt: str, limit: int, timeout: float) -> str | None:
        """单请求单上下文，繁忙、超时、截断时放弃本地结果。"""
        if time.monotonic() < self.retry_at or len(prompt) > 1700 or "<｜hy_" in prompt:
            return None
        try:
            await asyncio.wait_for(self.lock.acquire(), timeout=min(timeout, 2.0))
        except TimeoutError:
            return None
        try:
            if time.monotonic() < self.retry_at:
                return None
            if self.idle:
                self.idle.cancel()
            # 首次准备 Metal 着色器可能比连续推理久。把启动与实际翻译分开计时。
            async with asyncio.timeout(12):
                await self._start()
            async with asyncio.timeout(timeout):
                data = {"messages": [{"role": "user", "content": prompt}], "temperature": 0,
                        "max_tokens": min(limit, 1050), "repeat_penalty": 1.05, "stream": False}
                async with aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=self.socket)) as client:
                    async with client.post("http://localhost/v1/chat/completions", json=data) as res:
                        res.raise_for_status()
                        answer = (await res.json())["choices"][0]
            if answer["finish_reason"] != "stop":
                return None
            return answer["message"]["content"].strip() or None
        except (OSError, RuntimeError, aiohttp.ClientError, KeyError, IndexError, ValueError, TypeError, AttributeError) as exc:
            self.retry_at = time.monotonic() + 30
            log.warning("本机翻译暂不可用 error=%s", type(exc).__name__)
            await self._close()
            return None
        finally:
            if self.process:
                self.idle = asyncio.get_running_loop().call_later(IDLE, lambda: asyncio.create_task(self.close()))
            self.lock.release()


def activate(data_dir: Path):
    global server
    candidate = LocalMT(data_dir / "vendor" / "translation")
    server = candidate if candidate.ready else None
