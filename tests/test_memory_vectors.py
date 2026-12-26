"""向量路径的离线回归。用固定分数和管道回放，不下载模型，不访问实际账号。"""
import asyncio
from datetime import datetime
import json
from types import SimpleNamespace

import pytest

from anzhuo import memory_vectors
from anzhuo.memory_turns import MemoryTurns
from anzhuo.memory_vectors import VectorIndex, version_key
from anzhuo.personal_memory import MemoryStore


@pytest.fixture
def store(tmp_path):
    return MemoryStore(tmp_path / "memory.db")


def add(store, num, text, *, owner="admin", project="", domain="general", slot="", stamp=None):
    data = dict(text=text, kind="project" if project else "fact", domain=domain, slot=slot)
    assert store.capture_distilled(owner, project, num, f"{num}-a", stamp or 1700000000+num, [data]) == 1


class Replay:
    def __init__(self, scores, *, ready=True, during=None):
        self.ready = SimpleNamespace(is_set=lambda: ready)
        self.calls = []
        self.scores = scores
        self.during = during

    def search(self, query, rows, *, explicit):
        self.calls.append(({r["id"] for r in rows}, explicit))
        if self.during:
            self.during()
        # 故意返回未获授权的编号，调用端还应校验一次。
        return self.scores

    def changed(self):
        pass


def test_find_old_paraphrase_inside_bounded_pool(store):
    add(store, 1, "晨间常用烤箱烘焙面包。")
    for i in range(2, 62):
        add(store, i, f"观测站记录到第{i}次气压变化。")
    query = "我早上通常吃点啥？"
    pool = []

    def pick(_, rows):
        pool.extend(r["id"] for r in rows)
        return [1]

    assert "烤箱" not in store.context("admin", "", query, 98, explicit=True, semantic=pick)
    assert 1 not in pool
    pool.clear()
    store.vectors = Replay([(1, .77), (2, .41)])
    assert "烤箱" in store.context("admin", "", query, 98)
    result = store.context("admin", "", query, 98, explicit=True, semantic=pick)
    assert 1 in pool and len(pool) == len(set(pool)) <= 40
    assert "烤箱" in result and "气压" not in result
    store.vectors = Replay([(1, .44)])
    assert "烤箱" not in store.context("admin", "", query, 98)
    assert "烤箱" in store.context("admin", "", query, 98, explicit=True, semantic=pick)


def test_account_project_version_date_and_deleted_rows_filtered_before_ranking(store):
    store.set_enabled("second", True)
    old = datetime(2024, 2, 6, 12).timestamp()
    add(store, 1, "每周徒手练习钢琴指法。", slot="practice", stamp=old)
    add(store, 2, "每周练习竹笛。", slot="practice", stamp=old + 86400)
    add(store, 3, "燕麦放在右边。", owner="second")
    add(store, 4, "银杏文件使用新格式。", project="/other")
    add(store, 5, "冲印底片放在左边。")
    add(store, 6, "清晨观看喜鹊。")
    assert store.forget("admin", 5)
    store.vectors = replay = Replay([(n, .8) for n in range(1, 7)])
    observed = []

    def pick(_, rows):
        observed.extend(r["id"] for r in rows)
        return [1, 3, 4, 5, 6, 2]

    result = store.context("admin", "/lab", "演奏哪件乐器", 6, explicit=True, semantic=pick)
    assert replay.calls[-1] == ({2}, True) and observed == [2]
    assert "竹笛" in result and "钢琴" not in result
    result = store.context("admin", "/lab", "2024年2月6日那天我们聊过的乐器", 6, explicit=True)
    assert replay.calls[-1] == ({1}, True)
    assert "钢琴" in result and "当时的旧版本" in result
    assert store.forget("admin", 2)
    assert "钢琴" not in store.context("admin", "/lab", "我现在弹什么乐器？", 6, explicit=True)
    store.set_enabled("second", False)
    assert store.context("second", "", "乐器是什么", 6, explicit=True) == ""
    assert not any("燕麦" in text for text in store._vector_documents().values())


