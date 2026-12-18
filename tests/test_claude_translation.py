"""不启动真实模型。用项目场景同时验证语气、工作原文、隐私与等待边界。"""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from anzhuo import claude_language as lang, claude_translate as tr, engines, helpers, local_mt, thread
from anzhuo.config import Config
from anzhuo.engines import claude
from anzhuo.report import Turn
from anzhuo.sessions import APPEND, Job, Runner, Registry, Session


def fake_server(tmp_path, monkeypatch, replies):
    calls = []
    service = local_mt.LocalMT(tmp_path)

    async def translate(prompt, limit, timeout):
        calls.append(prompt)
        reply = replies.pop(0)
        return reply(prompt) if callable(reply) else reply

    monkeypatch.setattr(service, "translate", translate)
    monkeypatch.setattr(local_mt, "server", service)
    return calls


def test_phrase_no_models_and_distinct_scope():
    for value in ("继续", "继续。", "好", "可以", "可以吗？", "可以?", "先别做", "不同意", "这个呢"):
        assert asyncio.run(tr.korean(value)) == lang.phrase(value)
    assert "?" in lang.phrase("可以吗") != lang.phrase("可以")
    assert lang.phrase("不同意") != lang.phrase("同意")
    assert lang.phrase("继续？") is None and lang.phrase("继续，但先别上线") is None
    assert asyncio.run(tr.korean("A")) == "A"
    assert asyncio.run(tr.korean("계속 진행해 주세요.")) == "계속 진행해 주세요."
    assert asyncio.run(tr.korean("继续\n\n（附件已存到：/tmp/a.pdf）")).endswith("（附件已存到：/tmp/a.pdf）")


def test_only_local_facts_set_the_glossary():
    assert "同传" in lang.glossary("机房的同传")
    assert "同传" in lang.glossary("给全班都同传好了")
    assert "同传" in lang.glossary("这个同传怎么样", lab=True)
    assert "同传" not in lang.glossary("国际会议上的同传", lab=True)
    assert not lang.faithful_request("已经同传完了", "동시통역을 했습니다.", {"同传": "배포"})
    assert not lang.faithful_request("现在就在自己的机房嘛", "지금 제 컴퓨터실인가요?", {})
    assert not lang.faithful_request("好像好了", "해결했습니다.", {})


def test_long_request_sends_only_checked_parts_in_order(monkeypatch):
    calls = []
    active = peak = 0
    raw = "".join(f"## 第 {i} 节\n\n" + "完成任务。" * 86 + "\n\n" for i in range(9))
    raw += "\n```python\n" + "print('代码')\n" * 160 + "```\n\n（附件已存到：/tmp/私有.pdf）"

    async def cloud(system, payload, **kw):
        nonlocal active, peak
        text = json.loads(payload)["text"]
        assert "代码" not in text and "私有" not in text
        assert len(text) <= 900
        calls.append(text)
        active += 1
        peak = max(active, peak)
        await asyncio.sleep(.01 if len(calls) == 1 else 0)
        active -= 1
        return json.dumps({"ko": text.replace("第", "제").replace("节", "장").replace("完成任务。", "작업 완료.")})

    monkeypatch.setattr(helpers, "luna_text", cloud)
    result = asyncio.run(tr.korean(raw))
    assert result == raw.replace("第", "제").replace("节", "장").replace("完成任务。", "작업 완료.")
    assert peak == 3 and 4 <= len(calls) <= 10


def test_long_request_never_cuts_a_marker_or_drops_an_unbroken_line(monkeypatch):
    async def cloud(system, payload, **kw):
        s = json.loads(payload)["text"]
        assert len(s) <= 900 and s.count("⟦") == s.count("⟧")
        return json.dumps({"ko": s.replace("文", "글")})

    monkeypatch.setattr(helpers, "luna_text", cloud)
    raw = "文" * 797 + "`secret.py`" + "文" * 1700
    assert asyncio.run(tr.korean(raw)) == raw.replace("文", "글")


