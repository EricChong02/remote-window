"""验证 claude_enabled=False 时，远窗所有入口和调度都彻底屏蔽 Claude，历史 Claude 对话保留只读且可换家接力。"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace as NS

import pytest
from aiohttp.test_utils import TestClient, TestServer

from anzhuo import engines, split
from anzhuo.config import Config
from anzhuo.relay import Relays
from anzhuo.sessions import Registry, Session
from anzhuo.web import Web
from anzhuo.web.common import hash_password, model_options


def test_claude_disabled_catalog_and_split():
    opts = dict(model_options(claude_enabled=False))
    assert not set(engines.MODELS).intersection(opts)
    assert "gpt" in opts

    cfg = Config(claude_enabled=False)
    assert split.usable("sonnet", [], cfg=cfg) == "Claude 已下线"
    assert split.usable("claude", [], cfg=cfg) == "Claude 已下线"


def test_claude_disabled_web_and_quick_boundaries(tmp_path, monkeypatch):
    reg = Registry(tmp_path / "sessions.json")
    s_claude = reg.add(Session(num=1, name="旧 Claude", cwd=str(tmp_path), engine="claude", claude_id="cid-1"))
    reg.add(Session(num=2, name="GPT 对话", cwd=str(tmp_path), engine="codex", codex_id="tid-2"))

    monkeypatch.setattr(type(engines.CODEX), "available", lambda self: True)
    monkeypatch.setattr(engines.get("gemini"), "available", lambda: True)

    b = NS(
        cfg=Config(claude_enabled=False, folders={}, scratch_root=str(tmp_path / "s")),
        registry=reg,
        runner=NS(
            turns={},
            limits={"five_hour": (0.4, "12:00"), "seven_day": (0.5, "周一 08:00")},
            limits_gpt={"seven_day": (0.2, "周二 08:00")},
            limits_gemini={},
            claude_checked_at=12345,
            claude_check_failed=True,
            default_effort="medium",
            busy=lambda n: False,
            compacting=lambda n: "",
            queued=lambda n: [],
            last={},
        ),
        outgoing={},
        quota_levels={},
        events=NS(on=lambda *a, **k: None, emit=lambda *a, **k: asyncio.sleep(0)),
        record=lambda *a, **k: None,
        user_id="me",
        data_dir=tmp_path,
    )
    b.relays = Relays(b)
    # 模拟该历史 Claude 对话原生文件仍存在，确认即便未归档也会在 claude_enabled=False 时变只读
    from anzhuo import thread as thread_mod
    monkeypatch.setattr(thread_mod, "archived", lambda s: False)
    monkeypatch.setattr(thread_mod, "full_messages", lambda cid, cwd: [])

    w = Web("http://x.example", 0, tmp_path, user="admin", pw_hash=hash_password("secret123", iters=1000))
    w.bridge = b
    b.web = w

    async def go():
        async with TestClient(TestServer(w.app())) as cli:
            r = await cli.post("/_x/login", data={"username": "admin", "password": "secret123"}, allow_redirects=False)
            assert r.status == 302
            headers = {"Origin": f"http://127.0.0.1:{cli.server.port}"}

            # 1. /api/sessions 屏蔽 Claude 模型和额度
            sess = await (await cli.get("/_x/api/sessions")).json()
            assert sess["claude_enabled"] is False
            assert not set(engines.MODELS).intersection(dict(sess["models"]))
            assert sess["limits"] == []
            assert sess["claude_checked_at"] == 0

            # 2. /api/admin 屏蔽 Claude 额度板
            adm = await (await cli.get("/_x/api/admin")).json()
            assert adm["claude_enabled"] is False
            assert adm["limits"] == []

            # 3. /api/thread/1 只读，且换模型接力目标不含 Claude
            th = await (await cli.get("/_x/api/thread/1")).json()
            assert th["readonly"] is True
            assert [t["to"] for t in th["relay_targets"]] == ["gpt", "gemini"]

            # 4. /api/send 拒绝新建 Claude 或继续发给历史 Claude
            r_new = await cli.post("/_x/api/send", json={"text": "hi", "model": "sonnet"}, headers=headers)
            assert r_new.status == 400
            r_old = await cli.post("/_x/api/send", json={"num": 1, "text": "继续"}, headers=headers)
            assert r_old.status == 400

            # 5. /api/settings 拒绝修改 Claude 对话或切到 Claude
            r_set1 = await cli.post("/_x/api/settings/1", json={"model": "opus"}, headers=headers)
            assert r_set1.status == 400
            r_set2 = await cli.post("/_x/api/settings/2", json={"model": "sonnet"}, headers=headers)
            assert r_set2.status == 400

            # 6. compact / rewind / fork 拒绝历史 Claude 对话
            assert (await cli.post("/_x/api/compact/1", json={}, headers=headers)).status == 400
            assert (await (await cli.post("/_x/api/rewind/1", json={"to": ""}, headers=headers)).json())["ok"] is False
            assert (await (await cli.post("/_x/api/fork/1", json={"to": ""}, headers=headers)).json())["ok"] is False

            # 7. 电脑端 Claude 对话入口屏蔽
            cc = await (await cli.get("/_x/api/cc-sessions")).json()
            assert cc["sessions"] == []
            r_res = await cli.post("/_x/api/resume-cc", json={"path": str(tmp_path), "session_id": "12345678"}, headers=headers)
            assert r_res.status == 400

            # 8. 快捷指令不列出 Claude 模型和 Claude 对话，传入 Claude 报错
            tok = w._shortcut_token()
            qopts = await (await cli.get(f"/_x/q/{tok}/options")).json()
            assert not any("Claude" in m for m in qopts["models"])
            assert not any(t.startswith("#1 ") for t in qopts["targets"])
            r_q = await cli.post(f"/_x/q/{tok}?model=sonnet&text=hello")
            assert r_q.status == 400
            r_qt = await cli.post(f"/_x/q/{tok}?target=%231%20%C2%B7%20%E6%97%A7&text=hello")
            assert r_qt.status == 400

            # 9. 历史 Claude 原样接力拒绝，换 GPT 接力允许
            r_rel_same = await cli.post("/_x/api/relay/1", json={}, headers=headers)
            assert r_rel_same.status == 409
            r_rel_gpt = await cli.post("/_x/api/relay/1", json={"to": "gpt"}, headers=headers)
            assert r_rel_gpt.status == 200
            rel_body = await r_rel_gpt.json()
            assert rel_body["ok"] is True

    asyncio.run(go())
