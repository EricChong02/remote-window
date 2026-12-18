"""Codex 分叉时原对话仍在运行的前置拦截与友好报错测试。"""
import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

from anzhuo.codex import CodexError
from anzhuo.sessions import Session
from anzhuo.web import Web, hash_password


def test_codex_fork_send_blocked_while_source_running(tmp_path):
    async def go():
        src = Session(num=10, name="原对话", cwd=str(tmp_path), engine="codex", status="running")
        fork = Session(
            num=11, name="原对话·分叉", cwd=str(tmp_path), engine="codex",
            fork_from=10, forking=True, rewind_at="10-1",
        )
        sessions = {10: src, 11: fork}
        bridge = SimpleNamespace(
            registry=SimpleNamespace(get=lambda n: sessions.get(n)),
            runner=SimpleNamespace(live={}),
            cfg=SimpleNamespace(folders={}),
        )
        accounts = {"u": {"role": "admin", "hash": hash_password("p", iters=1000)}}
        w = Web("http://x.example", 0, tmp_path, accounts=accounts)
        w.bridge = bridge
        c = TestClient(TestServer(w.app()))
        await c.start_server()
        try:
            await c.post("/_x/login", data={"username": "u", "password": "p"})
            resp = await c.post("/_x/api/send", json={"num": 11, "text": "继续"})
            assert resp.status == 400
            data = await resp.json()
            assert data["ok"] is False
            assert "还在运行中" in data["error"]
            assert "#10" in data["error"]
        finally:
            await c.close()

    asyncio.run(go())


def test_codex_engine_translates_active_writer_error(tmp_path, monkeypatch):
    from anzhuo.engines import codex as codex_engine_mod
    from anzhuo import codex as codex_conn_mod

    class FakeConn:
        def __init__(self, *a, **kw):
            self.model = ""
            self.done = asyncio.Event()
            self.turn_status = ""

        async def start(self):
            pass

        async def fork_thread(self, thread_id, cut_turn):
            raise CodexError(f"thread/fork：thread {thread_id} already has an active writer")

        async def close(self):
            pass

    monkeypatch.setattr(codex_conn_mod, "CodexConn", FakeConn)
    monkeypatch.setattr(codex_conn_mod, "home_for", lambda s: tmp_path)

    s = Session(
        num=11, name="原对话·分叉", cwd=str(tmp_path), engine="codex",
        codex_id="th-1", codex_cut_turn="turn-1", rewind_at="10-1", forking=True,
    )
    turn = SimpleNamespace(
        model="", timeline=[], error="", final_text="", original_text="",
        interrupted=False, checkpoint_before="", checkpoint_after="",
        images=[], files=[], links=[], context_pct=None, context_tokens=None,
    )
    job = SimpleNamespace(
        text="继续", images=[], manage_native_memory=False, personal=False,
        delegation_result=None, delegation_task=None,
        for_engine=lambda: "继续",
    )
    runner = SimpleNamespace(
        live={}, language="zh", extra_instructions="", default_effort="medium",
        registry=SimpleNamespace(path=tmp_path / "sessions.json", save=lambda: None),
        cfg=SimpleNamespace(blocked_prefixes=[], sandbox=True, auto_memory=False),
    )
    eng = codex_engine_mod.CodexEngine()
    asyncio.run(eng.run(runner, s, job, turn))
    assert "原对话还在运行中" in turn.error


def test_gemini_native_fork_send_blocked_while_source_running(tmp_path):
    async def go():
        src = Session(num=10, name="原对话", cwd=str(tmp_path), engine="gemini", acp_id="acp-10", status="running")
        fork = Session(
            num=11, name="原对话·分叉", cwd=str(tmp_path), engine="gemini", acp_id="acp-10",
            fork_from=10, forking=True, rewind_at="10-1",
        )
        sessions = {10: src, 11: fork}
        bridge = SimpleNamespace(
            registry=SimpleNamespace(get=lambda n: sessions.get(n)),
            runner=SimpleNamespace(live={}),
            cfg=SimpleNamespace(folders={}),
        )
        accounts = {"u": {"role": "admin", "hash": hash_password("p", iters=1000)}}
        w = Web("http://x.example", 0, tmp_path, accounts=accounts)
        w.bridge = bridge
        c = TestClient(TestServer(w.app()))
        await c.start_server()
        try:
            await c.post("/_x/login", data={"username": "u", "password": "p"})
            resp = await c.post("/_x/api/send", json={"num": 11, "text": "继续"})
            assert resp.status == 400
            data = await resp.json()
            assert data["ok"] is False and "还在运行中" in data["error"]
        finally:
            await c.close()

    asyncio.run(go())