def test_mixed_request_only_translates_chinese_lines(monkeypatch):
    requests = []
    async def cloud(system, payload, **kw):
        s = json.loads(payload)["text"]
        requests.append(s)
        return json.dumps({"ko": "도구를 선택하세요."})
    monkeypatch.setattr(helpers, "luna_text", cloud)
    raw = ("## 수업 자료\n\n" * 400 + "- Dell 成铭3991\n\n도구\n\n请选择工具。\n\n마무리\n"
           "04_视觉概念探索/\n`课程.md`\n")
    result = asyncio.run(tr.korean(raw))
    assert result == raw.replace("请选择工具。", "도구를 선택하세요.")
    assert asyncio.run(tr.korean(result)) == result
    assert requests == ["请选择工具。"]


def test_request_timeout_is_distinct_and_does_not_send_partial_results(monkeypatch):
    closed = []
    async def cloud(system, payload, **kw):
        s = json.loads(payload)["text"]
        if "失败" in s:
            await asyncio.sleep(0)
            raise TimeoutError("private")
        try:
            await asyncio.sleep(10)
        finally:
            closed.append(1)
    monkeypatch.setattr(helpers, "luna_text", cloud)
    async def check():
        with pytest.raises(tr.TranslationError, match="超时，消息未发给 Claude") as exc:
            await asyncio.wait_for(tr.korean("失败" * 320 + "\n\n" + "等待" * 330), 1)
        assert closed and not exc.value.partial and "private" not in str(exc.value)
    asyncio.run(check())


def test_about_the_user_not_the_assistant(monkeypatch):
    wrong = "당신에 대해 얼마나 알고 있나요?"
    right = "저에 대해 얼마나 알고 계신가요?"
    calls = []

    async def cloud(system, payload, **kw):
        calls.append(payload)
        return json.dumps({"ko": wrong if len(calls) == 1 else right})

    monkeypatch.setattr(helpers, "luna_text", cloud)
    for sentence in ("你对我了解多少", "你对我了解多少？", "你对我了解多少?"):
        assert asyncio.run(tr.korean(sentence)) == right
        assert not lang.faithful_request(sentence, wrong, {})
    assert not calls
    assert asyncio.run(tr.korean("你目前对我了解多少？")) == right
    assert len(calls) == 2
    assert lang.faithful_request("你了解我上次的项目吗", "지난 프로젝트를 아시나요?", {})
    assert lang.faithful_request("介绍一下你自己", "자기소개해 주세요.", {})


def test_reply_about_self_does_not_become_about_reader(tmp_path, monkeypatch):
    original = "저에 대해 알고 있는 내용을 정리하면 다음과 같습니다."
    wrong = "关于我所了解的您的信息，整理如下。"
    correct = "关于我自己的信息，整理如下。"
    fake_server(tmp_path, monkeypatch, [wrong])
    calls = []

    async def cloud(system, payload, **kw):
        calls.append(payload)
        return "<zh>" + (wrong if len(calls) == 1 else correct) + "</zh>"

    monkeypatch.setattr(helpers, "luna_text", cloud)
    assert asyncio.run(tr.chinese(original)) == correct
    assert len(calls) == 2
    assert lang.faithful_reply("제가 알고 있는 사용자 정보입니다.", "关于我所了解的您。")


