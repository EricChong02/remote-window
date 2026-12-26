"""离线回放。只创建临时库，用固定合成话题和候选编号，不请求外部模型。"""
import asyncio
import json
from types import SimpleNamespace

import pytest

from anzhuo.memory_turns import MemoryTurns
from anzhuo.personal_memory import MemoryStore


def entry(text, domain="work", slot="", kind="preference"):
    return dict(kind=kind, text=text, domain=domain, slot=slot)


@pytest.fixture
def memory(tmp_path):
    s = MemoryStore(tmp_path / "example.db")
    for n, item in enumerate([
        entry("个人房租预算保存在紫藤账本里，每次月底整理。", "life", "life:rent", "fact"),
        entry("接口文档里喜欢先看输入，再看返回示例。", "work", "work:api_docs"),
        entry("低年级课堂喜欢用纸飞机解释网络传输。", "teaching", "teaching:analogy"),
        entry("课件标题选松绿配色，正文保留足够空间。", "aesthetic", "aesthetic:theme"),
        entry("后端部署以紫藤环境为准。", "work", "", "project"),
        entry("上次体检记录提到睡眠习惯。", "life", "life:sleep", "fact"),
    ], 1):
        assert s.capture_distilled("admin", "/lab", n, f"{n}-a", 1700000000+n, [item])
    return s


@pytest.mark.parametrize("query", [
    "我读过这份代码，搜索接口文档写有房租预算、体检和睡眠等例子。",
    "请评审这段代码。别名表里列了房租、睡眠，用作单元测试。",
    "我之前写过一个数据库脚本，检查里面的历史记录。",
    "我准备在接口文档里放个示例，查询键是房租预算。",
    "修复后端日志里关于房租的报错。",
    "我准备做一份家庭房租预算的教学课件，帮我出题。",
    "之前做过的睡眠健康海报应该怎么改？",
    "请帮我写个网络项目的预算文档，里面有租金。",
])
@pytest.mark.parametrize("mode", ["local", "empty", "replay", "lookup"])
def test_isolation_precedes_retrieval_and_ranking(memory, query, mode):
    seen = []

    def replay(_, candidates):
        seen.extend(c["id"] for c in candidates)
        return [] if mode == "empty" else [6, 1, 2, 5]

    result = memory.context("admin", "/lab", query, 99, explicit=mode == "lookup",
                            semantic=None if mode == "local" else replay)
    assert {1, 6}.isdisjoint(seen)
    assert "紫藤账本" not in result and "睡眠习惯" not in result


@pytest.mark.parametrize("query,expected", [
    ("我每月的房租预算放在哪本账里？", 1),
    ("接口文档里先写输入还是输出？", 2),
    ("低年级怎么解释网络传输？", 3),
    ("课件标题的配色习惯是什么？", 4),
    ("这个项目后端部署用什么环境？", 5),
    ("上次体检和睡眠有什么关系？", 6),
])
def test_offline_replay_fixed_ids(memory, query, expected):
    # 回放器只能在实际召回的候选中选择，缺失的编号不能靠回放补出。
    pool = []
    def replay(_, candidates):
        pool.extend(c["id"] for c in candidates)
        return [expected, 9999]

    result = memory.context("admin", "/lab", query, 99, explicit=True, semantic=replay)
    assert expected in pool
    assert json.loads(next(s for s in result.splitlines() if s.startswith("{")))["对话"] == f"#{expected}"
    assert "9999" not in result
    local = memory.context("admin", "/lab", query, 99)
    assert f'"#{expected}"' in local
    if expected in (1, 6):
        other = 6 if expected == 1 else 1
        assert f'"#{other}"' not in local and other not in pool


def test_auto_reference_never_runs_or_waits_for_model(memory):
    b = SimpleNamespace(memory=memory, cfg=SimpleNamespace(deepseek_block=False))
    t = MemoryTurns(b)
    s = SimpleNamespace(engine="codex", owner="admin", cwd="/lab", add_dirs=[], num=80, ext=False)
    calls = []
    async def ask(system, prompt, purpose, timeout):
        calls.append(purpose)
        return "[2]"

    t.ask_override = ask
    async def go():
        assert "输入" in await t.reference(s, ["接口文档的输入怎么写？"])
        assert calls == []
        assert "输入" in await t.lookup(s, "接口文档的输入怎么写？")
        assert calls == ["memory_semantic"]
    asyncio.run(go())


def test_same_turn_reworded_preference_keeps_source_and_independent_clause(memory):
    stamp = 1750000100
    assert memory.capture("admin", "", 80, "80-1/1", stamp, "我喜欢简短的回答。")
    count = memory.capture_distilled("admin", "", 80, "80-1", stamp, [
        entry("用户喜欢简短的回答。", "general", "general:brevity"),
        entry("偏好图书封面采用衬线体。", "aesthetic", "aesthetic:book"),
    ])
    assert count == 1
    items = [x for x in memory.list_items("admin") if x["num"] == 80]
    assert len(items) == 2
    assert any(x["source"] == "80-1/1" and not x["distilled"] for x in items)


