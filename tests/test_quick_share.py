"""手机分享的明确回执、具体模型/深度/项目路由、已有对话与账号边界。"""
import asyncio
from types import SimpleNamespace

from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer

from anzhuo.web import Web
from anzhuo.sessions import Registry, Session


class Bridge:
    user_id = 'me'

    def __init__(self, root, projects=None):
        self.registry = Registry(root / 'sessions.json')
        self.cfg = SimpleNamespace(task_projects=projects or {'智瞰平台': '平台', '日常生活': ''})
        self.runner = SimpleNamespace(live={})
        self.created, self.sent = [], []

    def record(self, *args, **kwargs):
        pass

    async def new_session(self, tokens, text, inc, **kwargs):
        n = self.registry.reserve_num()
        engine = 'gemini' if kwargs.get('model') == 'gemini' else 'codex'
        s = Session(
            num=n, name='手机任务', cwd='/tmp', engine=engine,
            model=kwargs.get('engine_model') or kwargs.get('model'),
            effort=kwargs.get('effort'),
            task_group=inc.task_project,
        )
        self.registry.add(s)
        inc.opened_num = n
        self.created.append((s, tokens, text, inc, kwargs))

    async def submit(self, s, text, inc):
        self.sent.append((s, text, inc))


async def setup(root, prefix='', projects=None):
    w = Web('https://example.test', 0, root, web_prefix=prefix)
    w.bridge = Bridge(root, projects=projects)
    c = TestClient(TestServer(w.app()))
    await c.start_server()
    return w, c, f'{w.px}/q/{w._shortcut_token()}'


def form(**fields):
    data = FormData()
    for key, value in fields.items():
        data.add_field(key, value)
    data.add_field('file', b'one', filename='测试.txt', content_type='text/plain')
    return data


def test_options_are_token_protected_and_only_own_visible_latest(tmp_path):
    async def run():
        w, c, url = await setup(tmp_path)
        try:
            for n, opts in [
                (1, {'engine': 'codex'}),
                (2, {'owner': 'other'}),
                (3, {'hidden': True}),
                (4, {'relay_to': 5}),
                (5, {'engine': 'gemini'}),
                (6, {'engine': 'claude', 'claude_id': 'missing-archive'}),  # 历史只读 Claude 对话不再作为续聊目标暴露
            ]:
                w.bridge.registry.add(Session(num=n, name=f'对话{n}', cwd='/tmp', **opts))
            assert (await c.get('/_x/q/bad/options')).status == 404
            r = await c.get(url + '/options')
            d = await r.json()
            assert r.headers['Cache-Control'] == 'no-store'
            assert len(d['targets']) == 3
            assert all('对话2' not in x and '对话3' not in x and '对话4' not in x and '对话6' not in x for x in d['targets'])
            assert d['models'][0] == '自动选择' and 'Claude Sonnet 5.5' in d['models']
            assert 'GPT-6.2 Sol' in d['models'] and 'GPT-6.3 Astra' in d['models']
            assert 'Gemini 4 Neon' in d['models'] and 'Gemini 4 Carbon' in d['models']
            assert d['projects'] == ['自动归类', '智瞰平台', '日常生活']
            # 按模型返回对应的思考深度档位
            r_astra = await (await c.get(url + '/options?model=GPT-6.3+Astra')).json()
            assert '持续工作' in r_astra['efforts'] and '极限' in r_astra['efforts']
            r_sol = await (await c.get(url + '/options?model=GPT-6.2+Sol')).json()
            assert '持续工作' not in r_sol['efforts'] and '极限' in r_sol['efforts']
            r_gem = await (await c.get(url + '/options?model=Gemini+4+Neon')).json()
            assert '极限' not in r_gem['efforts'] and '最高' in r_gem['efforts']
        finally:
            await c.close()
    asyncio.run(run())


