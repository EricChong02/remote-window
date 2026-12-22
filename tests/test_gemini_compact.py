"""Gemini 手动压缩修复、自动压缩双保险阈值与防死循环、警戒线换算测试。"""
import asyncio

from anzhuo.app import Bridge
from anzhuo.config import Config
from anzhuo.sessions import COMPACT, Job, Runner, Session


def _add_session(b: Bridge, cwd: str, name: str, engine: str) -> Session:
    return b.registry.add(Session(num=b.registry.reserve_num(), name=name, cwd=cwd, engine=engine))


class _FakeDT:
    secret = "x"

    def __init__(self):
        self.sent = []

    async def send_markdown(self, uid, title, text):
        self.sent.append((title, text))

    async def send_image(self, uid, path):
        self.sent.append(("图片", str(path)))


def _make_bridge(tmp_path, monkeypatch, **cfg_kw):
    cfg = Config(
        client_id="",
        allowed_user_ids=["me"],
        scratch_root=str(tmp_path / "scratch"),
        auto_route=False,
        **cfg_kw,
    )

    async def no_usage(self, force=False):
        pass

    monkeypatch.setattr(Runner, "refresh_usage", no_usage)
    monkeypatch.setattr(Runner, "refresh_gpt_usage", no_usage)
    monkeypatch.setattr(Runner, "refresh_gemini_usage", no_usage)
    return Bridge(cfg, _FakeDT(), data_dir=tmp_path / "data")


def test_gemini_manual_compact_accepts_acp_id(tmp_path, monkeypatch):
    seen = []

    async def fake_run(self, s, job, turn):
        seen.append((s.num, job.text, job.via))
        if job.text == COMPACT:
            s.context_tokens = 25_000
            s.context_pct = 2.4
            turn.final_text = ""

    monkeypatch.setattr(Runner, "_run", fake_run)
    b = _make_bridge(tmp_path, monkeypatch)

    async def go():
        s = _add_session(b, str(tmp_path), "Gemini 测试", "gemini")
        s.acp_id = "acp-sess-1"
        s.context_tokens = 180_000
        s.context_pct = 17.2
        b.registry.save()

        msg = await b.compact(s.num, via="web")
        assert "开始压缩上下文" in msg
        await asyncio.sleep(0.05)
        assert seen == [(s.num, COMPACT, "web")]
        assert s.context_tokens == 25_000

    asyncio.run(go())


def test_gemini_auto_compact_on_token_threshold_and_floor_guard(tmp_path, monkeypatch):
    seen = []
    compact_calls = 0

    async def fake_run(self, s, job, turn):
        nonlocal compact_calls
        seen.append((job.text, job.via))
        s.acp_id = "acp-sess-2"
        if job.text == COMPACT:
            compact_calls += 1
            # 模拟极端情况：压缩后依然偏高（51万），验证 floor 防死循环
            s.context_tokens = 510_000 if compact_calls == 1 else 40_000
            s.context_pct = 100.0 * s.context_tokens / 1_048_576
            turn.final_text = ""
            return
        if job.text == "第一轮":
            s.context_tokens = 505_000
            s.context_pct = 48.2
            turn.final_text = "第一轮完成"
        elif job.text == "第二轮小幅增长":
            s.context_tokens = 530_000  # 未超过 floor(510k) + 50k，不应再次自动压
            s.context_pct = 50.5
            turn.final_text = "第二轮完成"
        elif job.text == "第三轮明显增长":
            s.context_tokens = 570_000  # 超过 floor(510k) + 50k，应再次自动压
            s.context_pct = 54.4
            turn.final_text = "第三轮完成"

    monkeypatch.setattr(Runner, "_run", fake_run)
    b = _make_bridge(tmp_path, monkeypatch)

    async def go():
        s = _add_session(b, str(tmp_path), "长任务", "gemini")
        b.runner.submit(s, Job(text="第一轮", via="web"))
        await asyncio.sleep(0.08)
        assert seen == [("第一轮", "web"), (COMPACT, "auto")]
        assert b._auto_compact_floor[s.num] == 510_000

        b.runner.submit(s, Job(text="第二轮小幅增长", via="web"))
        await asyncio.sleep(0.08)
        assert seen == [("第一轮", "web"), (COMPACT, "auto"), ("第二轮小幅增长", "web")]

        b.runner.submit(s, Job(text="第三轮明显增长", via="web"))
        await asyncio.sleep(0.08)
        assert seen == [
            ("第一轮", "web"),
            (COMPACT, "auto"),
            ("第二轮小幅增长", "web"),
            ("第三轮明显增长", "web"),
            (COMPACT, "auto"),
        ]
        assert s.context_tokens == 40_000

    asyncio.run(go())


