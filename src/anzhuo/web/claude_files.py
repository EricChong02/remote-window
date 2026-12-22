"""只在手动 Claude 轮次结束时收成品。原回复用于定位，译文和历史记录不触发文件读取。"""
from __future__ import annotations

import json
import os
import re
import stat
from pathlib import Path
from urllib.parse import quote

from ..cleanup import attachment_expired
from ..engines.base import GIVE_EXT, IMG_EXT, WEB_EXT, replace_attachment_links

_FORMATS = GIVE_EXT + WEB_EXT + (".txt", ".md", ".tsv", ".wav", ".m4a", ".webm", ".epub", ".rtf", ".wsf")
_MAX_SIZE = 300 * 1024 * 1024
# 反引号、引号和尖括号里的路径可以带空格。普通路径在扩展名后允许韩语助词。
_NAMES = re.compile(
    r'(?P<q>[`"\'])(?P<quoted>[^\n]{1,1024}?)(?P=q)|<(?P<angle>[^<>\n]+)>'
    r'|(?<![\w./:~-])(?P<plain>[~\w./+-]+?(?:' + "|".join(map(re.escape, _FORMATS)) +
    r'))(?![a-z0-9_/-]|\.[a-z0-9])', re.I)
_OUTPUT_DIRS = ("成品", "导出", "output", "outputs", "dist")
_IGNORE = {"node_modules", "__pycache__", "inbox", "outbox", "pdfpages", "tmp", "temp", "cache", "previews"}


def _names(text):
    for m in _NAMES.finditer(text):
        name = m["quoted"] or m["angle"] or m["plain"]
        if name.lower().endswith(_FORMATS):
            yield name


def _reply(turn):
    return re.sub(r'(?ms)^\s*(?:```|~~~).*?(?:^\s*(?:```|~~~)|\Z)', '', turn.original_text or turn.final_text)


def _command_texts(turn):
    details = [e.get("detail") or "" for e in turn.timeline if e.get("kind") == "do"]
    return [*turn.commands, *details]


def _delivered_earlier(turn):
    """回复点名成品目录里的完整路径、本轮又实际查看过它时，按交付处理，不看修改时间。
    只给文件名、在原始材料等其他目录、或本轮没碰过的旧文件仍跳过。"""
    commands = _command_texts(turn)
    found = set()
    for raw in _names(replace_attachment_links(_reply(turn), lambda *a: " ")):
        parts = Path(raw).parts
        if len(parts) > 1 and any(d in _OUTPUT_DIRS for d in parts[:-1]) and any(raw in c for c in commands):
            found.add(raw)
    return found


def _candidates(turn, cwd, split_paths):
    reply = _reply(turn)
    links = []

    def link(image, label, path, markup):
        links.append(path)
        return " "

    plain = replace_attachment_links(reply, link)
    named = links + list(_names(plain))
    # 报告命令只留 200 字。用对应的实际操作详情补齐路径，不解析助手的解释或思考。
    commands = dict.fromkeys(turn.commands)
    details = (e.get("detail") or "" for e in turn.timeline if e.get("kind") == "do")
    outputs = dict.fromkeys(turn.changed_files)
    for cmd in [*commands, *(v for v in details if len(v) > 200 and v[:200] in commands)]:
        outputs.update(dict.fromkeys(_names(cmd)))

    writes = {cwd / p for p in turn.changed_files}
    dirs = list(dict.fromkeys(re.findall(r"`([^`\n]{1,512}/)`", plain)))[:12]
    if re.search(r"(?<![\w./])成品/", plain) and "成品/" not in dirs:
        dirs.append("成品/")
    for path in dict.fromkeys(named):
        if Path(path).name == path and commands:
            # 只有文件名时不能先取根目录同名文件。汇总路径，统一校验时间和唯一性。
            split_paths[path] = [path, *(directory + path for directory in dirs)]
        elif commands or cwd / path in writes:
            yield path, True
    for raw in outputs:
        name = Path(raw).name
        if name in split_paths:
            split_paths[name].append(raw)
        elif name in named or name in turn.said or (
                name in reply and not any(p.endswith("/" + name) for p in named)):
            yield raw, True
        elif not named and raw in turn.changed_files and raw.lower().endswith(GIVE_EXT + WEB_EXT):
            yield raw, False


