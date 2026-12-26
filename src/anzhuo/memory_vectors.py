"""本机可选向量索引。数据库是唯一事实来源，重启时重建内存缓存。"""
from __future__ import annotations

import asyncio
from concurrent.futures import Future, InvalidStateError
from contextlib import suppress
import hashlib
import json
import logging
import math
import os
from pathlib import Path
import threading

from . import memory_vector_worker as worker

log = logging.getLogger(__name__)
AUTO_TIMEOUT = 0.040
LOOKUP_TIMEOUT = 0.300


def location(data_dir: Path) -> Path:
    return data_dir / "vendor" / "memory-vectors" / worker.REVISION


def python_path(root: Path) -> Path:
    return root / "runtime" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def version_key(row) -> str:
    # 现有去重摘要会忽略标点，不能拿它识别所有手工修订。
    source = (row["owner"], row["project"], str(row["id"]), row["text"])
    return hashlib.sha256("\0".join(source).encode()).hexdigest()[:32]


class VectorIndex:
    """服务循环独占模型管道。检索线程只等一小段时间，队满或超时立即走原检索。"""

    @classmethod
    def open(cls, data_dir, documents):
        root = location(data_dir)
        with suppress(OSError):
            if (root / "enabled").is_file() and python_path(root).is_file():
                return cls(root, documents)
        return None

    def __init__(self, root, documents):
        self.root = root
        self.documents = documents
        self.loop = asyncio.get_running_loop()
        self.thread = threading.get_ident()
        self.queue = asyncio.Queue(maxsize=8)
        self.dirty = True
        self.ready = asyncio.Event()
        self.count = 0
        self.task = self.loop.create_task(self._run())

    def changed(self):
        """仅由成功提交的写事务触发。连续写入合并为一次增量更新。"""
        def signal():
            if not self.dirty:
                self.dirty = True
                self.ready.clear()
                if self.queue.empty():
                    self.queue.put_nowait(None)
        with suppress(RuntimeError):
            self.loop.call_soon_threadsafe(signal)

    def search(self, query, rows, *, explicit):
        if not self.ready.is_set() or not rows or threading.get_ident() == self.thread:
            return []
        ids = {}
        groups = [[], []]
        for row in rows:
            key = version_key(row)
            ids[key] = row["id"]
            groups[int(row["kind"] == "episode" and not row["distilled"])].append(key)
        result = Future()

        def submit():
            if self.ready.is_set() and not self.queue.full() and not result.cancelled():
                self.queue.put_nowait((result, {"query": query, "groups": groups}))
            else:
                result.cancel()
        try:
            self.loop.call_soon_threadsafe(submit)
            values = result.result(timeout=LOOKUP_TIMEOUT if explicit else AUTO_TIMEOUT)
            return [(ids[k], v) for k, v in values if k in ids and math.isfinite(v) and -1.001 <= v <= 1.001]
        except Exception:
            result.cancel()
            return []

    async def close(self):
        self.task.cancel()
        with suppress(asyncio.CancelledError):
            await self.task

    async def _run(self):
        while True:
            try:
                proc = await asyncio.create_subprocess_exec(
                    str(python_path(self.root)), "-I", "-B", "-u", str(Path(worker.__file__).resolve()),
                    str(self.root), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    env={k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TMP", "TEMP", "TMPDIR",
                                                    "HOME", "USERPROFILE", "LANG") if k in os.environ},
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    await self._session(proc)
                finally:
                    self.ready.clear()
                    self.count = 0
                    with suppress(ProcessLookupError):
                        proc.kill()
                    await proc.wait()
            except Exception:
                # 不输出异常正文、模型输入或任何对话。启动失败不影响主服务。
                log.warning("本机记忆向量暂不可用，继续使用关键词索引，稍后重试")
                await asyncio.sleep(30)

    async def _session(self, proc):
        async def request(data, timeout=5):
            async with asyncio.timeout(timeout):
                proc.stdin.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
                await proc.stdin.drain()
                reply = await proc.stdout.readline()
                if not reply:
                    raise EOFError
                return json.loads(reply)

        known = set()
        self.dirty = True
        while True:
            if self.dirty:
                self.dirty = False
                self.ready.clear()
                docs = await asyncio.to_thread(self.documents)
                current = set(docs)
                await request({"keep": list(current)}, timeout=30)
                pending = sorted(current - known, key=lambda key: (len(docs[key]), key))
                for start in range(0, len(pending), 16):
                    batch = [(key, docs[key]) for key in pending[start:start + 16]]
                    await request({"add": batch}, timeout=15)
                    del batch
                del docs
                known = current
                self.count = len(current)
                if not self.dirty:
                    self.ready.set()
                continue
            job = await self.queue.get()
            if job is None:
                continue
            result, payload = job
            del job
            if result.cancelled():
                del payload
                continue
            try:
                reply = await request(payload)
                with suppress(InvalidStateError):
                    result.set_result(reply)
            finally:
                result.cancel()
                del result, payload