def test_alias_reversal_and_owner_scoping(memory):
    def put(num, slot, text, owner="admin"):
        return memory.capture_distilled(owner, "", num, str(num), 1750000000+num,
                                        [entry(text, "aesthetic", slot)])

    a, b = "海报视觉风格喜欢水彩。", "海报视觉风格改用木刻。"
    assert put(61, "aesthetic:visual_style", a)
    assert put(62, "aesthetic:style", b)
    assert "水彩" not in memory.context("admin", "", "现在的海报视觉风格？", 99)
    assert put(63, "aesthetic:visual_style", a)
    assert not put(64, "aesthetic:style", a)
    memory.set_enabled("other", True)
    assert put(65, "aesthetic:style", a, owner="other")
    rows = [x for x in memory.list_items("admin") if x["num"] >= 61]
    assert [x["num"] for x in rows if x["status"] == "current"] == [63]
    assert len(rows) == 3


@pytest.mark.parametrize("action", ["edit", "forget"])
def test_delayed_summary_cannot_resurrect_user_change(memory, action):
    assert memory.capture("admin", "", 81, "81-1/1", 1750000200, "我喜欢简短的回答。")
    rid = memory.list_items("admin")[0]["id"]
    if action == "forget":
        assert memory.forget("admin", rid)
    else:
        assert memory.edit("admin", rid, "我喜欢有很多例子的解释。")
    assert not memory.capture_distilled("admin", "", 81, "81-1", 1750000200,
                                        [entry("用户需要极短的回答。", "general", "response_length")])


def test_repeated_statement_and_distinct_history(memory):
    assert memory.capture("admin", "", 81, "81-1/1", 1750000200, "我喜欢简短的回答。")
    assert not memory.capture("admin", "", 82, "82-1/1", 1750000300, "我喜欢简短的回答。")
    assert memory.capture("admin", "", 83, "83-1/1", 1750000400, "我喜欢详细的回答。")
    assert memory.capture("admin", "", 84, "84-1/1", 1750000500, "我喜欢简短的回答。")
    assert "详细" not in memory.context("admin", "", "我现在喜欢什么样的回答？", 90)


def test_hints_scoped_to_account_project_topic_and_never_values(memory):
    memory.set_enabled("other", True)
    assert memory.capture_distilled("other", "", 81, "81-a", 1750000200,
                                    [entry("访客的专用条目。", slot="work:elsewhere")])
    assert memory.capture_distilled("admin", "/other", 82, "82-a", 1750000300,
                                    [entry("其他项目的专用条目。", slot="work:secret", kind="project")])
    assert memory.slot_hints("admin", "/lab", "代码评审，正文含房租预算和睡眠示例") == ["work:api_docs"]
    memory.set_enabled("admin", False)
    assert memory.slot_hints("admin", "/lab", "接口文档") == []


def test_no_double_injection_but_can_still_read_original(memory):
    at = 1750000500
    text = "每次排练结束我都会把手写乐谱收进书柜。"
    assert memory.capture("admin", "", 87, "87-a/1", at, text, "好的。")
    assert memory.capture_distilled("admin", "", 87, "87-a", at, [
        entry("排练完会收好手写乐谱。", "general", "", "fact")])
    assert memory.context("admin", "", "我排练完怎么处理手写乐谱？", 99).count('"#87"') == 1
    assert text.rstrip("。") in memory.context("admin", "", "我以前怎样收拾手写乐谱？", 99, explicit=True)


def test_no_merge_across_negation_or_parallel_interests(memory):
    assert memory.capture("admin", "", 90, "90-1/1", 1750000401, "我喜欢蓝莓。")
    assert not memory.capture_distilled("admin", "", 90, "90-1", 1750000401,
                                        [entry("用户偏好蓝莓。", "general", "general:fruit")])
    assert memory.capture("admin", "", 91, "91-1/1", 1750000402, "我不喜欢蓝莓。")
    assert memory.capture("admin", "", 92, "92-1/1", 1750000403, "我喜欢葡萄。")
    rows = [x for x in memory.list_items("admin") if x["num"] >= 90 and x["status"] == "current"]
    assert {x["num"] for x in rows} == {91, 92}


def test_mixed_sensitive_entry_requires_both_topics(memory):
    assert memory.capture_distilled("admin", "", 93, "93-a", 1750000800,
                                    [entry("我的房租和体检都记在青色笔记里。", "life", "", "fact")])
    for q in ("我的体检在哪记着？", "我的房租在哪里记？", "我现在在做什么？"):
        assert "青色笔记" not in memory.context("admin", "", q, 99, explicit=True)
    assert "青色笔记" in memory.context("admin", "", "我的房租和体检记录在哪里？", 99)