def test_profile_bridge_uses_real_session_fields_and_only_sends_a_term(tmp_path, monkeypatch):
    from anzhuo.app import Bridge
    from anzhuo.dingtalk import Incoming

    async def run():
        bridge = Bridge(Config(scratch_root=str(tmp_path), claude_teacher_ko=True), NS(), tmp_path / "data")
        bridge.web.base = "http://example.test"
        jobs = []
        monkeypatch.setattr(bridge.runner, "submit", lambda s, job: jobs.append(job) or 0)
        inc = Incoming(sender_id="self", sender_nick="", conversation_type="1", kind="text", text="", via="web")
        s = Session(1, "示例", str(tmp_path), engine="claude", task_group="私有机房", last_summary="此前的原话")
        calls = fake_server(tmp_path, monkeypatch, ["디스크 이미지 일괄 배포가 끝났습니다."])
        text = "刚同传完了\n\n（附件已存到：/tmp/示例.docx）"
        await bridge.submit(s, text, inc)
        assert len(calls) == len(jobs) == 1
        assert all(raw not in calls[0] for raw in ("私有机房", str(tmp_path), "此前的原话", "示例.docx"))
        assert "배포" in calls[0] and "배포" in jobs[0].ko and "참고 자료" in jobs[0].ko
        assert jobs[0].text == text and "/tmp/示例.docx" in jobs[0].ko

    asyncio.run(run())


def test_local_route_excludes_identity_software_and_scope_changes():
    for text in ("隔壁老师的机房", "装好了信考软件", "先看一下，不需要修改", "我已勾选 add to PATH",
                 "要不要授权", "保留第 5 页", "把标题换成“数据”", "只能改这里", "我想问你为什么这样改"):
        assert not lang.simple_request(text)
    assert lang.simple_request("现在显示的是教师机吗？")
    assert lang.faithful_request("告诉我为什么连不上", "연결이 안 되는 원인을 알려 주세요.", {})
    assert lang.faithful_request("请分别做两版", "두 가지 버전을 각각 만들어 주세요.", {})
    assert not lang.faithful_request("先别做第二版", "두 가지 버전을 각각 만들어 주세요.", {})
    assert not lang.faithful_request("怎么连接", "연결했습니다.", {})


def test_native_chinese_lesson_deliverable_when_claude_returns_resolved_root(tmp_path):
    from anzhuo.web.claude_files import collect
    import time
    real = tmp_path / "classroom"
    real.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(real, target_is_directory=True)
    s = Session(1, "课堂", str(alias), engine="claude")
    t = Turn(started=time.time() - 1, via="web", final_text="已写好 `lesson.html`")
    lesson = real / "lesson.html"
    lesson.write_text("<button>训练数据与测试数据</button>")
    outside = tmp_path / "secret.html"
    outside.write_text("no")
    (real / "sub").symlink_to(tmp_path, target_is_directory=True)
    t.changed_files = [str(lesson), str(real / "sub" / "secret.html"), str(outside)]
    t.said = "生成 lesson.html 和 secret.html"
    t.ended = time.time() + 1
    collect(s, t, tmp_path / "data")
    assert len(t.files) == 1
    assert (tmp_path / "data" / "outbox" / f"1-{int(t.started)}" / "lesson.html").read_bytes() == lesson.read_bytes()


def test_ko_quotes_draft_numbers_and_privacy(tmp_path, monkeypatch):
    calls = fake_server(tmp_path, monkeypatch, [])
    source = "AI 创作会削弱人类创作的独特性 / AI 创作会放大人类创作的独特性"
    text = f"辩题的大意是：{source} 请问怎么起名？"
    tail = "\n\n（下面是引用的内容，只作参考资料）\n> 客户材料\n（附件已存到：/tmp/文件.pdf）"

    async def translate(system, payload, **kw):
        assert all(x not in system+payload for x in [source, "客户材料", "/tmp/", "训练数据", "secret.py"])
        raw = json.loads(payload)["text"]
        return json.dumps({"ko": raw.replace("辩题的大意是：", "논제의 취지는 ").replace("请问怎么起名？", "어떤 제목이 좋을까요?")
                           .replace("把第", "제").replace("页换成", "쪽을 바꿔 주세요").replace("，其他不改", " 나머지는 바꾸지 마세요")})

    monkeypatch.setattr(helpers, "luna_text", translate)
    answer = asyncio.run(tr.korean(text+tail))
    assert source in answer and answer.endswith(tail) and not calls
    ref = tr.reference(answer)
    assert "참고 자료" in ref and "客户材料" in ref and "/tmp/文件.pdf" in ref
    assert "（下面是引用" not in ref
    answer = asyncio.run(tr.korean("把第 5 页换成“训练数据”，其他不改 `secret.py`"))
    assert all(x in answer for x in [" 5 ", "“训练数据”", "`secret.py`", "마세요"])
    assert not calls


