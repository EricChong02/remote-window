import asyncio
import pytest
from test_ext_course import _bridge, _course, _login
from anzhuo.engines import claude, MODELS
from anzhuo.sessions import Job, Session, Runner, Registry, Turn


@pytest.mark.parametrize(
    "selected,next_model", [("sonnet", "sonnet"), ("opus", "opus"), ("opus", "")]
)
def test_actual_feedback(tmp_path, monkeypatch, selected, next_model):
    async def run():
        seen = []
        started = asyncio.Event()
        stall = asyncio.Event()

        class Client:
            def __init__(self, options):
                self.model = options.model

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                pass

            async def query(self, stream):
                msg = await anext(stream)
                seen.append((self.model, msg["message"]["content"]))
                started.set()

            async def receive_messages(self):
                await stall.wait()
                if False:
                    yield

        monkeypatch.setattr(claude, "ClaudeSDKClient", Client)
        b, root = _bridge(tmp_path)
        del b.message, b.new_session
        b.cfg.auto_route = False
        b.runner.on_start = None
        b.runner.on_done = None
        b.runner.check_claude_after_message = lambda *a: None
        _course(root, "_drafts/c1", "示例课")
        c = await _login(b)
        try:

            async def feedback(i, model):
                item = dict(
                    section="s1",
                    screen=i,
                    text=f"改动{i}",
                    images=["data:image/png;base64,iVBORw=="] if i == 1 else [],
                )
                response = await c.post(
                    "/_x/ext/course/api/feedback",
                    json={
                        "items": [item],
                        "course": "/workspace/_drafts/c1/course.json",
                        "model": model,
                    },
                )
                assert response.status == 200, await response.text()
                return (await response.json())["num"]

            n = await feedback(0, selected)
            await asyncio.wait_for(started.wait(), 2)
            for i in range(1, 4):
                assert await feedback(i, next_model) == n
            await asyncio.sleep(0.08)
            assert len(seen) == 4 and not b.runner.queued(n)
            assert b.runner.turns[n].injected == 3
            for i, (m, contents) in enumerate(seen):
                assert m == MODELS[selected or "sonnet"]
                assert f"改动{i}" in contents[-1]["text"]
                if i == 1:
                    assert contents[0]["type"] == "image"
            assert b.registry.get(n).ext["course"]["feedback"]["screen"] == 3
            d = await (await c.get(f"/_x/api/thread/{n}")).json()
            assert not d["queue"] and d["live"]["injected"] == 3
        finally:
            await c.close()
            for t in list(b.runner.workers.values()):
                t.cancel()
            await asyncio.gather(*b.runner.workers.values(), return_exceptions=True)

    asyncio.run(run())


@pytest.mark.parametrize(
    "kind", ["compact", "busy", "model", "depth", "ending", "stop", "not_feedback"]
)
def test_need_queue(tmp_path, kind, monkeypatch):
    r = Runner(Registry(tmp_path / "sessions.json"), None)
    monkeypatch.setattr(r, "_ensure_worker", lambda _: None)
    s = Session(
        num=1,
        name="试课",
        cwd=str(tmp_path),
        engine="claude",
        model=MODELS["sonnet"],
        effort="medium",
    )
    t = r.turns[1] = Turn(started=1, via="feedback", claude_choice=r.claude_choice(s))
    job = Job(text="补充", ko="补充", model_override=s.model, via="feedback")
    if kind == "compact":
        t.request = "压缩上下文"
    if kind == "model":
        job.model_override = MODELS["opus"]
    if kind == "depth":
        s.effort = "high"
    if kind == "ending":
        t.accepting = False
    if kind == "stop":
        t.interrupted = True
    if kind == "busy":
        r.requeue(1, Job(text="先发的消息", via="feedback"))
    if kind == "not_feedback":
        job.via = "web"
    assert r.submit(s, job) > 0 and r.queued(1)[-1] is job and not t.injected
