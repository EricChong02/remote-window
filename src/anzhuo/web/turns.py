"""每一轮的“完整过程”页：存档、过程页、图片和文件下载、PDF 分页预览、历史列表。"""
from __future__ import annotations

from ..memory_language import eligible

import asyncio
import os
import shutil
import html
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

from ..cleanup import attachment_expired
from ..engines.base import strip_handoff
from ..folders import display
from .common import _md

log = logging.getLogger(__name__)

# 预览时由浏览器/iOS AVFoundation 直接加载的文件类型：显式给标准 MIME，避免 macOS 把 .m4a 猜成 audio/mp4a-latm
_INLINE_MIME = {
    ".pdf": "application/pdf",
    ".mp3": "audio/mpeg",
    ".m4a": "audio/mp4",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".ogg": "audio/ogg",
    ".mp4": "video/mp4",
    ".m4v": "video/mp4",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


class TurnsMixin:
    # ---------- 记下一轮的完整过程 ----------
    def save_turn(self, label: str, turn, cwd: str, title: str) -> str:
        tid = f"{label.split()[0].lstrip('#')}-{int(turn.started)}"
        files = list(dict.fromkeys(turn.changed_files))
        # 交给你的截图和文件复制一份到远窗自己的文件夹（原处可能是临时目录，过后会被清掉）
        out = self.store_path.parent / "outbox" / tid
        kept_images, kept_files = [], []
        for src, dest in [(p, kept_images) for p in turn.images] + [(p, kept_files) for p in getattr(turn, "files", [])]:
            try:
                out.mkdir(parents=True, exist_ok=True)
                target = out / Path(src).name
                if Path(src) != target:  # Claude 在翻译前已把成品归档
                    shutil.copyfile(src, target)
                dest.append(str(target))
            except OSError:
                dest.append(src)
        rec = {
            "id": tid, "label": label, "title": title, "request": turn.request, "said": turn.said, "cwd": cwd,
            "claude_originals": turn.claude_originals,
            "injected": turn.injected, "via": turn.via, "memory_inputs": [t if eligible(t) else "" for t in turn.memory_inputs], "memory_referenced": turn.memory_referenced, "interrupted": turn.interrupted,
            "started": turn.started, "ended": turn.ended, "schedule_id": turn.schedule_id, "schedule_run_id": turn.schedule_run_id, "checkpoint_before": turn.checkpoint_before, "checkpoint_after": turn.checkpoint_after, "codex_turn_id": turn.codex_turn_id, "model": turn.model, "effort": turn.effort,
            "final_text": turn.final_text, "original_text": turn.original_text or turn.final_text,
            "error": turn.error, "timeline": turn.timeline, "command_jobs": [a for a in turn.agents.values() if a.get('job_id')],
            "changed_files": files, "commands": turn.commands, "images": kept_images, "files": kept_files,
            "links": self._turn_links(files, turn), "translated": turn.translated,
        }
        self.turns_dir.mkdir(parents=True, exist_ok=True)
        (self.turns_dir / f"{tid}.json").write_text(json.dumps(rec, ensure_ascii=False))
        self._turns_dir_cache = None
        if (sk_cache := getattr(self, "_search_key_cache", None)) is not None:
            try:
                sk_cache.pop(int(tid.split("-")[0]), None)
            except ValueError:
                pass
        return tid

    def _turn_links(self, files: list[str], turn) -> list[dict]:
        out = []
        for e in self.exts:
            try:
                out += [dict(x, ext=e.name) for x in e.turn_links(files, turn) or []]
            except Exception:  # noqa: BLE001 - 扩展出错不影响记录
                log.exception("扩展 %s 算链接出错", e.name)
        return out

    def links_of(self, rec: dict) -> list[dict]:
        """这一轮回复附的链接 [{label, url, title, icon, key, ext}]；老样子的记录先让扩展改成现在的样子。"""
        for e in self.exts:
            try:
                e.upgrade_record(rec)
            except Exception:  # noqa: BLE001
                log.exception("扩展 %s 读老记录出错", e.name)
        return [x for x in rec.get("links") or [] if isinstance(x, dict) and x.get("url")]

    def _ext_data(self, hook: str, *args) -> dict:
        """各扩展附在接口里的数据：{扩展名: 数据}，没有的不放。"""
        out = {}
        for e in self.exts:
            try:
                if (got := getattr(e, hook)(*args)) is not None:
                    out[e.name] = got
            except Exception:  # noqa: BLE001
                log.exception("扩展 %s 的 %s 出错", e.name, hook)
        return out

    def _turn(self, tid: str) -> dict | None:
        if not re.fullmatch(r"\d+-\d+", tid):
            return None
        try:
            return json.loads((self.turns_dir / f"{tid}.json").read_text())
        except (OSError, json.JSONDecodeError):
            return None

    @staticmethod
    def _attachments(rec: dict, key: str) -> dict[int, Path]:
        sent = rec.get("ended") or rec.get("started")
        if sent and attachment_expired(sent):
            return {}
        return {i: path for i, value in enumerate(rec.get(key) or []) if (path := Path(value)).is_file()}

    async def _index(self, request: web.Request) -> web.Response:
        """历史记录：按对话列，点对话名回到那个对话接着聊。"""
        convs: dict[int, list[dict]] = {}
        for p in self.turns_dir.glob("*.json"):
            try:
                r = json.loads(p.read_text())
                convs.setdefault(int(r["id"].split("-")[0]), []).append(r)
            except (OSError, json.JSONDecodeError, KeyError, ValueError):
                continue
        reg = getattr(self.bridge, "registry", None) if self.bridge else None
        last = lambda r: r.get("ended") or r.get("started") or 0
        rows = []
        for num, rs in sorted(convs.items(), key=lambda kv: -max(map(last, kv[1])))[:60]:
            rs.sort(key=last, reverse=True)
            s = reg.get(num) if reg else None
            if s and s.owner != "admin":
                continue
            name = s.name if s else re.sub(r"^#\d+\s*", "", rs[0].get("label", "")) or f"#{num}"
            bits = [f"{len(rs)} 轮", time.strftime("%m-%d %H:%M", time.localtime(last(rs[0]))), rs[0].get("title", "")]
            if s and s.hidden:
                bits.append("已删除")
            rows.append(f'<div class="card"><a href="{self.px}/?s={num}"><b>{html.escape(name)}</b></a>'
                        f'<div class="meta">{html.escape(" · ".join(b for b in bits if b))}</div></div>')
        top = "".join(self._ext_data("history_top").values())
        return self._page("远窗 · 历史记录", top + "<h1>历史记录</h1><p class='meta'>按对话列，最近动过的在前；点名字回到那个对话。</p>"
                          + ("".join(rows) or "<p class='meta'>还没有记录。</p>"))

    async def _turn_image(self, request: web.Request) -> web.StreamResponse:
        r = self._turn(request.match_info["tid"])
        i = int(request.match_info["i"])
        if not r or not (path := self._attachments(r, "images").get(i)):
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Cache-Control": "private, no-cache"})

    async def _turn_file(self, request: web.Request) -> web.StreamResponse:
        r = self._turn(request.match_info["tid"])
        i = int(request.match_info["i"])
        if not r or not (path := self._attachments(r, "files").get(i)):
            raise web.HTTPNotFound()
        name = path.name
        mime = _INLINE_MIME.get(Path(name).suffix.lower())
        inline = bool(mime) and request.query.get("download") != "1"
        headers = {
            "Cache-Control": "private, no-cache",
            "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(name)}",
        }
        if mime:
            headers["Content-Type"] = mime
        return web.FileResponse(path, headers=headers)

    # ---------- PDF 在手机上看：转成一页页图片（iPhone 的网页里直接放 PDF 只显示第一页、还缩不全） ----------
    def _pdf_dir(self, request: web.Request) -> tuple[Path, Path]:
        r = self._turn(request.match_info["tid"])
        i = int(request.match_info["i"])
        if not r or not (src := self._attachments(r, "files").get(i)):
            raise web.HTTPNotFound()
        if src.suffix.lower() != ".pdf":
            raise web.HTTPNotFound()
        return src, self.store_path.parent / "pdfpages" / f"{r['id']}-{i}"

    async def _pdf_pages(self, request: web.Request) -> web.Response:
        src, out = self._pdf_dir(request)
        if not any(out.glob("p-*.png")):
            out.mkdir(parents=True, exist_ok=True)
            exe = shutil.which("pdftoppm") or str(Path.home() / ".local/bin/pdftoppm")
            proc = await asyncio.create_subprocess_exec(exe, "-png", "-scale-to", "1400", "-l", "80", str(src), str(out / "p"),
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            try:
                await asyncio.wait_for(proc.wait(), 120)
            except asyncio.TimeoutError:
                proc.kill()
        pages = sorted(out.glob("p-*.png"), key=lambda p: int(p.stem.split("-")[-1]))
        base = f"{self.web_prefix}/dl/{request.match_info['tid']}/{request.match_info['i']}/p/"
        return web.json_response({"pages": [base + p.name for p in pages]})

    async def _pdf_page(self, request: web.Request) -> web.StreamResponse:
        _, out = self._pdf_dir(request)
        name = request.match_info["name"]
        if not re.fullmatch(r"p-\d+\.png", name) or not (out / name).is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(out / name, headers={"Cache-Control": "private, no-cache"})

    # ---------- 网页对话框的接口 ----------
    def _turn_files_map(self) -> dict[int, list[Path]]:
        """单次 scandir 缓存 turns 目录（按目录 mtime/size 失效），避免搜索时对上千会话重复 glob。"""
        try:
            st = self.turns_dir.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return {}
        cached = getattr(self, "_turns_dir_cache", None)
        if cached and cached[0] == sig:
            return cached[1]
        grouped: dict[int, list[tuple[int, Path]]] = {}
        try:
            with os.scandir(self.turns_dir) as it:
                for entry in it:
                    name = entry.name
                    if not name.endswith(".json"):
                        continue
                    dash = name.find("-")
                    if dash <= 0:
                        continue
                    num_s, ts_s = name[:dash], name[dash + 1:-5]
                    if num_s.isdigit() and ts_s.isdigit():
                        grouped.setdefault(int(num_s), []).append((int(ts_s), Path(entry.path)))
        except OSError:
            return {}
        by_num = {n: [p for _, p in sorted(items, key=lambda x: x[0])] for n, items in grouped.items()}
        self._turns_dir_cache = (sig, by_num)
        return by_num

    def _turn_paths(self, num: int) -> list[Path]:
        s = self.bridge.registry.get(num) if self.bridge and hasattr(self.bridge, "registry") else None
        inherited = getattr(s, "codex_records", [])
        hidden = set(getattr(s, "codex_hidden", []))
        own = self._turn_files_map().get(num, ())
        return [self.turns_dir / (tid + ".json") for tid in inherited if re.fullmatch(r"\d+-\d+", tid) and tid not in hidden] + [p for p in own if p.stem not in hidden]