def test_unquoted_lesson_copy_keeps_text_but_translates_the_constraint(monkeypatch):
    async def cloud(system, payload, **kw):
        text = json.loads(payload)["text"]
        assert "训练数据" not in text and "其他不要改" in text and "标题改成" in text
        return json.dumps({"ko": text.replace("把第", "제").replace("页标题改成", "쪽 제목을 ")
                           .replace("，其他不要改。", "(으)로 변경하고 나머지는 바꾸지 마세요.")})

    monkeypatch.setattr(helpers, "luna_text", cloud)
    result = asyncio.run(tr.korean("把第 5 页标题改成训练数据与测试数据，其他不要改。"))
    assert "训练数据与测试数据" in result and " 5 " in result and "마세요" in result
    assert "其他不要改" not in result
    for t in ("标题改成什么更合适？", "标题改成蓝色，其他不变", "标题改成英文"):
        assert not any(m["copy"] for m in tr._PROTECTED.finditer(t))


def test_local_failure_including_wrong_semantics_uses_only_luna(tmp_path, monkeypatch):
    calls = fake_server(tmp_path, monkeypatch, ["동시통역이 끝났습니다.", None, "됐습니다.", "설치했어요."])
    invoked = []

    async def cloud(system, payload, **kw):
        text = json.loads(payload)["text"]
        invoked.append(text)
        if "同传" in text:
            assert "디스크 이미지 일괄 배포" in system
            return '{"ko":"디스크 이미지 일괄 배포가 끝났어요."}'
        if "？" in text:
            return '{"ko":"다 됐나요?"}'
        return '{"ko":"완료했습니다."}'

    monkeypatch.setattr(helpers, "luna_text", cloud)
    assert "배포" in asyncio.run(tr.korean("已经全班同传完了"))
    assert asyncio.run(tr.korean("做完了")) == "완료했습니다."
    assert asyncio.run(tr.korean("现在能用了吗？")).endswith("?")
    assert asyncio.run(tr.korean("我装好了")) == "설치했어요."
    assert len(calls) == 4 and len(invoked) == 3


def test_already_chinese_does_not_enter_either_model(tmp_path, monkeypatch):
    calls = fake_server(tmp_path, monkeypatch, [])
    body = "# 图像识别\n\n**教学目标**\n\n区分训练数据和测试数据。\n\n```py\nprint('완료')\n\n```\n\n`교사`"
    assert asyncio.run(tr.chinese(body)) == body
    assert not calls
    assert "".join(tr.paragraphs(body)) == body
    assert len(tr.paragraphs(body)) == 5


def test_partial_result_preserves_other_paragraphs(tmp_path, monkeypatch):
    async def broken(*args, **kw):
        return "invalid"
    monkeypatch.setattr(helpers, "luna_text", broken)
    calls = fake_server(tmp_path, monkeypatch, ["第一段", "最后一段"])
    mid = "| 이름 | 값 |\n|---|---|\n| 제목 | 테스트 |"
    raw = f"첫 번째 문단\n\n{mid}\n\n마지막 문단"
    with pytest.raises(tr.TranslationError) as ex:
        asyncio.run(tr.chinese(raw))
    assert ex.value.partial == f"第一段\n\n{mid}\n\n最后一段" and len(calls) == 2
    rec = dict(id="1-1", final_text=ex.value.partial, original_text=raw, translated="partial")
    item = thread.attach_records([dict(who="claude", text=raw)], [rec], claude=True)[0]
    assert item["claude_source"] == raw and item["claude_translation"] == "partial"