def test_life_topics_filter_vectors_and_technical_auto_does_not_query(store):
    add(store, 1, "房租金额用蓝色记账。", domain="life")
    add(store, 2, "体检结果用绿色记录。", domain="life")
    add(store, 3, "体检和房租都写在白色本子里。", domain="life")
    add(store, 4, "周末沿河散步。", domain="life")
    add(store, 5, "后端响应规则采用文字说明。", domain="work")
    store.vectors = replay = Replay([(n, .9) for n in range(1, 6)])
    technical = "我之前给数据库脚本写的房租体检示例在哪？"
    store.context("admin", "", technical, 20)
    assert not replay.calls
    for query in (technical, "怎么给学生讲一节关于房租的公开课", "之前体检海报是怎么排版的",
                  "我之前借班时讲过体检数据吗？"):
        result = store.context("admin", "", query, 20, explicit=True)
        assert replay.calls[-1][0] == {5}
        assert "散步" not in result and "体检" not in result and "房租" not in result
    store.context("admin", "", "我的房租如何记账？", 20, explicit=True)
    assert {2, 3}.isdisjoint(replay.calls[-1][0]) and 1 in replay.calls[-1][0]


def test_life_question_containing_consider_is_not_a_school_exam(store):
    add(store, 1, "看车时在意后备箱空间。", domain="life")
    store.vectors = replay = Replay([(1, .78)])
    result = store.context("admin", "", "买汽车时我会考虑哪些细节？", 20)
    assert "后备箱" in result and replay.calls == [({1}, False)]
    result = store.context("admin", "", "高中会考的题目里出现了汽车，怎么讲？", 20, explicit=True)
    assert "后备箱" not in result and replay.calls[-1] == (set(), True)


def test_cold_timeout_weak_overlap_and_exact_phrase(store):
    add(store, 1, "材料统一按日期寄存在北河仓库。")
    add(store, 2, "在梧桐湾集合。")
    query = "我去月球建设营地会用哪些材料？"
    original = store.context("admin", "", query, 9)
    assert "北河" in original
    store.start_vectors()
    assert store.vectors is None
    for ready in (False, True):
        store.vectors = Replay([], ready=ready)
        assert store.context("admin", "", query, 9) == original
        assert bool(store.vectors.calls) == ready
    store.vectors = Replay([(1, .37), (2, .28)])
    assert "北河" not in store.context("admin", "", query, 9)
    assert "梧桐湾" in store.context("admin", "", "我之前在梧桐湾附近参加过什么活动？", 9)


@pytest.mark.parametrize("change", ["edit", "forget", "disable", "supersede"])
@pytest.mark.parametrize("stage", ["vector", "selector"])
def test_revalidate_inflight_results(store, change, stage):
    add(store, 1, "早餐习惯烘焙法棍。", slot="baking")

    def update():
        if change == "edit":
            assert store.edit("admin", 1, "午餐只喝玉米汁。")
        elif change == "forget":
            assert store.forget("admin", 1)
        elif change == "disable":
            store.set_enabled("admin", False)
        else:
            add(store, 2, "早餐改吃蒸饺。", slot="baking")

    store.vectors = Replay([(1, .82)], during=update if stage == "vector" else None)
    seen = []

    def pick(_, rows):
        seen.extend(c["id"] for c in rows)
        if stage == "selector":
            update()
        return [1]

    result = store.context("admin", "", "我现在喜欢烘焙法棍吗？", 98, explicit=True, semantic=pick)
    assert "法棍" not in result
    assert (1 in seen) == (stage == "selector")


def test_automatic_does_not_promote_raw_questions_and_index_excludes_answers(store):
    assert store.capture("admin", "", 1, "1/1", 1700000001, "蓝橙冰淇淋可以怎么做？", "可以用紫薯粉。")
    store.vectors = Replay([(1, .91)])
    assert "紫薯粉" not in str(store._vector_documents())
    result = store.context("admin", "", "我喜欢什么甜品？", 80)
    assert store.vectors.calls == [(set(), False)] and "冰淇淋" not in result
    assert "冰淇淋" in store.context("admin", "", "甜品应该咋制作？", 80, explicit=True)