def test_gemini_auto_compact_pct_fallback_and_non_gemini_ignored(tmp_path, monkeypatch):
    seen = []

    async def fake_run(self, s, job, turn):
        seen.append((s.engine, job.text, job.via))
        if s.engine == "gemini":
            s.acp_id = "acp-pct"
            if job.text == COMPACT:
                s.context_tokens = 20_000
                s.context_pct = 10.0
                turn.final_text = ""
            else:
                # 假设小窗口（20万），13万已达 65%，虽未到 30万 token 也应触发
                s.context_tokens = 130_000
                s.context_pct = 65.0
                turn.final_text = "完成"
        else:
            s.codex_id = "codex-1"
            s.context_tokens = 350_000
            s.context_pct = 80.0
            turn.final_text = "完成"

    monkeypatch.setattr(Runner, "_run", fake_run)
    b = _make_bridge(tmp_path, monkeypatch)

    async def go():
        sg = _add_session(b, str(tmp_path), "小窗口Gemini", "gemini")
        b.runner.submit(sg, Job(text="干活", via="web"))
        await asyncio.sleep(0.08)
        assert ("gemini", COMPACT, "auto") in seen

        sc = _add_session(b, str(tmp_path), "GPT对话", "codex")
        b.runner.submit(sc, Job(text="干活", via="web"))
        await asyncio.sleep(0.08)
        assert ("codex", COMPACT, "auto") not in seen

    asyncio.run(go())


def test_acp_compact_ignores_pre_compact_usage_and_clears_stale_context(tmp_path, monkeypatch):
    """Gemini /compact 时忽略总结调用自身汇报的压缩前大 token，并在压缩成功后清空旧上下文计数等下一轮刷新。"""
    from anzhuo import acp as acp_conn
    from anzhuo.engines import acp as acp_engine
    from anzhuo.report import Turn
    from anzhuo.sessions import Registry

    class _FakeConn:
        def __init__(self, engine, cwd, on_update, on_permission, add_dirs=(), **kw):
            self.on_update = on_update
            self.accepting_steer = False
            self.halted = False
            self.steers = []

        async def start(self):
            pass

        def supports_http_mcp(self):
            return False

        def supports_system_prompt(self):
            return True

        async def open_session(self, sid, system_prompt="", mcp_servers=()):
            return sid or "acp-sess-compact"

        def option(self, key):
            if key == "model":
                return {"currentValue": "gemini-4-neon", "options": [{"value": "gemini-4-neon"}]}
            return None

        async def set_option(self, key, value):
            return True

        async def prompt(self, text, images):
            # 模拟 agy acp 在 /compact 写摘要时回报压缩前的 30.7 万 token
            self.on_update({"sessionUpdate": "usage_update", "used": 307_335, "size": 1_048_576})
            return "end_turn"

        async def close(self):
            pass

    monkeypatch.setattr(acp_conn, "AcpConn", _FakeConn)
    monkeypatch.setattr(acp_conn, "remember", lambda *a, **kw: None)

    reg = Registry(tmp_path / "sessions.json")
    s = reg.add(Session(num=1, name="测试", cwd=str(tmp_path), engine="gemini", acp_id="acp-sess-compact",
                        context_pct=29.0, context_tokens=302_227))

    async def noop(*a, **kw):
        pass

    runner = Runner(reg, on_done=noop)
    eng = acp_engine.AcpEngine("gemini")
    turn = Turn(request="压缩上下文", started=100.0, via="auto")
    asyncio.run(eng.run(runner, s, Job(text=COMPACT, via="auto"), turn))

    assert s.context_pct is None
    assert s.context_tokens is None
    assert turn.context_pct is None


def test_codex_history_skips_in_memory_compact_turn(tmp_path, monkeypatch):
    """自动或手动压缩未落盘时，不应从 runner.last 拼出一条“/compact +（没有回复）”气泡。"""
    from anzhuo.report import Turn

    b = _make_bridge(tmp_path, monkeypatch)
    s = _add_session(b, str(tmp_path), "Gemini 测试", "gemini")
    s.acp_id = "acp-hist-1"
    b.registry.save()

    lt = Turn(request="压缩上下文", started=1000.0, ended=1038.0, via="auto",
              timeline=[{"t": 1000.0, "kind": "you", "text": "/compact"}], final_text="")
    b.runner.last[s.num] = lt

    items = b.web._codex_history(s.num)
    assert items == []


def test_gemini_context_warn_matches_500k_threshold(tmp_path, monkeypatch):
    """1M 窗口按 50 万自动压缩时，标黄警戒线约 43%（约 45 万 token），避免 23% 过早标黄。"""
    b = _make_bridge(tmp_path, monkeypatch)
    s = _add_session(b, str(tmp_path), "Gemini 警戒线", "gemini")
    s.acp_id = "acp-warn-1"
    s.context_tokens = 240_000
    s.context_pct = 100.0 * 240_000 / 1_048_576
    b.registry.save()

    async def go():
        req = type("Req", (), {"match_info": {"num": str(s.num)}, "get": lambda self, k, d=None: "admin" if k == "owner" else d, "query": {}})()
        resp = await b.web._api_thread(req)
        import json
        data = json.loads(resp.text)
        assert data["usage"]["auto_compact_tokens"] == 500_000
        assert data["usage"]["context_warn"] == 43
        assert data["usage"]["context"] == 23 < data["usage"]["context_warn"]

    asyncio.run(go())