def _source(raw, roots, data):
    if not raw.lower().endswith(_FORMATS) or '\x00' in raw or '://' in raw:
        return
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = roots[0] / p
    if '..' in p.parts or p.name.startswith(('~', '#')) or p.stem.lower().endswith(('.tmp', '.bak', '.partial')):
        return
    for root in roots:
        # macOS 的 /var 或工作目录可能是别名，Claude 写入时会返回真实根路径。
        # 只解析已经授权的根目录；候选文件及子目录仍逐级禁止跟随链接。
        base = root.resolve()
        prefix = root if p.is_relative_to(root) else base
        if not p.is_relative_to(prefix):
            continue
        parts = p.relative_to(prefix).parts
        if not parts or any(s.startswith('.') or s.lower() in _IGNORE for s in parts):
            return
        src = base.joinpath(*parts)
        if src.is_relative_to(data):
            return
        return base, parts


def _snapshot(base, parts, out, turn, *, archived=False, probe=False):
    # 逐级打开，阻止校验与复制之间的目录替换和符号链接跳转。
    fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = child
        src = os.open(parts[-1], os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW, dir_fd=fd)
    finally:
        os.close(fd)
    with os.fdopen(src, "rb") as f:
        st = os.fstat(src)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or not 0 < st.st_size <= _MAX_SIZE
                or (not archived and not turn.started <= st.st_mtime <= turn.ended)):
            return
        if probe:
            return True
        out.mkdir(mode=0o700, parents=True, exist_ok=True)
        original = target = out / parts[-1]
        for i in range(2, 102):
            try:
                dest = target.open("xb")
                break
            except FileExistsError:
                target = original.with_name(f"{original.stem} ({i}){original.suffix}")
        else:
            return
        try:
            with dest:
                # 限制复制量，防止持续写入的文件占满磁盘。
                remaining = st.st_size
                while remaining and (chunk := f.read(min(1024 * 1024, remaining))):
                    dest.write(chunk)
                    remaining -= len(chunk)
                if dest.tell() != st.st_size or os.fstat(src).st_mtime_ns != st.st_mtime_ns:
                    raise OSError("文件仍在变化")
        except OSError:
            target.unlink(missing_ok=True)
            raise
        return str(target)


# 只接受用户自己发来的明确补发短句，模型回复/引用中出现类似文字不触发。
_RESEND = re.compile(
    r"(?:请|麻烦)?你?(?:再|重新)?(?:把|将)?(?:刚才的?|上(?:一)?轮的?|这[个份]|那[个份])?"
    r"(?:(?:文件|附件|脚本|原件|成品|课件|图片|文档)(?:再|重新|重|补)?|再|重新|重|补)"
    r"(?:发送?|传)(?:给我|我|过来|一下|一遍|一次){0,2}(?:吧|呀|啊|谢谢)?[，。！!]*"
)


