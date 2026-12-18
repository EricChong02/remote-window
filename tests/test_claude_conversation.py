"""手动 Claude 会话的翻译、插话和回退边界。"""
import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from anzhuo import claude_translate as tr, engines, helpers, thread
from anzhuo.app import Bridge
from anzhuo.config import Config
from anzhuo.dingtalk import Incoming
from anzhuo.report import Turn
from anzhuo.sessions import Job, Registry, Runner, Session
from anzhuo.web import Web
from anzhuo.web.threads import _zh_key


def test_translate_after_indented_fences_and_slashes(tmp_path, monkeypatch):
    calls = []

    async def luna(system, text, **kwargs):
        masked = json.loads(text)["text"]
        assert "식별자" not in masked
        calls.append(masked)
        result = masked.replace("시작", "开始").replace("교사/학생", "教师/学生").replace("완료", "完成")
        return f"<zh>{result}</zh>"

    monkeypatch.setattr(helpers, "luna_text", luna)
    block = "   ```js\n   const 식별자 = true\n   ```  "
    raw = f"시작\n{block}\n교사/학생\n  ~~~\n  식별자\n  ~~~\n완료"
    bad = raw.replace("시작", "开始")
    w = Web("http://example.test", 0, tmp_path)
    w._zh[_zh_key(raw, True)] = bad
    assert tr.untranslated(bad)
    answer = asyncio.run(w.claude_chinese(raw))
    assert not tr.untranslated(answer)
    assert block in answer and "教师/学生" in answer and answer.endswith("完成")
    assert len(calls) == 1
    long_block = "    ````\n" + "식별자\n\n" * 1000 + "    ```\n    ````"
    assert asyncio.run(tr.chinese("시작\n\n" + long_block + "\n\n완료")) == "开始\n\n" + long_block + "\n\n完成"


def test_partial_korean_in_prose_is_not_success(monkeypatch):
    calls = []

    async def luna(system, text, **kwargs):
        calls.append(text)
        return "<zh>开始\n완료</zh>" if len(calls) == 1 else "<zh>完成</zh>"

    monkeypatch.setattr(helpers, "luna_text", luna)
    assert asyncio.run(tr.chinese("시작\n완료")) == "开始\n完成"
    assert [json.loads(c)["text"] for c in calls] == ["시작\n완료", "완료"]


def test_korean_terms_require_chinese_in_same_cell(monkeypatch):
    good = "“弱化”（약화）和‘강화’是反义词。"
    assert not tr.untranslated(good)
    assert tr.untranslated("| 中文 | ‘강화’ |")
    assert tr.untranslated("中文说明（아직번역하지않았습니다）")
    assert tr.untranslated("中文说明 중간에 누락")
    calls = []

    async def luna(system, text, **kwargs):
        body = json.loads(text)["text"]
        calls.append(body)
        assert "secret.py" not in body
        return "<zh>" + body.replace("설명", good).replace("완료", "完成" if len(calls) > 1 else "완료") + "</zh>"

    monkeypatch.setattr(helpers, "luna_text", luna)
    assert asyncio.run(tr.chinese("설명\n| 완료 | `secret.py` |\n설명\n완료")) == good + "\n| 完成 | `secret.py` |\n" + good + "\n完成"
    assert len(calls) == 2 and "설명" not in calls[1]


def test_interleaved_reply_with_own_markdown_rules():
    sep = "\n\n---\n\n"
    first, last = "소개" + sep + "시작", "진행" + sep + "완료"
    items = [{"who": "claude", "text": first, "ts": 1}, {"who": "you", "text": "补充", "ts": 2},
             {"who": "claude", "text": last, "ts": 3}]
    rec = {"id": "2-1", "started": 1, "ended": 4, "translated": "GPT Luna",
           "original_text": first + sep + last, "final_text": sep.join(["介绍", "开始", "进行", "完成"])}
    thread.attach_records(items, [rec], claude=True)
    assert [i["text"] for i in items] == ["介绍" + sep + "开始", "补充", "进行" + sep + "完成"]
    assert [items[i]["claude_source"] for i in (0, 2)] == [first, last]


def test_stop_prevents_waiting_injection_or_queue_from_restarting(tmp_path, monkeypatch):
    async def run():
        reg = Registry(tmp_path / "sessions.json")
        s = reg.add(Session(num=1, name="test", cwd=str(tmp_path), engine="claude", model="sonnet"))
        runner = Runner(reg, None)
        monkeypatch.setattr(runner, "_ensure_worker", lambda n: None)
        t = runner.turns[1] = Turn(started=1, via="web", claude_choice=runner.claude_choice(s))
        assert runner.submit(s, Job(text="补充", ko="추가", via="web")) == -1
        s.model = engines.MODELS["opus"]
        assert runner.submit(s, Job(text="排队", ko="대기", via="web")) == 1
        assert runner.unqueue_last(1).text == "排队"
        assert runner.submit(s, Job(text="排队二", ko="대기", via="web")) == 1
        assert await runner.stop(1)
        await asyncio.gather(*runner.tasks)
        assert t.interrupted and not runner.queued(1)
        assert not runner.live
    asyncio.run(run())