def test_codex_rewind_to_start_and_inline_edit_assets(tmp_path, monkeypatch):
    """GPT 回退到第一句之前可撤销，发送新句时新开独立线程；前端暴露原地编辑重发与深链路由。"""
    import time
    from pathlib import Path
    from anzhuo import codex as codex_mod, sessions as sessions_mod
    from anzhuo.engines import CODEX, base as engine_base
    from anzhuo.report import Turn

    async def go():
        reg = sessions_mod.Registry(tmp_path / "sessions.json")
        s = reg.add(Session(num=1, name="首句回退", cwd=str(tmp_path), engine="codex", codex_id="old-th"))
        runner = SimpleNamespace(unqueue_last=lambda n: None, busy=lambda n: False, last={}, default_effort="medium", live={}, registry=reg)
        w = Web("http://x", 0, tmp_path)
        w.bridge = SimpleNamespace(registry=reg, runner=runner, outgoing={}, relays=SimpleNamespace(writing={}, targets=lambda _: []))
        w.save_turn(s.label, Turn(started=100, ended=110, request="原首句", final_text="原回答", codex_turn_id="t1"), str(tmp_path), "测试")

        async def req(payload):
            async def read():
                return payload
            return SimpleNamespace(headers={}, match_info={"num": "1"}, json=read)

        r1 = await w._api_rewind(await req({"to": ""}))
        import json as _json
        d1 = _json.loads(r1.text)
        assert d1["ok"] is True and d1["text"] == "原首句" and s.rewind_at == "__start__" and s.codex_id == "old-th"
        # 撤销恢复
        d_undo = _json.loads((await w._api_rewind(await req({"cancel": True}))).text)
        assert d_undo["ok"] is True and s.rewind_at == "" and len(w._records(1)) == 1
        # 再次回退到开头后发送新句 -> open_thread(None, ...)
        assert _json.loads((await w._api_rewind(await req({"to": ""}))).text)["ok"] is True
        opened = []

        class FakeConn:
            def __init__(self, *a, **kw):
                self.done = asyncio.Event()
                self.model = "gpt-6.3-astra"
                self.turn_status = "completed"
            async def start(self): pass
            async def open_thread(self, tid, instructions, model=None):
                opened.append((tid, model))
                return "brand-new-th"
            async def start_turn(self, text, images, effort, model=None):
                self.done.set()
                return "t-new"
            async def close(self): pass

        monkeypatch.setattr(codex_mod, "CodexConn", FakeConn)
        monkeypatch.setattr(engine_base, "blocked", lambda *a: "")
        s.model = "gpt-6.3-astra"
        t = Turn(started=time.time())
        await CODEX.run(runner, s, sessions_mod.Job("修改后的第一句"), t)
        assert opened == [(None, "gpt-6.3-astra")]
        assert s.codex_id == "brand-new-th" and s.rewind_at == "" and not t.is_error

    asyncio.run(go())

    app_dir = Path(__file__).resolve().parents[1] / "src/anzhuo/static/app"
    thread_js = (app_dir / "thread.js").read_text(encoding="utf-8")
    load_js = (app_dir / "thread-load.js").read_text(encoding="utf-8")
    boot_js = (app_dir / "boot.js").read_text(encoding="utf-8")
    assert "function startInlineEdit(" in thread_js and "编辑并重发" in thread_js
    assert "editingInline" in load_js
    assert "location.hash.match(/^#s(\\d+)$/)" in boot_js