def _resend_previous(s, turn, data, out):
    """只补发同一对话上一轮已归档的副本。不能从回复路径捞取任意旧文件。"""
    paths = (p for p in (data / "turns").glob(f"{s.num}-*.json")
             if re.fullmatch(r"\d+-\d+", p.stem) and int(p.stem.split("-")[1]) < int(turn.started))
    prev = max(paths, key=lambda p: int(p.stem.split("-")[-1]), default=None)
    if prev is None or prev.is_symlink() or prev.stem in getattr(s, "codex_hidden", ()):
        return
    rec = json.loads(prev.read_text())
    if (rec.get("id") != prev.stem or rec.get("cwd") != s.cwd or rec.get("via") != "web"
            or rec.get("interrupted") or rec.get("error") or attachment_expired(rec.get("ended") or 0)):
        return
    folder = data / "outbox" / prev.stem
    files = [Path(v) for k in ("files", "images") for v in rec.get(k, [])]
    reply = turn.original_text or turn.final_text
    named = {Path(p).name for p in _names(reply)}
    for p in files[:10]:
        if (p.parent != folder or p.name.startswith(".") or not p.name.lower().endswith(_FORMATS)
                or (p.name not in reply and (len(files) != 1 or named))):
            continue
        saved = _snapshot(data, ("outbox", prev.stem, p.name), out, turn, archived=True)
        if saved:
            (turn.images if p.suffix.lower() in IMG_EXT else turn.files).append(saved)


def collect(s, turn, data_dir: Path):
    if (s.engine != 'claude' or s.owner != 'admin' or s.root or turn.via != 'web'
            or turn.is_error or turn.interrupted or turn.schedule_id or not turn.ended):
        return
    resend = _RESEND.fullmatch(turn.said.strip())
    if not (turn.commands or turn.changed_files or resend):
        return
    roots = [Path(p).expanduser() for p in (s.cwd, *s.add_dirs) if p]
    if not roots or not roots[0].is_absolute():
        return
    data = data_dir.resolve()
    out = data / 'outbox' / f'{s.num}-{int(turn.started)}'
    if out.is_symlink() or out.parent.is_symlink():
        return
    seen, pending, renamed = set(), [], {}

    earlier = _delivered_earlier(turn)

    def save(src, raw):
        if saved := _snapshot(*src, out, turn, archived=raw in earlier):
            target = Path(saved)
            (turn.images if target.suffix.lower() in IMG_EXT else turn.files).append(saved)
            if target.name != Path(raw).name:
                renamed[raw] = target.name

    split_paths = {}
    for raw, named in _candidates(turn, roots[0], split_paths):
        try:
            src = _source(raw, roots, data)
            if not src or src in seen:
                continue
            seen.add(src)
            if not named:
                pending.append((src, raw))
                continue
            save(src, raw)
        except (OSError, ValueError, RuntimeError):
            continue
        if len(turn.images) + len(turn.files) >= 10:
            break
    # 精确路径已归档的优先。同名候选不唯一时不能猜是哪一份。
    for name, paths in split_paths.items():
        if len(turn.images) + len(turn.files) >= 10:
            break
        if any(Path(p).name == name for p in turn.files + turn.images):
            continue
        matches = {}
        # 构建脚本可能把路径拼出来，或命令在详细记录里也被截断。只按原名检查
        # 常见的成品目录，不遍历项目，不使用其他会话的发件箱。
        paths.extend(f"{folder}/{name}" for folder in _OUTPUT_DIRS)
        for raw in dict.fromkeys(paths):
            try:
                src = _source(raw, roots, data)
                if src and src not in seen and _snapshot(*src, out, turn, probe=True):
                    matches[src] = raw
            except (OSError, ValueError, RuntimeError):
                continue
        if len(matches) == 1:
            try:
                save(*matches.popitem())
            except (OSError, ValueError):
                pass
    # 没写文件名时仅接收唯一的明确写入项，避免把一批中间图也发出去。
    if not (turn.images or turn.files) and len(pending) == 1:
        try:
            save(*pending[0])
        except (OSError, ValueError):
            pass
    if resend and not (turn.images or turn.files):
        try:
            _resend_previous(s, turn, data, out)
        except (OSError, ValueError):
            pass
    return renamed


def renamed_links(text, renamed):
    """同名文件在发件箱里已加序号，正文预览也要指向对应副本。"""
    def replace(image, label, path, markup):
        if path not in renamed:
            return markup
        return ("!" if image else "") + f"[{label}](sandbox:/{quote(renamed[path])})"

    return replace_attachment_links(text, replace)