def test_stop_discards_still_translating_message(tmp_path, monkeypatch):
    async def run():
        b = Bridge(Config(scratch_root=str(tmp_path), claude_translate_ko=True), NS(), tmp_path / "data")
        s = b.registry.add(Session(num=1, name="test", cwd=str(tmp_path), engine="claude"))
        started, resume = asyncio.Event(), asyncio.Event()

        async def waiting(text):
            started.set()
            await resume.wait()
            return "추가"

        monkeypatch.setattr(tr, "korean", waiting)
        monkeypatch.setattr(b.runner, "submit", lambda *a: pytest.fail("停止后不应重发"))
        inc = Incoming(sender_id="x", sender_nick="", conversation_type="1", kind="text", via="web")
        pending = asyncio.create_task(b.submit(s, "补充", inc))
        await asyncio.wait_for(started.wait(), 1)
        result = await b.web._api_stop(NS(match_info={"num": 1}, headers={}))
        assert json.loads(result.text)["stopped"]
        resume.set()
        with pytest.raises(tr.TranslationError, match="已取消发送"):
            await pending
    asyncio.run(run())


def test_rewind_chinese_input_and_fork(tmp_path, monkeypatch):
    async def run():
        b = Bridge(Config(scratch_root=str(tmp_path), claude_translate_ko=True), NS(), tmp_path / "data")
        s = b.registry.add(Session(num=b.registry.reserve_num(), name="test", cwd=str(tmp_path),
                                   engine="claude", claude_id="original"))
        monkeypatch.setattr(thread, "archived", lambda _: False)
        monkeypatch.setattr(thread, "full_messages", lambda *args: [])
        monkeypatch.setattr(thread, "history", lambda *a, **k: [
            {"who": "you", "text": "시작", "uuid": "u1"},
            {"who": "claude", "text": "완료", "end": "r1"},
            {"who": "you", "text": "다음", "uuid": "u2"}])
        monkeypatch.setattr(b.web, "_records", lambda num: [{"claude_originals": [
            (tr.digest("시작"), "开始"), (tr.digest("다음"), "下一句")]}])

        def request(**data):
            return NS(match_info={"num": s.num}, headers={}, json=lambda: asyncio.sleep(0, result=data))

        for to, value in [("", "开始"), ("r1", "下一句")]:
            res = await b.web._api_rewind(request(to=to))
            assert json.loads(res.text)["text"] == value
            assert s.rewind_at == (to or "__start__")
            await b.web._api_rewind(request(cancel=True))
            assert s.claude_id == "original" and not s.rewind_at
        res = await b.web._api_fork(request(to="r1"))
        child = b.registry.get(json.loads(res.text)["num"])
        assert child.fork_from == s.num and child.rewind_at == "r1" and child.forking
        assert child.claude_id == "original" and not s.rewind_at

    asyncio.run(run())


def test_switch_before_steer_runs_and_stop_during_live(tmp_path, monkeypatch):
    async def run():
        reg = Registry(tmp_path / "sessions.json")
        s = reg.add(Session(num=1, name="test", cwd=str(tmp_path), engine="claude"))
        runner = Runner(reg, None)
        monkeypatch.setattr(runner, "_ensure_worker", lambda num: None)
        stopped = asyncio.Event()
        runner.live[1] = NS(interrupt=lambda: asyncio.sleep(0, result=stopped.set()))
        turn = runner.turns[1] = Turn(started=1, via="web", claude_choice=runner.claude_choice(s))
        job = Job(text="补充", ko="추가", via="web")
        assert runner.submit(s, job) == -1
        turn.accepting = False
        await asyncio.gather(*runner.tasks)
        assert runner.queued(1) == [job]
        assert await runner.stop(1)
        assert turn.interrupted and stopped.is_set() and not runner.queued(1)
    asyncio.run(run())


def test_chinese_multiline_quotes_and_windows_path(monkeypatch):
    calls = []

    async def luna(system, text, **kwargs):
        assert kwargs["purpose"] == "claude_chinese"
        body = json.loads(text)["text"]
        calls.append(body)
        assert "EXAM" not in body and "run.cmd" not in body and "</zh>" not in body
        return '<zh>' + body.replace("완료", "完成").replace("없음", "没有") + '</zh>'

    monkeypatch.setattr(helpers, "luna_text", luna)
    suffix = '\n`E:\\EXAM`\n```\nrun.cmd\n```\n</zh>'
    raw = '## 완료\n\n**"없음"**' + suffix
    assert asyncio.run(tr.chinese(raw)) == '## 完成\n\n**"没有"**' + suffix
    assert len(calls) == 1


@pytest.mark.parametrize("broken", ["<zh>已完成", "<zh>完成</zh>说明", "<zh>已完成</zh><zh>其他</zh>"])
def test_chinese_rejects_incomplete_or_extra_content(monkeypatch, broken):
    async def luna(*args, **kwargs):
        return broken

    monkeypatch.setattr(helpers, "luna_text", luna)
    with pytest.raises(tr.TranslationError):
        asyncio.run(tr.chinese("완료"))


def test_long_answer_uses_small_paragraph_batches(monkeypatch):
    calls = []

    async def luna(system, text, **kwargs):
        body = json.loads(text)["text"]
        calls.append(body)
        return "<zh>" + body.replace("완료", "完成") + "</zh>"

    monkeypatch.setattr(helpers, "luna_text", luna)
    raw = ("완료" * 360 + "\n\n") * 6
    assert asyncio.run(tr.chinese(raw)) == raw.replace("완료", "完成")
    assert len(calls) == 3
