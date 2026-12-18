import asyncio
from types import SimpleNamespace

import pytest

from anzhuo import chapters


@pytest.mark.parametrize('raw', ['[]', '[[2,"开始"],[4,"结束"]]', '[[1,"开始"],[1,"重复"]]',
                                 '[[1,"开始"],[9,"越界"]]', '[[1,"开始"],[4,null]]'])
def test_invalid_outline(raw):
    with pytest.raises(ValueError):
        chapters.parse(raw, 8)


def test_outline(monkeypatch):
    asyncio.run(check_outline(monkeypatch))


async def check_outline(monkeypatch):
    calls = []

    async def generate(system, prompt, **kwargs):
        calls.append(prompt)
        return '[[1,"布局设计"],[5,"字体调整"]]'

    monkeypatch.setattr(chapters.helpers, 'luna_text', generate)
    monkeypatch.setattr(chapters, '_cache', {})
    monkeypatch.setattr(chapters.engines, 'LUNA', SimpleNamespace(refuses=lambda cfg, paths: 'private' in paths))
    s = SimpleNamespace(root='', owner='admin', cwd='work', add_dirs=[])
    items = [{'who': 'you', 'text': str(i)} for i in range(88)]
    items += [{'who': 'claude', 'text': 'private'}, {'who': 'you', 'text': '【回报】private'}]
    assert not await chapters.outline(None, [s], items[:7])
    for _ in range(2):
        assert (await chapters.outline(None, [s], items))[-1] == [85, '字体调整']
    s.add_dirs = ['private']
    assert not await chapters.outline(None, [s], items)
    assert len(calls) == 2 and 'private' not in str(calls)
