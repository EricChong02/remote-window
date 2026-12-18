"""Claude 只接受手动消息，历史归档仍可接力。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace as NS

import pytest
from aiohttp.test_utils import TestClient, TestServer

from anzhuo import collaboration, engines, memory_tool, split
from anzhuo.config import Config
from anzhuo.relay import Relays
from anzhuo.report import Turn
from anzhuo.sessions import Job, Registry, Session
from anzhuo.web import Web
from anzhuo.web.common import hash_password, model_options


def test_claude_manual_menu_only():
    assert engines.CLAUDE.available()
    assert engines.CLAUDE.history == "transcript"
    assert engines.CLAUDE in engines.known()
    assert set(engines.MODELS) <= dict(model_options()).keys()
    assert not set(engines.MODELS).intersection(dict(split.picks()))
    for via in ("auto", "schedule", "extension"):
        with pytest.raises(RuntimeError, match="手动"):
            asyncio.run(engines.CLAUDE.run(NS(), Session(num=1, name="old", cwd="/tmp", engine="claude"),
                                           Job(text="hi", via=via), Turn(started=1)))


def test_local_tool_decorator_works_for_codex_memory_and_collaboration(tmp_path):
    s = Session(num=1, name="gpt", cwd=str(tmp_path), engine="codex")
    t = Turn(started=1, accepting=True)
    j = Job(text="回忆一下", personal=True, memory_search_enabled=True, via="web")

    async def fake_recall(_s, q):
        return f"命中：{q}"

    runner = NS(recall_memory=fake_recall, registry=NS(path=tmp_path / "sessions.json"), image_tasks={})
    rec = memory_tool.recall_tool(runner, s, t, j)
    assert rec is not None
    assert rec.name == memory_tool.NAME and isinstance(rec.input_schema, dict)
    out = asyncio.run(rec.handler({"query": "测试"}))
    assert not out["isError"] and "命中：测试" in out["content"][0]["text"]

    ctools = collaboration.tools(runner, s, t)
    assert {x.name for x in ctools} == {"delegate_simple", "review_delegation"}
    assert all(callable(x.handler) and isinstance(x.input_schema, dict) for x in ctools)


def test_legacy_claude_session_loads_readonly_from_turns_and_can_relay(tmp_path, monkeypatch):
    # 模拟早期 sessions.json 里省略 engine 的历史 Claude 对话
    (tmp_path / "sessions.json").write_text(json.dumps({
        "sessions": {"1": {"num": 1, "name": "旧 Claude 对话", "cwd": str(tmp_path), "claude_id": "old-cid-1"}},
        "current": 1,
        "next_num": 2,
    }), encoding="utf-8")
    turns_dir = tmp_path / "turns"
    turns_dir.mkdir()
    (turns_dir / "1-1000.json").write_text(json.dumps({
        "id": "1-1000", "request": "帮我看看这段代码", "started": 1000, "ended": 1005,
        "model": "claude-opus-5-5", "final_text": "已经看完了，这是结论。",
        "timeline": [{"kind": "you", "text": "帮我看看这段代码", "t": 1000}],
    }), encoding="utf-8")

    reg = Registry(tmp_path / "sessions.json")
    s1 = reg.get(1)
    assert s1 is not None and s1.engine == "claude"
    assert Session(num=2, name="新对话", cwd=str(tmp_path)).engine == "codex"

    monkeypatch.setattr(type(engines.CODEX), "available", lambda self: True)
    monkeypatch.setattr(engines.get("gemini"), "available", lambda: True)

    b = NS(
        cfg=Config(folders={}, scratch_root=str(tmp_path / "s")),
        registry=reg,
        runner=NS(turns={}, limits={}, limits_gpt={}, limits_gemini={}, default_effort="medium",
                  busy=lambda n: False, compacting=lambda n: "", queued=lambda n: [], last={}),
        outgoing={},
        quota_levels={},
        events=NS(on=lambda *a, **k: None, emit=lambda *a, **k: asyncio.sleep(0)),
        record=lambda *a, **k: None,
        user_id="me",
    )
    b.relays = Relays(b)
    targets = [t["to"] for t in b.relays.targets(s1)]
    assert targets == ["gpt", "gemini", "sonnet", "opus", "fable"]

    async def go():
        w = Web("http://x.example", 0, tmp_path, user="u", pw_hash=hash_password("p", iters=1000))
        w.bridge = b
        b.web = w
        c = TestClient(TestServer(w.app()))
        await c.start_server()
        try:
            await c.post("/_x/login", data={"username": "u", "password": "p"})
            th = await (await c.get("/_x/api/thread/1")).json()
            assert th["readonly"] is True
            assert any(it["text"] == "已经看完了，这是结论。" for it in th["items"])
            assert [t["to"] for t in th["relay_targets"]] == ["gpt", "gemini", "sonnet", "opus", "fable"]

            resp = await c.post("/_x/api/send", json={"num": 1, "text": "继续"})
            assert resp.status == 400
            body = await resp.json()
            assert body["ok"] is False and "归档" in body["error"]
        finally:
            await c.close()

    asyncio.run(go())


def test_split_normalizes_legacy_claude_config():
    norm = split.normalize({
        "design": {"use": "opus", "backup": "sonnet"},
        "dev": {"use": "sonnet", "backup": "fable"},
        "work": {"use": "gpt"},
        "simple": {"use": "deepseek", "model": "deepseek-flash"},
    })
    assert norm["design"]["use"] == "gemini" and norm["design"]["backup"] == ""
    assert norm["dev"]["use"] == "gemini" and norm["dev"]["backup"] == ""
    assert norm["work"]["use"] == "gpt"
    assert norm["simple"]["use"] == "gpt" and norm["simple"]["model"] == ""


def test_translate_both_directions_preserve_protected_content(monkeypatch):
    from anzhuo import claude_translate as tr, helpers

    async def luna(system, text, *, purpose, **kw):
        body = json.loads(text)["text"]
        assert "test.py" not in body and "私有" not in body
        if purpose == "claude_korean":
            return json.dumps({"ko": body.replace("请检查", "확인해 주세요")})
        return "<zh>" + body.replace("완료", "已完成") + "</zh>"

    monkeypatch.setattr(helpers, "luna_text", luna)
    tail = " `test.py`\n\n（附件已存到：/私有/test.py）"
    assert asyncio.run(tr.korean("请检查" + tail)) == "확인해 주세요" + tail
    assert asyncio.run(tr.chinese("완료\n\n```py\nprint('私有')\n```")) == "已完成\n\n```py\nprint('私有')\n```"

    async def bad(*a, **kw):
        return '{"ko":"누락"}'
    monkeypatch.setattr(helpers, "luna_text", bad)
    with pytest.raises(tr.TranslationError):
        asyncio.run(tr.korean("请检查 `test.py`"))


def test_manual_send_and_follow_up(tmp_path, monkeypatch):
    from anzhuo import helpers, thread
    from anzhuo.app import Bridge
    from anzhuo.dingtalk import Incoming
    from anzhuo.engines.claude import ClaudeEngine
    from anzhuo import claude_translate as tr

    async def run():
        bridge = Bridge(Config(scratch_root=str(tmp_path), claude_translate_ko=True), NS(), tmp_path / "data")
        inc = Incoming(sender_id="self", sender_nick="", conversation_type="1", kind="text", text="", via="web")
        calls, jobs = [], []
        async def luna(system, text, **kw):
            calls.append((kw["purpose"], json.loads(text)["text"]))
            return json.dumps({"ko": "계속"}) if kw["purpose"] == "claude_korean" else "<zh>已完成</zh>"
        monkeypatch.setattr(helpers, "luna_text", luna)
        monkeypatch.setattr(bridge.runner, "submit", lambda s, job: jobs.append(job) or 0)
        bridge.web.base = "http://example.test"
        await bridge.start_session(1, tmp_path, [], "继续", inc, model=engines.MODELS["sonnet"])
        s = bridge.registry.get(1)
        assert s.engine == "claude" and s.model == engines.MODELS["sonnet"]
        await bridge.submit(s, "接着做", inc)
        await bridge.submit(Session(num=2, name="gpt", cwd=str(tmp_path)), "不要翻译", inc)
        assert [j.ko for j in jobs] == ["계속 진행해 주세요.", "계속 진행해 주세요.", None]
        assert calls == []
        t = Turn(started=1, ended=5, via="web", final_text="완료")
        for j in jobs[:2]:
            msg = await anext(ClaudeEngine.prompt(j, t))
            assert msg["message"]["content"][-1]["text"] == "계속 진행해 주세요."
        items = [{"who": "you", "text": "계속 진행해 주세요."} for _ in range(2)]
        tr.restore(items, t.claude_originals)
        assert [it["text"] for it in items] == ["继续", "接着做"]
        bridge.web.base = ""
        monkeypatch.setattr(bridge.dcards, "deliver", lambda *a: asyncio.sleep(0))
        monkeypatch.setattr(bridge.memory_turns, "completed", lambda *a: asyncio.sleep(0))
        await bridge._turn_done(s, t)
        assert t.final_text == "已完成" and t.original_text == "완료"
        assert calls[-1] == ("claude_chinese", "완료")
        rec = dict(id="1-1", started=1, ended=5, final_text=t.final_text, translated=t.translated,
                   original_text=t.original_text, claude_originals=t.claude_originals)
        out = thread.attach_records([dict(who="claude", text="완료", ts=4)], [rec], claude=True)[0]
        assert out["text"] == "已完成" and out["claude_source"] == "완료"
        with pytest.raises(ValueError, match="手动"):
            bridge.jobs.create({"model": "auto", "target": 1})
        with pytest.raises(ValueError, match="手动"):
            await bridge.jobs.dispatch({"model": "opus"})
        with pytest.raises(ValueError, match="手动"):
            await bridge.jobs.dispatch({"model": "auto", "target": 1})
        await bridge.quota.hit_limit(s, 2)
        bridge.quota.resume_waiting()
        await bridge.quota.auto_resume(1, 2)
        assert not s.auto_resume and len(jobs) == 3
        inc.local_images = [str(tmp_path / "only.png")]
        await bridge.start_session(3, tmp_path, [], "", inc, model="sonnet")
        assert jobs[-1].images == [tmp_path / "only.png"] and not jobs[-1].text
    asyncio.run(run())


def test_usage_only_after_real_claude_messages(tmp_path, monkeypatch):
    from anzhuo import sessions
    from anzhuo.sessions import Runner
    async def run():
        reg = Registry(tmp_path / "sessions.json")
        s = reg.add(Session(num=1, name="c", engine="claude", cwd=str(tmp_path)))
        checks, answers = [], []
        wait = asyncio.Event()
        async def query():
            checks.append(1)
            await wait.wait()
            return {"seven_day": (.42, None)} if len(checks) == 1 else {}
        async def work(s, job, turn):
            turn.final_text = "完成"
        async def done(s, turn):
            answers.append(turn.final_text)
        r = Runner(reg, done)
        monkeypatch.setattr(sessions, "claude_usage", query)
        monkeypatch.setattr(r, "_run", work)
        await engines.CLAUDE.refresh_quota(r, force=True)
        assert not checks
        for i in range(2):
            r.submit(s, Job(text="继续", via="web", ko="계속"))
            await asyncio.wait_for(r.workers[s.num], 1)
        assert len(answers) == 2 and len(checks) == 1
        wait.set()
        await r._claude_check
        assert r.limits["seven_day"][0] == .42
        r.submit(s, Job(text="新消息", via="web", ko="새 메시지"))
        await r.workers[s.num]
        await r._claude_check
        assert len(checks) == 2 and r.claude_check_failed and r.limits["seven_day"][0] == .42
    asyncio.run(run())


def test_claude_receives_only_the_translation(tmp_path, monkeypatch):
    from anzhuo.engines import claude
    from anzhuo.sessions import Runner
    from anzhuo.claude_translate import TranslationError

    class Client:
        def __init__(self, options):
            assert options.system_prompt == {"type": "preset", "preset": "claude_code"}
            assert not options.mcp_servers and options.strict_mcp_config
            assert options.setting_sources == []
            assert options.env["CLAUDE_CODE_DISABLE_AUTO_MEMORY"] == "1"
            assert "CronCreate" in options.disallowed_tools

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def query(self, prompt):
            msg = await anext(prompt)
            assert msg["message"] == {"role": "user", "content": [{"type": "text", "text": "안녕하세요"}]}

        async def receive_messages(self):
            for event in ():
                yield event

        async def get_context_usage(self):
            return {"percentage": 0}

    async def run():
        monkeypatch.setattr(claude, "ClaudeSDKClient", Client)
        r = Runner(Registry(tmp_path / "sessions.json"), None, cfg=NS(default_effort="medium", language="English", extra_instructions="附加条件"))
        r.role = lambda s: {"append": "角色设定"}
        s = Session(num=1, name="测试", engine="claude", cwd=str(tmp_path))
        j = Job(text="你好", ko="안녕하세요", via="web", memory_reference="隐私资料")
        await engines.CLAUDE.run(r, s, j, Turn(started=1))
        with pytest.raises(TranslationError):
            await anext(claude.ClaudeEngine.prompt(Job(text="未翻译", via="web")))
        monkeypatch.setattr(r, "_ensure_worker", lambda n: None)
        r.submit(s, j)
        r.submit(s, Job(text="撤回", ko="취소", via="web"))
        assert r.unqueue_last(s.num).ko == "취소"
        assert r.queued(s.num)[0].ko == "안녕하세요"
    asyncio.run(run())


def test_reply_quota_skips_second_query(tmp_path, monkeypatch):
    from anzhuo import sessions

    async def run():
        r = sessions.Runner(Registry(tmp_path / "sessions.json"), None)
        async def unexpected():
            pytest.fail("回复已有额度，不应再查")
        monkeypatch.setattr(sessions, "claude_usage", unexpected)
        got = {"five_hour": (.1, None), "seven_day": (.2, None)}
        r.check_claude_after_message(got)
        await r._claude_check
        assert r.limits == got and r.claude_checked_at > 0
    asyncio.run(run())


def test_three_manual_tiers_and_legacy_selection(tmp_path):
    from anzhuo.web.quick import _resolve_quick_model
    from anzhuo.web.actions import ActionsMixin
    from anzhuo.intent import inline_overrides
    from aiohttp import web
    assert list(engines.MODELS) == ["sonnet", "opus", "fable"]
    for key, model in engines.MODELS.items():
        assert _resolve_quick_model(key)[0] == model == inline_overrides("用" + key)[0]
        assert ActionsMixin._model_effort({"model": key, "effort": "persistent"}) == (model, "max")
    assert inline_overrides("用 Haiku")[0] is None
    assert ActionsMixin._retired_claude({"model": "haiku"})
    with pytest.raises(web.HTTPBadRequest):
        _resolve_quick_model("haiku")
    s = Session(num=3, name="上轮", engine="claude", cwd=str(tmp_path), model="claude-haiku-5-5")
    assert s.model == engines.MODELS["sonnet"]


def test_change_during_answer_queues_separately(tmp_path, monkeypatch):
    from anzhuo.sessions import Runner
    r = Runner(Registry(tmp_path / "sessions.json"), None)
    monkeypatch.setattr(r, "_ensure_worker", lambda n: None)
    s = Session(num=3, name="测试", engine="claude", cwd=str(tmp_path), model="sonnet", effort="medium")
    r.turns[3] = Turn(started=1, via="web", claude_choice=r.claude_choice(s))
    s.model = engines.MODELS["opus"]
    assert r.submit(s, Job(text="新话", via="web", ko="새 메시지")) == 1
    s.model = engines.MODELS["sonnet"]
    assert r.submit(s, Job(text="继续", via="web", ko="계속")) == 2
    assert [j.claude_choice[0] for j in r.queued(3)] == [engines.MODELS["opus"], engines.MODELS["sonnet"]]
    assert not r.turns[3].injected


def test_model_specific_quota_does_not_block_other_tiers(tmp_path):
    from anzhuo import quota, sessions
    import time
    b = NS(registry=Registry(tmp_path / "sessions.json"), runner=NS(limits={}), events=NS(on=lambda *a, **kw: None),
           quota_levels={}, cfg=Config())
    r = Relays(b)
    b.runner.limits = sessions.parse_usage("Current week (all models): 20% used\nCurrent week (Fable): 100% used")
    assert r._claude_level("fable") == "撞线"
    assert r._claude_level("sonnet") == r._claude_level("opus") == "充足"
    old = time.strftime("%m月%d日 %H:%M", time.localtime(time.time() - 3600))
    assert not quota.unexpired({"seven_day": (1.0, old)})
    b.runner.limits = {"five_hour": (1.0, None)}
    assert all(r._claude_level(name) == "撞线" for name in engines.MODELS)


def test_quota_cache_excludes_expired_and_unknown_windows(tmp_path):
    import time
    from anzhuo.sessions import Runner
    registry = Registry(tmp_path / "sessions.json")
    r = Runner(registry, None)
    now = time.time()
    r.claude_checked_at = now
    r.limits = {"five_hour": (.8, time.strftime("%m月%d日 %H:%M", time.localtime(now - 60))),
                "seven_day": (.3, time.strftime("%m月%d日 %H:%M", time.localtime(now + 7200))),
                "seven_day_fable": (.6, None)}
    r._save_claude_quota()
    restored = Runner(registry, None)
    assert restored.limits == {"seven_day": r.limits["seven_day"]}
    assert restored.claude_checked_at == now
    assert restored._claude_check is None


def test_claude_progress_and_final_share_translation(tmp_path, monkeypatch):
    import time
    from anzhuo import claude_translate as tr
    from anzhuo.app import Bridge

    async def run():
        b = Bridge(Config(scratch_root=str(tmp_path), claude_translate_ko=True), NS(), tmp_path / "data")
        w = b.web
        w.base = "http://example.test"
        s = b.registry.add(Session(num=1, name="测试", engine="claude", cwd=str(tmp_path)))
        w.watch[1] = time.time()
        monkeypatch.setattr(b.memory_turns, "completed", lambda *args: asyncio.sleep(0))
        source = "완료 `a.pdf`"
        result = "已完成 `a.pdf`"
        calls = []
        started, release = asyncio.Event(), asyncio.Event()

        async def luna(text):
            calls.append(text)
            started.set()
            await release.wait()
            return result

        monkeypatch.setattr(tr, "chinese", luna)
        assert w._zh_proc({"text": source}, claude=True)["wait"]
        await asyncio.wait_for(started.wait(), 1)
        other = asyncio.create_task(w.claude_chinese(source))
        await asyncio.sleep(0)
        other.cancel()
        with pytest.raises(asyncio.CancelledError):
            await other
        t = Turn(started=time.time()-2, ended=time.time(), final_text=source, via="web")
        done = asyncio.create_task(b._turn_done(s, t))
        await asyncio.sleep(0)
        release.set()
        await done
        assert t.final_text == result and t.translated == "GPT Luna"
        assert w._zh_or_later(source, claude=True) == result
        assert await w.claude_chinese(source) == result
        assert calls == [source] and not w._claude_zh_tasks
        item = w._read_history(s)[-1]
        assert item["text"] == result and item["claude_source"] == source
        failed = Turn(started=time.time()+1, ended=time.time()+2, original_text=source,
                      final_text=source, translated="failed", via="web")
        w.save_turn(s.label, failed, s.cwd, "回复")
        assert w._records(1)[-1]["translated"] == "GPT Luna"
        assert w._records(1)[-1]["final_text"] == result

    asyncio.run(run())


def test_claude_translation_retries_only_failed_chunk(monkeypatch, caplog):
    from anzhuo import claude_translate as tr, helpers
    calls = []

    async def luna(system, text, *, purpose, **kw):
        assert purpose == "claude_chinese"
        body = json.loads(text)["text"]
        calls.append(body)
        if len(calls) == 2:
            return '<zh>丢失标记</zh>'
        return "<zh>" + body.replace("완료", "完成").replace("비공개", "保密") + "</zh>"

    monkeypatch.setattr(helpers, "luna_text", luna)
    raw = "완료" * 2248 + "\n\n비공개 `私人文件.pdf` 864 KB"
    assert asyncio.run(tr.chinese(raw)) == "完成" * 2248 + "\n\n保密 `私人文件.pdf` 864 KB"
    assert len(calls) == 3 and all("완료" not in x for x in calls[1:])
    assert "stage=placeholders" in caplog.text
    assert "私人文件" not in caplog.text and "비공개" not in caplog.text


def test_claude_bad_translation_stops_after_retry(tmp_path, monkeypatch):
    from anzhuo import claude_translate as tr, helpers
    calls = []

    async def bad(*args, **kwargs):
        calls.append(kwargs["purpose"])
        return "not json"

    monkeypatch.setattr(helpers, "luna_text", bad)
    w = Web("http://example.test", 0, tmp_path)
    with pytest.raises(tr.TranslationError):
        asyncio.run(w.claude_chinese("안녕"))
    assert calls == ["claude_chinese"] * 2
    assert not w._zh and not w._claude_zh_tasks