def test_multiple_files_template_explicit_model_effort_project_and_receipt(tmp_path):
    async def run():
        w, c, url = await setup(tmp_path, '/window')
        try:
            data = form(
                text='资料里说用 Gemini',
                model='GPT-6.3 Astra',
                effort='持续工作',
                project='智瞰平台',
                template='总结＋待办',
                target='新开对话',
            )
            data.add_field('file', b'two', filename='第二张.png', content_type='image/png')
            r = await c.post(url, data=data)
            d = await r.json()
            assert r.status == 200 and d['received'] == 2 and not d['continued']
            assert len(w.bridge.created) == 1
            s, tokens, text, inc, kwargs = w.bridge.created[0]
            assert kwargs['model'] == 'gpt' and kwargs['engine_model'] == 'gpt-6.3-astra'
            assert kwargs['effort'] == 'persistent'
            assert tokens == ['平台'] and inc.task_project == '智瞰平台'
            assert '负责人和时间' in text and '参考资料' in text
            assert len(inc.local_images) == 1
            assert sorted(p.read_bytes() for p in (tmp_path / 'inbox/web').iterdir()) == [b'one', b'two']
            assert d['url'] == f'https://example.test/window/_x/share/{s.num}'
            assert d['model'] == 'GPT-6.3 Astra' and d['effort'] == '持续工作' and d['project'] == '智瞰平台'
            assert 'GPT-6.3 Astra · 持续工作' in d['message'] and '项目：智瞰平台' in d['message']
            assert '处理完成' in d['message']
            assert w._shortcut_token() not in d['url']

            # Gemini 选持续工作时自动安全收束到最高（max）
            r2 = await c.post(url, data={'text': '排查样式', 'model': 'Gemini 4 Carbon', 'effort': '持续工作'})
            d2 = await r2.json()
            assert r2.status == 200 and d2['model'] == 'Gemini 4 Carbon' and d2['effort'] == '最高'
            assert w.bridge.created[-1][4]['effort'] == 'max'
        finally:
            await c.close()
    asyncio.run(run())


def test_continue_follows_relay_keeps_model_and_rejects_readonly_or_running_fork(tmp_path):
    async def run():
        w, c, url = await setup(tmp_path)
        try:
            for n, opts in [
                (1, {'relay_to': 2}),
                (2, {'engine': 'gemini', 'model': 'gemini-4-neon'}),
                (3, {'owner': 'other'}),
                (4, {'hidden': True}),
                (5, {'engine': 'claude', 'claude_id': 'missing-record', 'model': 'claude-sonnet-5-5'}),
                (6, {'engine': 'codex', 'status': 'running'}),
                (7, {'engine': 'codex', 'fork_from': 6, 'forking': True, 'rewind_at': '6-1'}),
            ]:
                w.bridge.registry.add(Session(num=n, name='已有', cwd='/tmp', **opts))
            d = await (await c.post(url, data=form(text='新资料', target='#1 · 已有', model='GPT-6.3 Astra'))).json()
            assert d['continued'] and d['num'] == 2 and '沿用原对话' in d['message']
            assert d['model'] == 'Gemini 4 Neon' and not w.bridge.created
            assert len(w.bridge.sent) == 1 and w.bridge.sent[0][0].num == 2
            baseline = set((tmp_path / 'inbox/web').iterdir())
            for target in ['#3 · 已有', '#4 · 已有', '#5 · 已有', '#7 · 已有', '#999 · 不存在', 'bad']:
                r = await c.post(url, data=form(text='不要发送', target=target))
                assert r.status in {400, 404} and not (await r.json())['ok']
                assert set((tmp_path / 'inbox/web').iterdir()) == baseline
            assert len(w.bridge.sent) == 1
        finally:
            await c.close()
    asyncio.run(run())


def test_voice_text_legacy_model_and_bad_options_do_not_create_tasks_or_leave_files(tmp_path):
    async def run():
        w, c, url = await setup(tmp_path)
        try:
            # 兼容老快捷指令传入裸 GPT / Gemini
            d = await (await c.post(url, data={'text': '口述的任务', 'model': 'gemini'})).json()
            assert d['received'] == 0 and d['ok']
            assert w.bridge.created[0][2] == '口述的任务'
            for fields in [
                {'model': 'no-model'},
                {'model': 'claude-invalid'},
                {'effort': 'bad-effort'},
                {'project': '不存在的项目'},
                {'template': 'bad-template'},
                {'target': 'bad-target'},
            ]:
                r = await c.post(url, data=form(text='测试', **fields))
                assert r.status == 400 and not (await r.json())['ok']
                assert not list((tmp_path / 'inbox/web').iterdir())
            r = await c.post(url, data={'text': ' ', 'template': '总结＋待办'})
            assert r.status == 400
            assert len(w.bridge.created) == 1
        finally:
            await c.close()
    asyncio.run(run())


def test_open_link_requires_login_and_restores_target_after_login(tmp_path):
    async def run():
        from anzhuo.web.common import hash_password
        w = Web('http://example.test', 0, tmp_path, user='admin', pw_hash=hash_password('test', iters=1000))
        w.bridge = Bridge(tmp_path)
        w.bridge.registry.add(Session(num=8, name='已有', cwd='/tmp'))
        c = TestClient(TestServer(w.app()))
        await c.start_server()
        try:
            r = await c.get('/_x/share/8', allow_redirects=False)
            assert r.status == 302 and 'next=/_x/share/8' in r.headers['Location']
            await c.post('/_x/login', data={'username': 'admin', 'password': 'test'}, allow_redirects=False)
            r = await c.get('/_x/share/8', allow_redirects=False)
            assert r.status == 302 and r.headers['Location'] == '/_x/#s8'
        finally:
            await c.close()
    asyncio.run(run())