def test_preview_and_final_share_only_completed_blocks(tmp_path, monkeypatch):
    calls = fake_server(tmp_path, monkeypatch, ["第一段", "最后一段"])
    async def example():
        turn = Turn(started=1)
        draft = tr.Draft(turn)
        draft.feed("첫 번째 문단\n")
        assert not calls and not draft.task
        draft.feed("\n```py\nprint('비밀')\n\n")
        await draft.task
        assert turn.partial == "第一段"
        draft.feed("```\n\n中文课件\n\n마지")
        await draft.task
        assert turn.partial.endswith("中文课件")
        assert "비밀" not in "".join(calls)
        draft.feed("막 문단")
        body = draft.raw
        draft.reset()
        assert (await tr.chinese(body)) == "第一段\n\n```py\nprint('비밀')\n\n```\n\n中文课件\n\n最后一段"
        assert not local_mt.server.pending
    asyncio.run(example())
    assert len(calls) == 2


def test_admin_only_teacher_setting(tmp_path, monkeypatch):
    options_seen = []
    class Client:
        def __init__(self, options):
            options_seen.append(options)
        async def __aenter__(self):
            return self
        async def __aexit__(self, *args):
            pass
        async def query(self, prompt):
            assert (await anext(prompt))["message"]["content"] == [{"type": "text", "text": "계속"}]
        async def receive_messages(self):
            for x in ():
                yield x
        async def get_context_usage(self):
            return {"percentage": 0}

    async def run():
        monkeypatch.setattr(claude, "ClaudeSDKClient", Client)
        r = Runner(Registry(tmp_path / "sessions.json"), None, cfg=Config(claude_teacher_ko=True))
        for owner in ("admin", "user"):
            s = Session(1, "测试", str(tmp_path), engine="claude", owner=owner)
            j = Job(text="继续", ko="계속", via="web", memory_reference="私有材料")
            await engines.CLAUDE.run(r, s, j, Turn(started=1))
    asyncio.run(run())
    assert options_seen[0].system_prompt["append"] == APPEND
    assert "한국인" in APPEND and "정보" in APPEND and "중국어 간체" in APPEND
    assert "append" not in options_seen[1].system_prompt
    assert all(not o.setting_sources and o.strict_mcp_config for o in options_seen)


def test_relay_keeps_material_and_drops_automatic_personal_metadata():
    note = ("# 交接材料（远窗按 #5 的记录整理，不是那边写的总结）\n"
            "- 原对话：#5 真实名字，工作文件夹 /Users/private/materials\n"
            "- 原对话完整记录：/Users/private/history\n## 用户说过的话（最近 1 条）\n- 先做中文课件")
    note += "\n\n## 改过的文件（汇总）\n- /Users/private/materials/课程/课堂.html"
    result = lang.relay_reference(note, "/Users/private/materials")
    assert "참고 자료" in result and "先做中文课件" in result
    assert "./课程/课堂.html" in result
    assert "/Users/" not in result and "真实名字" not in result


def test_command_filenames_are_not_a_whole_message(monkeypatch):
    calls = []

    async def cloud(system, payload, **kw):
        text = json.loads(payload)["text"]
        calls.append(text)
        assert "demo.py" not in text and "private" not in text
        return json.dumps({"ko": text.replace("请检查", "확인해 주세요 ").replace("安装好了，接下来呢", "설치했는데 다음은 어떻게 하나요?")})

    monkeypatch.setattr(helpers, "luna_text", cloud)
    assert "다음" in asyncio.run(tr.korean("python 安装好了，接下来呢"))
    assert asyncio.run(tr.korean("请检查demo.py")) == "확인해 주세요 demo.py"
    assert asyncio.run(tr.korean("python private.py --check")) == "python private.py --check"
    assert len(calls) == 2