@pytest.mark.parametrize("response,found", [(None, True), ("格式损坏", True), ("[]", False), ("[1]", True)])
def test_lookup_model_failure_keeps_local_but_explicit_rejection_does_not(store, response, found):
    add(store, 1, "晨间经常烘焙法棍。")
    store.vectors = Replay([(1, .8)])
    turns = MemoryTurns(SimpleNamespace(memory=store, cfg=SimpleNamespace(deepseek_block=False)))
    turns._luna_allowed = lambda paths: True
    calls = []

    async def ask(*args):
        calls.append(1)
        if response is None:
            raise TimeoutError
        return response

    turns.ask_override = ask
    s = SimpleNamespace(engine="codex", owner="admin", cwd="/lab", add_dirs=[], num=80, ext=False)
    q = "我早上通常吃点啥？"
    assert "法棍" in asyncio.run(turns.reference(s, [q])) and not calls
    assert ("法棍" in asyncio.run(turns.lookup(s, q))) == found
    assert len(calls) == 1


def test_version_keys_separate_owners_projects_and_minor_edits():
    row = dict(owner="a", id=1, project="", text="字母 C")
    keys = {version_key(dict(row, **delta)) for delta in
            ({}, {"owner": "b"}, {"project": "/lab"}, {"id": 2}, {"text": "字母 C++"})}
    assert len(keys) == 5


def test_incremental_sync_rollback_timeout_and_shutdown(monkeypatch, store):
    add(store, 1, "喜欢喝一杯铁观音。")
    add(store, 2, "爱吃香芋味点心。")

    class Pipe:
        def __init__(self):
            self.stdin = self.stdout = self
            self.requests = []
            self.killed = False
            self.resume = asyncio.Event()
            self.started = asyncio.Event()

        def write(self, line):
            self.requests.append(json.loads(line))

        async def drain(self):
            pass

        async def readline(self):
            req = self.requests[-1]
            if "query" in req:
                self.started.set()
                await self.resume.wait()
                scores = [[req["groups"][0][0], .72], ["not-allowed", .97]]
                return json.dumps(scores).encode()
            return b"0"

        def kill(self):
            self.killed = True

        async def wait(self):
            return 0

    async def run():
        pipe = Pipe()

        async def launch(*args, **kwargs):
            return pipe

        async def ready():
            await asyncio.sleep(0)  # 先处理线程安全的写入通知
            await asyncio.wait_for(index.ready.wait(), 3)

        monkeypatch.setattr(asyncio, "create_subprocess_exec", launch)
        monkeypatch.setattr(memory_vectors, "AUTO_TIMEOUT", .03)
        store.vectors = index = VectorIndex(store.path.parent, store._vector_documents)
        try:
            assert not index.ready.is_set()
            await ready()
            assert index.count == 2 and len(pipe.requests[-1]["add"]) == 2
            first = set(store._vector_documents())
            with pytest.raises(ValueError), store._connection(write=True) as db:
                db.execute("UPDATE items SET forgotten=1")
                raise ValueError
            await ready()
            assert len(pipe.requests) == 2
            assert store.edit("admin", 1, "喜欢喝一杯红茶。")
            await ready()
            assert len(pipe.requests[-1]["add"]) == 1
            assert len(first - set(pipe.requests[-2]["keep"])) == 1
            assert store.forget("admin", 2)
            await ready()
            assert index.count == 1 and pipe.requests[-1] == {"keep": list(store._vector_documents())}
            with store._connection() as db:
                rows = list(db.execute("SELECT * FROM items WHERE forgotten=0"))
            search = asyncio.to_thread(index.search, "喝点什么", rows, explicit=False)
            assert await asyncio.wait_for(search, 2) == []  # 工作进程未响应，调用线程已返回
            assert pipe.started.is_set()
            pipe.resume.set()
            scores = await asyncio.to_thread(index.search, "饮料推荐", rows, explicit=True)
            assert scores == [(1, .72)]
            store.set_enabled("admin", False)
            await ready()
            assert index.count == 0 and pipe.requests[-1] == {"keep": []}
        finally:
            await store.stop_vectors()
        assert pipe.killed and not index.ready.is_set() and store.vectors is None

    asyncio.run(run())
