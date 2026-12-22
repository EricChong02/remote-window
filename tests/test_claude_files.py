import os
import time
from pathlib import Path

from anzhuo.report import Turn
from anzhuo.sessions import Session
from anzhuo.web.claude_files import collect


def setup_turn(tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    return work, Session(num=1, name="测试", engine="claude", cwd=str(work)), Turn(
        started=time.time()-3, ended=time.time()+1, via="web")


def test_only_named_current_outputs(tmp_path):
    root, s, t = setup_turn(tmp_path)
    for name in ["교안 1.pptx", "result.xlsx", "a.zip", "run.py", "middle.png", "previous.pdf", "temp.tmp.pdf"]:
        (root / name).write_text(name)
    os.utime(root / "previous.pdf", (t.started-5, t.started-5))
    t.commands = ["python run.py"]
    t.changed_files = [str(root / "middle.png")]
    t.original_text = ("완료: `교안 1.pptx`, result.xlsx입니다. [ZIP](a.zip)\n"
                       "previous.pdf temp.tmp.pdf\n```\nmiddle.png\n```")
    t.final_text = "译文会改变文件名"
    collect(s, t, tmp_path / "data")
    assert [Path(p).read_text() for p in t.files] == ["교안 1.pptx", "result.xlsx", "a.zip"]
    assert not t.images


def test_duplicate_outputs_and_unique_write(tmp_path):
    root, s, t = setup_turn(tmp_path)
    for sub in ["A", "B"]:
        (root / sub).mkdir()
        (root / sub / "图.html").write_text(sub)
        t.changed_files.append(str(root / sub / "图.html"))
    t.final_text = "완료 `A/图.html` `B/图.html`"
    collect(s, t, tmp_path / "data")
    assert [Path(p).read_text() for p in t.files] == ["A", "B"]
    assert len(set(t.files)) == 2
    t.files.clear()
    t.final_text = "완료"
    t.changed_files.pop()
    collect(s, t, tmp_path / "data2")
    assert [Path(p).read_text() for p in t.files] == ["A"]


def test_do_not_follow_links_or_infer_from_translation(tmp_path):
    root, s, t = setup_turn(tmp_path)
    other = tmp_path / "other"
    other.mkdir()
    secret = other / "secret.pdf"
    secret.write_text("secret")
    (root / "link.pdf").symlink_to(secret)
    (root / "alias").symlink_to(other, target_is_directory=True)
    (root / "hard.pdf").hardlink_to(secret)
    (root / ".private.pdf").write_text("hidden")
    (root / "x.pdf").write_text("translation only")
    (root / "empty.pdf").touch()
    t.commands = ["python build.py"]
    t.original_text = f"[file]({secret}) link.pdf alias/secret.pdf ../other/secret.pdf hard.pdf .private.pdf empty.pdf"
    t.final_text = "x.pdf"
    collect(s, t, tmp_path / "data")
    assert not t.files and not t.images and not (tmp_path / "data").exists()


def test_no_collection_for_other_accounts_engines_or_stopped_turns(tmp_path):
    root, s, t = setup_turn(tmp_path)
    (root / "file.pdf").write_bytes(b"test")
    t.changed_files = ["file.pdf"]
    t.final_text = "file.pdf"
    for obj, key, val in [(s,"owner","guest"), (s,"root",str(root)), (s,"engine","codex"),
                          (t,"interrupted",True), (t,"is_error",True), (t,"via","auto"), (t,"schedule_id","1")]:
        old = getattr(obj, key)
        setattr(obj, key, val)
        collect(s, t, tmp_path / "data")
        assert not t.files
        setattr(obj, key, old)


def test_same_name_links_point_to_distinct_copies(tmp_path):
    from anzhuo.web.claude_files import renamed_links
    from anzhuo.web.threads import _attachment_previews

    root, s, t = setup_turn(tmp_path)
    t.commands = ["python export.py"]
    for sub in ("v1", "v2"):
        src = root / sub / "文档.pdf"
        src.parent.mkdir()
        src.write_text(sub)
        t.original_text += f"[{sub}](<{src}>) "
    aliases = collect(s, t, tmp_path / "data")
    shown = renamed_links(t.original_text, aliases)
    files = [{"name": Path(p).name, "url": f"/dl/{i}"} for i, p in enumerate(t.files)]
    assert _attachment_previews(shown, {}, files) == "[v1](/dl/0) [v2](/dl/1) "


def test_limit_and_copy_failure_do_not_publish_source(tmp_path, monkeypatch):
    from anzhuo.web import claude_files

    root, s, t = setup_turn(tmp_path)
    t.commands = ["python export.py"]
    for i in range(13):
        name = f"doc{i}.pdf"
        (root / name).write_bytes(b"x" * (15 if i == 0 else 4))
        t.final_text += name + " "
    monkeypatch.setattr(claude_files, "_MAX_SIZE", 10)
    collect(s, t, tmp_path / "data")
    assert [Path(p).name for p in t.files] == [f"doc{i}.pdf" for i in range(1, 11)]
    t.files.clear()
    bad = tmp_path / "broken"
    bad.write_text("not a folder")
    collect(s, t, bad)
    assert not t.files


def test_wsf_generated_by_shell_then_resent_from_previous_turn(tmp_path):
    import json

    root, s, t = setup_turn(tmp_path)
    data = tmp_path / "data"
    folder = root / "成品"
    folder.mkdir()
    script = folder / "会考Python双账号定位-2.0.wsf"
    script.write_bytes(b"test fixture only")
    other = folder / "其他-2.1.wsf"
    other.write_text("old")
    os.utime(other, (t.started-10, t.started-10))
    t.changed_files = [str(root / ".build" / "build.js")]
    t.commands = ["node .build/build.js"]
    t.original_text = "**`成品/会考Python双账号定位-2.0.wsf`**\n다른 파일 `成品/其他-2.1.wsf`"
    collect(s, t, data)
    assert [Path(p).name for p in t.files] == [script.name]
    tid = f"{s.num}-{int(t.started)}"
    (data / "turns").mkdir()
    record = data / "turns" / (tid + ".json")
    rec = dict(id=tid, cwd=s.cwd, via="web", ended=t.ended, files=t.files)
    record.write_text(json.dumps(rec))
    script.unlink()

    def resend(said="把文件发给我", reply="완료"):
        msg = Turn(started=t.ended+2, ended=t.ended+4, via="web", said=said, original_text=reply)
        collect(s, msg, data)
        return [Path(p) for p in msg.files]

    assert not resend("不要把文件发给我")
    assert not resend("发")
    assert not resend("介绍一下", "把文件发给我")
    assert not resend(reply="`其他-2.1.wsf`")
    saved, = resend(reply=f"`{script.name}` {script}")
    assert saved.parent != Path(t.files[0]).parent and saved.read_bytes() == b"test fixture only"
    assert len(resend("再发一次")) == 1
    record.write_text(json.dumps({**rec, "files": [str(other)]}))
    assert not resend(reply=other.name)
    record.write_text(json.dumps({**rec, "ended": time.time()-31*86400}))
    assert not resend()
    record.write_text(json.dumps({**rec, "id": "2-123"}))
    assert not resend()


def test_name_and_folder_separated_in_reply(tmp_path):
    root, s, t = setup_turn(tmp_path)
    folder = root / "成品"
    folder.mkdir()
    script = folder / "课堂脚本-1.0.wsf"
    script.write_bytes(b"fixture")
    (folder / "另一个.wsf").write_text("not requested")
    t.changed_files = [str(root / ".build" / "build.js")]
    t.commands = ["node .build/build.js"]
    t.original_text = "## `课堂脚本-1.0.wsf`\n\n`课堂脚本-1.0.wsf` 실행\n\n스크립트는 `成品/`에 있습니다."
    collect(s, t, tmp_path / "data")
    saved, = t.files
    assert Path(saved).name == script.name and Path(saved).read_bytes() == b"fixture"


def test_split_paths_require_unique_current_safe_candidate(tmp_path):
    root, s, t = setup_turn(tmp_path)
    for name in ("A", "B", "outbox", ".private"):
        (root / name).mkdir()
        (root / name / "教案 1.pdf").write_text(name)
    (root / "alias").symlink_to(root / "B", target_is_directory=True)
    t.commands = ["python build.py"]
    t.original_text = "`教案 1.pdf` 在 `A/`、`B/`、`alias/`、`outbox/`、`.private/`"
    collect(s, t, tmp_path / "data")
    assert not t.files
    os.utime(root / "A/教案 1.pdf", (t.started-10, t.started-10))
    collect(s, t, tmp_path / "data")
    assert [Path(p).read_text() for p in t.files] == ["B"]


def test_filename_only_uses_matching_long_command_detail(tmp_path):
    root, s, t = setup_turn(tmp_path)
    folder = root / "教学材料" / "第 1 课"
    folder.mkdir(parents=True)
    file = folder / "课堂练习 1.wsf"
    file.write_bytes(b"fixture")
    detail = "python build.py " + "x" * 1650 + ' "教学材料/第 1 课/课堂练习 1.wsf"'
    t.commands = [detail[:200]]
    t.original_text = "준비했습니다: `课堂练习 1.wsf`"
    t.timeline = [{"kind": "say", "detail": detail}, {"kind": "do", "detail": "unrelated " + detail}]
    collect(s, t, tmp_path / "data")
    assert not t.files
    t.timeline.append({"kind": "do", "detail": detail})
    collect(s, t, tmp_path / "data")
    saved, = t.files
    assert Path(saved).read_bytes() == file.read_bytes()


def test_filename_only_without_command_path_must_be_unambiguous(tmp_path):
    root, s, t = setup_turn(tmp_path)
    (root / "成品").mkdir()
    (root / "成品" / "课堂练习.wsf").write_text("fixture")
    (root / "成品" / "另一个.wsf").write_text("ignore")
    duplicate = root / "课堂练习.wsf"
    duplicate.write_text("another version")
    t.commands = ["node build.js"]
    t.original_text = "준비했습니다: `课堂练习.wsf`"
    collect(s, t, tmp_path / "data")
    assert not t.files
    os.utime(duplicate, (t.started - 5, t.started - 5))
    collect(s, t, tmp_path / "data")
    assert [Path(p).read_text() for p in t.files] == ["fixture"]


def test_earlier_output_named_with_folder_and_inspected_this_turn(tmp_path):
    root, s, t = setup_turn(tmp_path)
    for folder in ("成品", "原始材料"):
        (root / folder).mkdir()
    for path in ("成品/预检.wsf", "成品/旧版.wsf", "原始材料/软件.zip", "预检说明.md"):
        (root / path).write_text(path)
        os.utime(root / path, (t.started - 3600, t.started - 3600))
    t.commands = ["head -60 成品/预检.wsf; cat 成品/旧版.wsf 原始材料/软件.zip 预检说明.md"]
    t.original_text = ("다운로드: `成品/预检.wsf`\n`预检.wsf`를 더블클릭합니다. "
                       "설치 파일은 `原始材料/软件.zip`, 설명은 `预检说明.md`, `旧版.wsf`는 쓰지 마세요.")
    collect(s, t, tmp_path / "data")
    assert [Path(p).read_text() for p in t.files] == ["成品/预检.wsf"]
    # 本轮没查看过的旧成品，即使回复写了完整路径也不发。
    t.files.clear()
    t.commands = ["ls 成品"]
    collect(s, t, tmp_path / "data2")
    assert not t.files