def test_question_denial_and_missing_marker_block_delivery(tmp_path, monkeypatch, caplog):
    local = fake_server(tmp_path, monkeypatch, ["진행해 주세요."])
    calls = []

    async def wrong(system, payload, **kw):
        calls.append(payload)
        return '{"ko":"지금 바로 작업을 진행해 주세요."}'

    monkeypatch.setattr(helpers, "luna_text", wrong)
    for sentence in ("现在能开始做了吗", "不要改这个文件", "先不要删掉 `private.py`"):
        with pytest.raises(tr.TranslationError, match="未发给 Claude"):
            asyncio.run(tr.korean(sentence))
    assert len(calls) == 6 and len(local) == 1
    assert "private" not in caplog.text + "".join(calls)


def test_native_chinese_stream_and_glosses():
    turn = Turn(started=1)
    draft = tr.Draft(turn)
    for piece in ("# 试课", "\n\n", "本节课讲数据分类。"):
        draft.feed(piece)
        assert turn.partial == draft.raw
    assert not draft.task
    assert not tr.needs_chinese("在韩国任教，教授信息（정보）课程。")
    assert tr.needs_chinese("已完成\n未翻译的词 누락")
    assert not tr.needs_chinese("已更新 Microsoft Office 的课件和 PowerPoint 讲稿")
    assert tr.needs_chinese("已完成\n\nThis is the original paragraph in the document.")


def test_long_complex_reply_batches_protected_paragraphs(monkeypatch):
    calls = []
    async def cloud(system, payload, **kw):
        text = json.loads(payload)["text"]
        calls.append(text)
        assert not any(x in text for x in ["中文课件", "正文字句", "私人文件", "测试数据"])
        return "<zh>" + text.replace("안내", "说明").replace("제목", "标题") + "</zh>"

    monkeypatch.setattr(helpers, "luna_text", cloud)
    raw = "안내\n\n中文课件\n\n| 제목 | 正文字句 |\n|---|---|\n\n[제목](</tmp/私人文件 (1).pdf>)\n\n测试数据\n\n안내"
    assert asyncio.run(tr.chinese(raw)) == raw.replace("안내", "说明").replace("제목", "标题")
    assert len(calls) == 1


def test_model_cannot_silently_remove_table_cells(monkeypatch):
    async def cloud(system, payload, **kw):
        return "<zh>| 标题 |\n|---|</zh>"
    monkeypatch.setattr(helpers, "luna_text", cloud)
    with pytest.raises(tr.TranslationError):
        asyncio.run(tr.chinese("| 제목 | 내용 |\n|---|---|"))


def test_preview_reset_shares_translation_but_does_not_overwrite_new_draft(tmp_path, monkeypatch):
    async def check():
        server = local_mt.LocalMT(tmp_path)
        monkeypatch.setattr(local_mt, "server", server)
        started, release = asyncio.Event(), asyncio.Event()
        calls = []
        async def slow(*args):
            calls.append(1)
            started.set()
            await release.wait()
            return "第一段"
        monkeypatch.setattr(server, "translate", slow)
        turn = Turn(started=1)
        draft = tr.Draft(turn)
        draft.feed("첫 번째 문단\n\n")
        await asyncio.wait_for(started.wait(), 1)
        draft.reset()
        draft.feed("下一条消息")
        release.set()
        assert await tr.chinese("첫 번째 문단") == "第一段"
        assert calls == [1] and turn.partial == "下一条消息"
        assert not server.pending
        await server.close()
        assert not server.memo
    asyncio.run(check())


def test_offline_model_disabled_and_safe_on_start_failure(tmp_path, monkeypatch, caplog):
    async def check():
        engine = local_mt.LocalMT(tmp_path)
        assert not engine.ready
        async def broken():
            raise OSError("private input")
        monkeypatch.setattr(engine, "_start", broken)
        assert await engine.translate("private input", 60, 1) is None
        assert engine.retry_at and not engine.lock.locked()
        assert "private input" not in caplog.text
    asyncio.run(check())