def test_codex_fork_thread_walks_ancestors_on_turn_not_found():
    """paginated 分叉线程不含更早轮次时，沿 forkedFromId 回溯到真正拥有该轮次的祖先线程再分叉。"""
    from anzhuo.codex import CodexConn

    calls = []
    parents = {"th-2": "th-1", "th-1": "th-0", "th-0": None}
    turns = {"th-2": {"turn-3"}, "th-1": {"turn-2"}, "th-0": {"turn-1"}}

    async def fake_request(method, params, timeout=120):
        calls.append((method, params))
        if method == "thread/fork":
            tid = params["threadId"]
            if params["lastTurnId"] not in turns.get(tid, set()):
                raise CodexError(f"thread/fork：turn not found: {params['lastTurnId']}")
            return {"thread": {"id": "th-new", "attachedToThreadId": tid}, "model": "gpt-6.3-astra"}
        if method == "thread/read":
            assert params.get("includeTurns") is False
            return {"thread": {"id": params["threadId"], "forkedFromId": parents.get(params["threadId"])}}
        raise AssertionError(f"unexpected {method}")

    c = CodexConn("/work", lambda *a: None)
    c.request = fake_request
    new_id = asyncio.run(c.fork_thread("th-2", "turn-1", instructions="规则", model="gpt-6.3-astra"))
    assert new_id == "th-new" and c.thread_id == "th-new" and c.model == "gpt-6.3-astra"
    assert [(m, p["threadId"]) for m, p in calls] == [
        ("thread/fork", "th-2"),
        ("thread/read", "th-2"),
        ("thread/fork", "th-1"),
        ("thread/read", "th-1"),
        ("thread/fork", "th-0"),
    ]


def test_codex_fork_thread_stops_immediately_on_other_errors_and_handles_missing_or_cyclic():
    """非 turn not found 错误不回溯；整条祖先链都没有（或存在环）时抛出原始错误。"""
    import pytest
    from anzhuo.codex import CodexConn

    # 1. active writer 不应回溯祖先
    calls = []

    async def active_writer_request(method, params, timeout=120):
        calls.append(method)
        raise CodexError("thread/fork：thread th-2 already has an active writer")

    c1 = CodexConn("/work", lambda *a: None)
    c1.request = active_writer_request
    with pytest.raises(CodexError, match="already has an active writer"):
        asyncio.run(c1.fork_thread("th-2", "turn-1"))
    assert calls == ["thread/fork"]

    # 2. 存在环或链尾仍找不到时抛出最初的 turn not found
    cyclic = {"th-2": "th-1", "th-1": "th-2"}

    async def cyclic_request(method, params, timeout=120):
        if method == "thread/fork":
            raise CodexError("thread/fork：turn not found: turn-missing")
        if method == "thread/read":
            return {"thread": {"id": params["threadId"], "forkedFromId": cyclic.get(params["threadId"])}}
        raise AssertionError(f"unexpected {method}")

    c2 = CodexConn("/work", lambda *a: None)
    c2.request = cyclic_request
    with pytest.raises(CodexError, match="turn not found: turn-missing"):
        asyncio.run(c2.fork_thread("th-2", "turn-missing"))


def test_codex_target_walks_ancestors_for_legacy_records(tmp_path, monkeypatch):
    """老记录缺少 codex_turn_id 且会话已经分叉过时，按时间回溯祖先线程定位轮次。"""
    from anzhuo import codex as codex_mod, sessions as sessions_mod
    from anzhuo.report import Turn

    class FakeConn:
        def __init__(self, *a, **kw): pass
        async def start(self): pass
        async def close(self): pass
        async def request(self, method, params):
            assert method == "thread/read" and params["includeTurns"] is True
            if params["threadId"] == "th-child":
                return {"thread": {"id": "th-child", "forkedFromId": "th-root", "turns": [
                    {"id": "turn-later", "startedAt": 300},
                ]}}
            if params["threadId"] == "th-root":
                return {"thread": {"id": "th-root", "forkedFromId": None, "turns": [
                    {"id": "turn-legacy", "startedAt": 101},
                ]}}
            return {"thread": {}}

    monkeypatch.setattr(codex_mod, "CodexConn", FakeConn)
    monkeypatch.setattr(codex_mod, "home_for", lambda s: tmp_path)

    reg = sessions_mod.Registry(tmp_path / "sessions.json")
    s = reg.add(Session(num=1, name="旧对话", cwd=str(tmp_path), engine="codex", codex_id="th-child"))
    w = Web("http://x", 0, tmp_path)
    w.bridge = SimpleNamespace(registry=reg)
    w.save_turn(s.label, Turn(started=100, ended=110, request="旧问", final_text="旧答"), str(tmp_path), "测试")

    found = asyncio.run(w._codex_target(s, "1-100"))
    assert found == "turn-legacy"
