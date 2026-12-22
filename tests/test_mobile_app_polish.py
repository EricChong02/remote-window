"""回归验证：手机/PWA 原生 App 体验（禁止输入框聚焦缩放、视口锁死）与返回动画零阻塞。"""
import asyncio
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from anzhuo.web import Web, hash_password
from anzhuo.webui import APP_DIR, app_html


def test_pwa_meta_manifest_and_input_zoom_guards():
    html = app_html()
    assert 'maximum-scale=1,user-scalable=no,viewport-fit=cover' in html
    assert 'name="apple-mobile-web-app-capable" content="yes"' in html
    assert 'name="mobile-web-app-capable" content="yes"' in html
    assert 'name="format-detection" content="telephone=no"' in html
    assert 'id="sideScrim"' in html

    theme = (APP_DIR / "theme.css").read_text(encoding="utf-8")
    assert ".side .find input{font-size:15px}" not in theme
    assert ".side .find input{font-size:16px}" in theme
    assert "touch-action:manipulation" in theme
    assert "text-size-adjust:100%" in theme


def test_manifest_matches_clean_surface(tmp_path):
    async def go():
        w = Web("http://x.example", 0, tmp_path, user="u", pw_hash=hash_password("p", iters=1000))
        c = TestClient(TestServer(w.app()))
        await c.start_server()
        try:
            m = await (await c.get("/_x/manifest.json")).json()
            assert m["display"] == "standalone"
            assert m["background_color"] == "#ffffff"
            assert m["theme_color"] == "#ffffff"
            assert m["scope"] == "/_x/"
        finally:
            await c.close()

    asyncio.run(go())


def test_assembled_frontend_js_syntax_valid():
    html = app_html()
    m = re.search(r"<script>(.*)</script>", html, re.S)
    assert m
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as f:
        f.write(m.group(1))
        path = f.name
    try:
        subprocess.run([shutil.which("node"), "--check", path], check=True, capture_output=True, text=True)
    finally:
        os.unlink(path)


def test_go_list_defers_sidebar_rebuild_and_sse_during_mobile_back_transition():
    nav_src = (APP_DIR / "nav.js").read_text(encoding="utf-8")
    nav_head = nav_src[:nav_src.index("function wireFeedScroll")]
    drawer_fns = nav_src[nav_src.index("function openDrawer("):nav_src.index("// 手机 / 窄屏 Push 侧边抽屉双向")]
    program = """
const assert = require('node:assert/strict');
const noop = () => {};
const makeEl = (init = []) => {
  const cls = new Set(init);
  return {
    dataset: {}, style: {},
    classList: {
      add: k => cls.add(k),
      remove: k => cls.delete(k),
      contains: k => cls.has(k),
      toggle: (k, v) => (v === undefined ? (cls.has(k) ? (cls.delete(k), false) : (cls.add(k), true)) : (v ? cls.add(k) : cls.delete(k), !!v)),
    },
    addEventListener: noop,
    contains: () => false,
    blur: noop,
  };
};
const app = makeEl(['in']);
const main = makeEl();
const $ = s => (s === '#app' ? app : s === '#main' ? main : null);
const document = {
  documentElement: makeEl(),
  activeElement: null,
  querySelectorAll: () => [],
  querySelector: () => null,
};
const matchMedia = q => ({matches: q.includes('max-width:820px')});
const innerWidth = 393;
const location = {hash: '#s7', pathname: '/_x/'};
let pushed = 0, replaced = 0;
const history = {state: null, replaceState: () => { replaced++; }, pushState: () => { pushed++; }};
const navigator = {userAgent: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', maxTouchPoints: 5};
let sel = 7, sideRenders = 0, sseConnects = 0, threadLoads = 0;
const presence = noop;
const loadThread = () => { threadLoads++; };
const renderSideNow = () => { sideRenders++; };
const renderSide = () => { if (navAnimating) { sideDeferred = true; return; } renderSideNow(); };
const connectEvents = () => { sseConnects++; };
""" + nav_head + "\n" + drawer_fns + """
// iPhone / iPad 上进入对话不 pushState，防止激活 WebKit 原生截屏右滑与页内跟手右滑重影
navTo({s: 7}, '#s7');
assert.equal(pushed, 0, 'iOS must not call pushState to avoid duplicate WebKit swipe-back');
assert.equal(replaced, 1);
goList();
assert.equal(app.classList.contains('in'), false);
assert.equal(app.classList.contains('nav-anim'), true);
assert.equal(navAnimating, true);
assert.equal(sel, 7, 'opening drawer on mobile preserves current session context');
assert.equal(sideRenders, 0, 'openDrawer must not rebuild #list during slide');
assert.equal(sseConnects, 0, 'openDrawer must not reconnect EventSource');
// Mid-animation list refresh gets coalesced instead of tearing down #list
renderSide();
assert.equal(sideRenders, 0);
endNavAnim();
assert.equal(app.classList.contains('nav-anim'), false);
assert.equal(sideRenders, 1, 'deferred renderSide flushes cleanly after drawer animation finishes');
// Closing drawer restores current thread cleanly
closeDrawer();
assert.equal(app.classList.contains('in'), true);
assert.equal(threadLoads, 1);
console.log('PASS');
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "PASS" in out


def test_mobile_smart_landing_priority_and_drawer_markup():
    html = app_html()
    assert 'id="drawerCover"' in html
    assert '<span>新对话</span>' in html

    boot_src = (APP_DIR / "boot.js").read_text(encoding="utf-8")
    pick_fn = boot_src[boot_src.index("function pickLandingSession()"):boot_src.index("// 等扩展的脚本")]
    program = """
const assert = require('node:assert/strict');
let sessions = [];
""" + pick_fn + """
const now = Date.now() / 1000;
// 1. 无进行中/未读 -> 返回 null（进新对话）
sessions = [{num: 1, status: 'idle', unread: false, updated: now - 60}];
assert.equal(pickLandingSession(), null);

// 2. 超过 24 小时的陈年未读不强行跳转 -> 返回 null
sessions = [{num: 2, status: 'idle', unread: true, updated: now - 90000}];
assert.equal(pickLandingSession(), null);

// 3. 24 小时内刚做好（未读）-> 命中
sessions = [
  {num: 2, status: 'idle', unread: true, updated: now - 90000},
  {num: 3, status: 'idle', unread: true, updated: now - 120},
];
assert.equal(pickLandingSession().num, 3);

// 4. 正在进行中优先于刚做好
sessions.push({num: 4, status: 'running', unread: false, updated: now - 300});
assert.equal(pickLandingSession().num, 4);

// 5. 等你确认 / 出错最优先
sessions.push({num: 5, status: 'awaiting', unread: false, updated: now - 600});
assert.equal(pickLandingSession().num, 5);
console.log('LANDING_OK');
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "LANDING_OK" in out

    quota_js = (APP_DIR / "quota.js").read_text(encoding="utf-8")
    assert "quota-caption" not in quota_js
    assert 'class="quota-row ' in quota_js
    assert 'class="qbar"' in quota_js


def test_suggested_reply_uses_ghost_placeholder_and_accepts_on_enter():
    composer_src = (APP_DIR / "composer.js").read_text(encoding="utf-8")
    composer_head = composer_src[:composer_src.index("const WHERE_ICON")]
    thread_src = (APP_DIR / "thread.js").read_text(encoding="utf-8")

    # thread.js 不再把 suggested_reply 放到上方 #quick 胶囊里，而是写入 ta.dataset.ghost 与 ta.placeholder
    assert "ghostSuggest" in thread_src
    assert "ta.dataset.ghost = ghostSuggest" in thread_src
    assert ": ghostSuggest ? []" in thread_src

    # composer.js 实测：桌面端与手机端空框按回车/Tab/右箭头时将浅灰预填实体化而不盲发，第二次回车才发送
    program = """
const assert = require('node:assert/strict');
const crypto = require('node:crypto').webcrypto;
const noop = () => {};
const elem = (init = []) => {
  const cls = new Set(init);
  return {value:'', placeholder:'', dataset:{}, isConnected:true, style:{}, hidden:false, sel:[0,0],
    classList:{contains:k=>cls.has(k),add:k=>cls.add(k),remove:k=>cls.delete(k),toggle:(k,v)=>v===undefined?(cls.has(k)?(cls.delete(k),false):(cls.add(k),true)):(v?cls.add(k):cls.delete(k),!!v)},
    querySelectorAll:()=>[], closest:()=>elem(), setAttribute:noop, focus:noop,
    setSelectionRange(a,b){this.sel=[a,b];}};
};
const els = Object.fromEntries(['ta','send','thumbs','warn','app','file','phoneList','phoneKeyboard'].map(k=>['#'+k,elem(k==='app'?['in']:[])]));
const $ = k => els[k], ICON={up:'↑', stop:'■'}, localStorage={getItem:()=>null,setItem:noop};
const document={hidden:false,addEventListener:noop,querySelector:()=>null,documentElement:elem()};
const addEventListener=noop, setInterval=noop, requestAnimationFrame=noop;
let isPhone = false;
const coarsePhone=()=>isPhone, pending={}, lastYou={}, loadThread=noop, loadSessions=async()=>{}, toast=noop;
let sel=5, lastKey='', posts=[], sendReceiptsSupported=true;
const api=async()=>({ok:true});
const sendApi=async body=>{posts.push(body);return {ok:true};};
""" + composer_head + """
(async () => {
  // 1. 桌面端：空框有浅灰建议时，第一次按 Enter 实体化填入输入框且不发送；第二次 Enter 才发送
  wireComposer((text) => ({text, num: 5}), null, noop);
  const ta = els['#ta'];
  ta.dataset.ghost = '查一下仓库里的几个文件';
  ta.placeholder = '查一下仓库里的几个文件';
  let prevented = false;
  ta.onkeydown({key: 'Enter', preventDefault() { prevented = true; }});
  assert.equal(prevented, true);
  assert.equal(ta.value, '查一下仓库里的几个文件');
  assert.deepEqual(ta.sel, [ta.value.length, ta.value.length]);
  assert.equal(posts.length, 0, 'first Enter must materialize ghost text without sending');
  ta.onkeydown({key: 'Enter', preventDefault: noop});
  await new Promise(r => setTimeout(r, 10));
  assert.equal(posts.length, 1);
  assert.equal(posts[0].text, '查一下仓库里的几个文件');
  assert.equal(ta.dataset.ghost, undefined);

  // 2. 手机端：Enter 本来是换行，但空框有浅灰建议时同样优先实体化填入
  isPhone = true;
  wireComposer((text) => ({text, num: 5}), null, noop);
  ta.value = '';
  ta.dataset.ghost = '按这个方案改';
  let mobilePrevented = false;
  ta.onkeydown({key: 'Enter', preventDefault() { mobilePrevented = true; }});
  assert.equal(mobilePrevented, true);
  assert.equal(ta.value, '按这个方案改');
  console.log('GHOST_OK');
})().catch(e => { console.error(e); process.exitCode = 1; });
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "GHOST_OK" in out


def test_mobile_table_and_new_opening_layout_guards():
    theme = (APP_DIR / "theme.css").read_text(encoding="utf-8")
    base = (APP_DIR / "base.css").read_text(encoding="utf-8")
    new_js = (APP_DIR / "new.js").read_text(encoding="utf-8")
    assert ".newv.is-opening > :not(.opening){display:none!important}" in base
    assert "view?.classList.add('is-opening')" in new_js
    assert "view?.classList.remove('is-opening')" in new_js
    assert ".cl .md table{width:max-content;min-width:100%" in theme
    assert ".cl .md td code{white-space:nowrap}" in theme
    quota_js = (APP_DIR / "quota.js").read_text(encoding="utf-8")
    assert 'class="usage-num' in quota_js
    assert ".head .usage-num{" in theme
    assert "calc(72px + var(--kb,0px) + env(safe-area-inset-bottom))" in base
    html = app_html("/yuanchuang")
    assert re.search(r'href="/yuanchuang/_x/icon\.png\?v=[0-9a-f]{8}"', html)


def test_blockquote_copy_button_renders_and_copies_clean_text():
    core_js = (APP_DIR / "core.js").read_text(encoding="utf-8")
    load_js = (APP_DIR / "thread-load.js").read_text(encoding="utf-8")
    md_block = core_js[core_js.index("const CALLOUT_LABELS"):core_js.index("// 数学公式按需懒加载")]
    click_block = load_js[:load_js.index("function copyBtn(")]
    program = """
const assert = require('node:assert/strict');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
""" + md_block + """
const html = md('> 谢谢纪老师理解！\\n> 后面重点做 AI 教学。');
assert.match(html, /^<blockquote><div class="bq-acts">.*class="ib bq-reset".*class="ib bq-edit".*class="ib cpy".*<\\/div><div class="bq-bd">谢谢纪老师理解！<br>后面重点做 AI 教学。<\\/div><\\/blockquote>$/);
const callout = md('> [!TIP] 小贴士\\n> 内容');
assert.match(callout, /class="callout callout-tip"/);
assert.equal(callout.includes('bq-bd'), false);

let copied = [];
let handler = null;
const makeClassList = () => {
  const set = new Set();
  return {
    add: (...xs) => xs.forEach(x => set.add(x)),
    remove: (...xs) => xs.forEach(x => set.delete(x)),
    toggle: (x, force) => (force === undefined ? (set.has(x) ? (set.delete(x), false) : (set.add(x), true)) : (force ? set.add(x) : set.delete(x), !!force)),
    contains: x => set.has(x),
  };
};
const created = [];
const document = {
  addEventListener: (ev, fn) => { if (ev === 'click') handler = fn; },
  createElement: tag => {
    const el = {
      tagName: tag.toUpperCase(),
      value: '',
      style: {},
      scrollHeight: 68,
      attrs: {},
      setAttribute(k, v) { this.attrs[k] = v; },
      focus() { this.focused = true; },
      remove() { this.removed = true; if (this.parent) this.parent._ta = null; },
    };
    created.push(el);
    return el;
  },
};
const copyBtn = (b, text) => copied.push(text);
""" + click_block + """
// 1. 直接复制未修改引用卡片
const bd = {
  innerHTML: '谢谢纪老师理解！<br><b>后面</b>重点做 AI 教学。',
  innerText: '谢谢纪老师理解！\\n后面重点做 AI 教学。\\n',
  textContent: '谢谢纪老师理解！\\n后面重点做 AI 教学。',
  hidden: false,
  classList: makeClassList(),
};
const editBtn = {
  dataset: { tip: '编辑' },
  attrs: {},
  classList: makeClassList(),
  setAttribute(k, v) { this.attrs[k] = v; },
  closest: sel => sel === '.bq-edit' ? editBtn : sel === 'blockquote' ? bqBox : null,
};
const resetBtn = {
  hidden: true,
  classList: makeClassList(),
  closest: sel => sel === '.bq-reset' ? resetBtn : sel === 'blockquote' ? bqBox : null,
};
const cpyBtn = {
  closest: sel => sel === '.cpy' ? cpyBtn : sel === '.cw, details.code, blockquote' ? bqBox : null,
};
const bqBox = {
  classList: makeClassList(),
  _ta: null,
  appendChild(el) { el.parent = this; this._ta = el; },
  querySelector: sel => sel === '.bq-bd' ? bd : sel === '.bq-ta' ? bqBox._ta : sel === '.bq-edit' ? editBtn : sel === '.bq-reset' ? resetBtn : null,
};
handler({ target: cpyBtn, preventDefault() {}, stopPropagation() {} });
assert.deepEqual(copied, ['谢谢纪老师理解！\\n后面重点做 AI 教学。']);

// 2. 点击编辑 -> 原框修改 -> 编辑态直接点复制
handler({ target: editBtn, preventDefault() {}, stopPropagation() {} });
assert.equal(bqBox.classList.contains('bq-editing'), true);
assert.equal(bd.hidden, true);
assert.equal(editBtn.dataset.tip, '完成');
assert.equal(resetBtn.hidden, true);
const ta = bqBox._ta;
assert.ok(ta && ta.focused);
assert.equal(ta.value, '谢谢纪老师理解！\\n后面重点做 AI 教学。');

ta.value = '谢谢陈老师理解！\\n下周重点打磨 AI 课程。\\n';
ta.oninput();
assert.equal(bqBox.classList.contains('bq-dirty'), true);
assert.equal(resetBtn.hidden, false);
handler({ target: cpyBtn, preventDefault() {}, stopPropagation() {} });
assert.equal(copied.at(-1), '谢谢陈老师理解！\\n下周重点打磨 AI 课程。');

// 3. 退出编辑后保留修改结果，再次复制仍为修改稿
ta.onkeydown({ key: 'Escape', preventDefault() {} });
assert.equal(bqBox.classList.contains('bq-editing'), false);
assert.equal(bqBox._ta, null);
assert.equal(bd.hidden, false);
assert.equal(bd.classList.contains('bq-edited'), true);
assert.equal(bd.textContent, '谢谢陈老师理解！\\n下周重点打磨 AI 课程。\\n');
bd.innerText = bd.textContent;
handler({ target: cpyBtn, preventDefault() {}, stopPropagation() {} });
assert.equal(copied.at(-1), '谢谢陈老师理解！\\n下周重点打磨 AI 课程。');

// 4. 点恢复原文 -> 恢复原始富文本与干净状态
handler({ target: resetBtn, preventDefault() {}, stopPropagation() {} });
assert.equal(bqBox.classList.contains('bq-dirty'), false);
assert.equal(resetBtn.hidden, true);
assert.equal(bd.classList.contains('bq-edited'), false);
assert.equal(bd.innerHTML, '谢谢纪老师理解！<br><b>后面</b>重点做 AI 教学。');

// 5. 代码块复制不受影响
const codeBox = {
  querySelector: sel => sel === 'pre' ? { textContent: 'echo hi' } : null,
};
const codeBtn = { closest: sel => sel === '.cpy' ? codeBtn : sel === '.cw, details.code, blockquote' ? codeBox : null };
handler({ target: codeBtn, preventDefault() {}, stopPropagation() {} });
assert.equal(copied.at(-1), 'echo hi');
console.log('BQ_COPY_OK');
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "BQ_COPY_OK" in out
    theme = (APP_DIR / "theme.css").read_text(encoding="utf-8")
    boot_js = (APP_DIR / "boot.js").read_text(encoding="utf-8")
    assert "border-left:0;background:var(--code-bg);box-shadow:inset 0 0 0 1px var(--card-border)" in theme
    assert ".cl .md blockquote.bq-editing{" in theme
    assert "#col blockquote.bq-editing" in load_js
    assert "dock.querySelector('.quick:not([hidden]), .composer') || dock" in boot_js
    assert "html:not(.ipad) #newBtn{display:none}" in theme
    assert "html:not(.ipad) .side .fab{" in theme
    assert "html.ipad #newBtn{display:none}" in theme
    assert "html.ipad .side .fab{" in theme
    nav_js = (APP_DIR / "nav.js").read_text(encoding="utf-8")
    assert '<div class="head-right"><button class="icon-btn head-new" id="headNew"' in nav_js
    assert 'id="headNew"' in nav_js and nav_js.index('id="headNew"') < nav_js.index('id="usageBox"')
    assert "!['running', 'queued'].includes(s.status) && (s.unread || s.suggest)" in nav_js
    assert ".head-right{display:inline-flex;align-items:center;gap:6px" in theme
    assert "height:44px!important;min-height:44px!important" in theme
    assert ".live .lh .spin{display:none}" in theme


def test_delivery_tags_do_not_infer_start_from_age():
    js = (APP_DIR / "thread.js").read_text()
    assert "没开工" not in js
    program = js[js.index("function deliveryTag("):js.index("function renderThread(")] + """
const assert = require('node:assert/strict');
const msg = {pending:true, age:600, text:'补充要求'};
const live = {live:{request:'原始任务'}};
assert.equal(deliveryTag({cached:true}, msg, true, false), '');
assert.equal(deliveryTag({}, msg, false, true), '');
assert.equal(deliveryTag({}, msg, false, false), '已送到');
assert.equal(deliveryTag(live, msg, true, true), '排队中');
assert.equal(deliveryTag(live, msg, false, false), '插话');
assert.equal(deliveryTag(live, msg, false, true), '');
"""
    subprocess.run(["node", "-e", program], check=True)


def test_seamless_reconnect_grace_and_no_activity_pill():
    app_html = (APP_DIR.parent / "app.html").read_text(encoding="utf-8")
    picker_js = (APP_DIR / "picker.js").read_text(encoding="utf-8")
    theme_css = (APP_DIR / "theme.css").read_text(encoding="utf-8")
    nav_js = (APP_DIR / "nav.js").read_text(encoding="utf-8")
    boot_js = (APP_DIR / "boot.js").read_text(encoding="utf-8")
    load_js = (APP_DIR / "thread-load.js").read_text(encoding="utf-8")

    assert 'id="activity"' not in picker_js
    assert "#activity:not([hidden])" not in theme_css
    assert "最近活动" not in load_js
    assert 'class="conn on" id="conn"' in app_html

    events_block = nav_js[nav_js.index("// 实时推送："):nav_js.index("function showThought(")]
    resume_block = boot_js[boot_js.index("function resumeConnection("):boot_js.index("addEventListener('online'")]
    silence_block = load_js[load_js.index("function tickSilence("):load_js.index("// 看过的对话记在本机")]

    program = """
const assert = require('node:assert/strict');
let now = 100000;
Date.now = () => now;
const timers = new Map();
let nextTimerId = 1;
global.setTimeout = (fn, ms) => { const id = nextTimerId++; timers.set(id, {fn, at: now + ms}); return id; };
global.clearTimeout = id => { timers.delete(id); };
const advance = ms => {
  const target = now + ms;
  while (true) {
    let pick = null;
    for (const [id, t] of timers.entries()) {
      if (t.at <= target && (!pick || t.at < pick.at)) pick = {id, ...t};
    }
    if (!pick) break;
    timers.delete(pick.id);
    now = pick.at;
    pick.fn();
  }
  now = target;
};

const classes = new Set();
global.document = {
  hidden: false,
  documentElement: {
    classList: {
      add: c => classes.add(c),
      remove: c => classes.delete(c),
      contains: c => classes.has(c),
    }
  },
  querySelector: () => null,
};
global.$ = () => null;
Object.defineProperty(global, 'navigator', { value: { onLine: true }, configurable: true });
let sel = 7, connState = 'on', offlineState = false, sessionsLoads = 0, threadLoads = 0;
const setConn = st => { connState = st; };
const setOffline = off => { offlineState = off; setConn(off ? 'off' : 'on'); };
const loadSessions = () => { sessionsLoads++; };
const loadThread = () => { threadLoads++; };

const createdStreams = [];
class FakeEventSource {
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.closed = false;
    this.listeners = {};
    createdStreams.push(this);
  }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  emit(type, data) { for (const fn of this.listeners[type] || []) fn({data: JSON.stringify(data)}); }
  close() { this.closed = true; this.readyState = 2; }
}
global.EventSource = FakeEventSource;
""" + events_block + "\n" + resume_block + "\n" + silence_block + """
// 1. 首次建连在 3.5 秒宽限期内不显示重连提示，连上后保持干净
connectEvents();
assert.equal(createdStreams.length, 1);
assert.equal(classes.has('stream-reconnecting'), false);
assert.equal(connState, 'on');
advance(200);
createdStreams[0].readyState = 1;
createdStreams[0].onopen();
assert.equal(esOk, true);
assert.equal(classes.has('stream-reconnecting'), false);
assert.equal(sessionsLoads, 1);
assert.equal(threadLoads, 1);

// 2. 切后台主动温和关闭旧连接，不闪烁重连状态
document.hidden = true;
pauseEvents();
assert.equal(createdStreams[0].closed, true);
assert.equal(classes.has('stream-reconnecting'), false);
assert.equal(es, null);

// 3. 切回前台立刻强制新建连接，短时内连上全程无提示且不重复刷快照
document.hidden = false;
resumeConnection(true);
assert.equal(createdStreams.length, 2);
assert.equal(classes.has('stream-reconnecting'), false);
assert.equal(sessionsLoads, 2);
assert.equal(threadLoads, 2);
advance(250);
createdStreams[1].readyState = 1;
createdStreams[1].onopen();
assert.equal(esOk, true);
assert.equal(sessionsLoads, 2);
assert.equal(threadLoads, 2);

// 4. 半开僵尸连接：表面 readyState=1 但超过 25 秒无心跳时自动强制重建
advance(26000);
tickSilence();
assert.equal(createdStreams.length, 3);
assert.equal(createdStreams[1].closed, true);

// 5. 真正断线超过 3.5 秒才如实展示重连状态，并自动退避重试
createdStreams[2].readyState = 2;
createdStreams[2].onerror();
assert.equal(classes.has('stream-reconnecting'), false);
advance(1600);
assert.equal(createdStreams.length, 4);
assert.equal(classes.has('stream-reconnecting'), false);
advance(2000);
assert.equal(classes.has('stream-reconnecting'), true);
assert.equal(connState, 'wait');
createdStreams[3].readyState = 1;
createdStreams[3].onopen();
assert.equal(classes.has('stream-reconnecting'), false);
assert.equal(connState, 'on');
console.log('SEAMLESS_RECONNECT_OK');
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "SEAMLESS_RECONNECT_OK" in out


def test_picker_exposes_ultra_and_astra_persistent_mode():
    picker_js = (APP_DIR / "picker.js").read_text(encoding="utf-8")
    theme_css = (APP_DIR / "theme.css").read_text(encoding="utf-8")
    assert "repeat(var(--en,5),minmax(0,1fr))" in theme_css
    assert ".mp-persist.on{" in theme_css
    assert "['ultra', '极限']" in picker_js and "['persistent', '持续']" in picker_js
    assert "持续工作" in picker_js

    program = """
const assert = require('node:assert/strict');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ICON = { chev: '<i></i>', plus: '', back: '', up: '' };
const engKey = e => e === 'gpt' ? 'gpt' : e === 'gemini' ? 'gemini' : '';
const modelLimits = () => [];
const limits = [], limitsGpt = [], limitsGemini = [];
const me = { role: 'admin' };
const codexModels = [['gpt-6.2-sol', 'GPT-6.2 Sol'], ['gpt-6.3-astra', 'GPT-6.3 Astra']];
const codexEfforts = {
  'gpt-6.2-sol': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'],
  'gpt-6.3-astra': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'],
};
const geminiModels = [['gemini-4-neon', 'Gemini 4 Neon']];
const geminiDefault = 'gemini-4-neon';
let lastHtml = '';
const mpw = {
  set innerHTML(v) { lastHtml = v; },
  querySelector: () => null,
};
global.$ = sel => sel === '#mpw' ? mpw : sel === '#mp' ? { onclick: null } : null;
global.window = { addEventListener() {}, visualViewport: null };
global.document = { addEventListener() {} };
global.requestAnimationFrame = fn => fn();
global.getComputedStyle = () => ({ position: 'absolute' });
global.innerWidth = 390; global.innerHeight = 844;
""" + picker_js + """
const initial = newChatModel(me);
assert.deepEqual(initial, {model: 'gpt', engine_model: 'gpt-6.3-astra', effort: 'medium'});
renderModel(initial, () => {}, true);
assert.ok(lastHtml.includes('<span class="mp-main">Astra</span><span class="mp-sub">中</span>'));
assert.deepEqual(newChatModel({role: 'user', default_model: 'opus', default_effort: 'high'}),
                 {model: 'opus', effort: 'high'});
const astra = codexModels.pop();
assert.deepEqual(newChatModel(me), {model: 'auto', effort: ''});
codexModels.push(astra);
mpOpen = true;
// 1. GPT-6.3 Astra: 6-stop rail (含极限) + 持续工作行
renderModel({ model: 'gpt', engine_model: 'gpt-6.3-astra', effort: 'persistent' }, () => {}, false);
assert.match(lastHtml, /style="--en:6"/);
assert.match(lastHtml, /data-e="ultra">极限</);
assert.match(lastHtml, /class="mp-persist on"/);
assert.match(lastHtml, /<span class="mp-sub">持续<\\/span>/);

// 2. GPT-6.2 Sol: 6-stop rail (含极限), 不显示持续工作行
renderModel({ model: 'gpt', engine_model: 'gpt-6.2-sol', effort: 'ultra' }, () => {}, false);
assert.match(lastHtml, /style="--en:6"/);
assert.match(lastHtml, /data-e="ultra">极限</);
assert.equal(lastHtml.includes('mp-persist'), false);

// 3. Gemini: 5-stop rail (到最高), 不显示极限与持续工作
renderModel({ model: 'gemini', engine_model: 'gemini-4-neon', effort: 'high' }, () => {}, false);
assert.match(lastHtml, /style="--en:5"/);
assert.equal(lastHtml.includes('data-e="ultra"'), false);
assert.equal(lastHtml.includes('mp-persist'), false);
modelOpts = [['opus','Claude Opus 5.5'], ['haiku','Claude Haiku 5.5'], ['sonnet','Claude Sonnet 5.5'], ['fable','Claude Fable 5.2'], ['gpt','GPT']];
limits.push({name:'5 小时',pct:23}, {name:'本周',pct:45}, {name:'本周 Fable',pct:93});
renderModel({model:'opus', effort:'medium'}, () => {}, false);
assert.deepEqual(Array.from(lastHtml.matchAll(/data-m="([a-z]+)"/g), m => m[1]), ['sonnet','opus','fable']);
assert.ok(lastHtml.includes('Fable 93%') && !lastHtml.includes('Haiku'));
assert.ok(!lastHtml.includes('data-e="ultra"'));
console.log('PICKER_PERSISTENT_OK');
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "PICKER_PERSISTENT_OK" in out


def test_push_notification_click_not_hijacked_by_current_hash():
    nav_src = (APP_DIR / "nav.js").read_text(encoding="utf-8")
    boot_src = (APP_DIR / "boot.js").read_text(encoding="utf-8")
    notice_src = nav_src[nav_src.index("// 点手机通知进来"):nav_src.index("// 手机通知：")]
    shortcut_src = boot_src[boot_src.index("let appReady = false"):boot_src.index("// 手机/窄屏首次进入的智能默认落地页")]
    vis_start = boot_src.rindex("document.addEventListener('visibilitychange'")
    vis_end = boot_src.index("// 键盘：⌘K")
    vis_src = boot_src[vis_start:vis_end]

    program = """
const assert = require('node:assert/strict');
let sel = 990;
let inNewView = false;
let hasFeed = true;
let drawerClosed = 0;
let resumeCalls = [];
let openedSessions = [];
let openedNew = 0;
let lastAct = 0;
const listeners = { doc: {}, win: {}, sw: {} };
const cacheMap = new Map();
global.caches = {
  async open() {
    return {
      async match(k) { return cacheMap.has(k) ? { async text() { return cacheMap.get(k); } } : undefined; },
      async delete(k) { cacheMap.delete(k); },
    };
  },
};
global.location = { pathname: '/_x/', search: '', hash: '#s990' };
global.history = {
  state: { s: 990 },
  replaceState(st, _, url) {
    this.state = st;
    if (typeof url === 'string') {
      const idx = url.indexOf('#');
      global.location.hash = idx >= 0 ? url.slice(idx) : '';
      const q = url.indexOf('?');
      global.location.search = q >= 0 ? url.slice(q, idx >= 0 ? idx : undefined) : '';
    }
  },
};
const navigator = {
  serviceWorker: {
    addEventListener(ev, fn) { listeners.sw[ev] = fn; },
  },
};
global.document = {
  hidden: false,
  documentElement: { classList: { contains: () => false } },
  querySelector(s) { return s === '#main .newv' ? (inNewView ? {} : null) : null; },
  addEventListener(ev, fn) { listeners.doc[ev] = fn; },
};
global.addEventListener = (ev, fn) => { listeners.win[ev] = fn; };
const $ = s => {
  if (s === '#feed') return hasFeed ? {} : null;
  if (s === '#app') return { classList: { contains: () => true } };
  return null;
};
const isSinglePane = () => true;
const closeDrawer = () => { drawerClosed++; };
const presence = () => {};
const pauseEvents = () => {};
const resumeConnection = withThread => { resumeCalls.push(withThread); };
const loadSessions = async () => {};
const openNew = () => { inNewView = true; sel = null; history.replaceState({ n: 1 }, '', '#new'); openedNew++; };
const openSession = num => {
  inNewView = false;
  sel = num;
  history.replaceState({ s: num }, '', '#s' + num);
  openedSessions.push(num);
};
""" + notice_src + "\n" + shortcut_src + "\n" + vis_src + """
(async () => {
  appReady = true;

  // 场景 1a：当前停在 #s990，点击 #1015 通知回来（visibilitychange 先到，postMessage 后到）
  cacheMap.set('/_x/__open', '1015');
  await listeners.doc.visibilitychange();
  assert.deepEqual(openedSessions, [1015]);
  assert.equal(sel, 1015);
  assert.equal(cacheMap.has('/_x/__open'), false);
  assert.deepEqual(resumeCalls, [false]);
  // 随后 SW postMessage 到达同一个 1015，不应重复重绘
  listeners.sw.message({ data: { open: 1015 } });
  assert.deepEqual(openedSessions, [1015]);

  // 场景 1b：当前停在 #s1015，点击 #1020 通知回来（postMessage 先到，visibilitychange 后到）
  openedSessions = []; resumeCalls = [];
  cacheMap.set('/_x/__open', '1020');
  listeners.sw.message({ data: { open: 1020 } });
  await listeners.doc.visibilitychange();
  assert.deepEqual(openedSessions, [1020]);
  assert.equal(sel, 1020);
  assert.equal(location.hash, '#s1020');

  // 场景 2：当前停在新对话页 #new，点击 #1025 通知回来，不被 #new 拦截
  openedSessions = []; resumeCalls = [];
  openNew();
  cacheMap.set('/_x/__open', '1025');
  await listeners.doc.visibilitychange();
  assert.deepEqual(openedSessions, [1025]);
  assert.equal(sel, 1025);

  // 场景 3：普通切回前台（无通知、无快捷指令），不误重开当前对话 #1025
  openedSessions = []; resumeCalls = [];
  await listeners.doc.visibilitychange();
  assert.deepEqual(openedSessions, []);
  assert.deepEqual(resumeCalls, [true]);

  // 场景 4：快捷指令唤醒到新对话 #s1030（无通知）
  openedSessions = []; resumeCalls = [];
  location.hash = '#s1030';
  await listeners.doc.visibilitychange();
  await Promise.resolve();
  assert.deepEqual(openedSessions, [1030]);
  assert.equal(sel, 1030);
  assert.deepEqual(resumeCalls, [false]);

  console.log('NOTICE_OPEN_OK');
})().catch(e => { console.error(e); process.exit(1); });
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "NOTICE_OPEN_OK" in out


def test_chatgpt_header_title_and_composer_model_picker():
    nav_js = (APP_DIR / "nav.js").read_text(encoding="utf-8")
    new_js = (APP_DIR / "new.js").read_text(encoding="utf-8")
    picker_js = (APP_DIR / "picker.js").read_text(encoding="utf-8")
    theme_css = (APP_DIR / "theme.css").read_text(encoding="utf-8")

    # 顶栏放会话名，模型选择器移进输入框（对话页与新对话页一致）
    assert 'id="headTitle"' in nav_js and "rowMenu(num)" in nav_js
    assert '<span class="mpw" id="mpw"></span>' not in nav_js
    assert '<span class="mpw" id="mpw"></span>' not in new_js
    assert '<span class="mpw" id="mpw"></span>' in picker_js
    assert ".head-title{" in theme_css and ".composer .mp{" in theme_css

    program = """
const assert = require('node:assert/strict');
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const ICON = { chev: '<i></i>', plus: '+', back: '<', up: '^', down: 'v' };
const engKey = e => e === 'gpt' ? 'gpt' : e === 'gemini' ? 'gemini' : '';
const limits = [], limitsGpt = [], limitsGemini = [];
const me = { role: 'admin' };
const codexModels = [['gpt-6.3-astra', 'GPT-6.3 Astra']];
const codexEfforts = { 'gpt-6.3-astra': ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent'] };
const geminiModels = [['gemini-4-neon', 'Gemini 4 Neon']];
const geminiDefault = 'gemini-4-neon';
let sel = 9;
const sessions = [{ num: 9, name: '多窗口支持', engine: 'gemini', status: 'idle', cwd: '/Users/demo/Projects/anzhuo' }];
const headTitleText = { textContent: '旧标题' };
const hst = { className: '', textContent: '' };
const mainEl = { dataset: {}, getBoundingClientRect: () => ({ left: 300, right: 1200, top: 0, bottom: 800 }) };
global.$ = s => s === '#main' ? mainEl : s === '#hst' ? hst : s === '#headTitle .ht-text' ? headTitleText : null;
global.window = { addEventListener() {}, visualViewport: { offsetTop: 0, height: 800, addEventListener() {} } };
global.document = { addEventListener() {} };
global.requestAnimationFrame = fn => fn();
global.getComputedStyle = () => ({ position: 'absolute' });
global.innerWidth = 1200; global.innerHeight = 800;
""" + picker_js + """
// 1. 对话页与新对话页的 composerHTML 均内置 #mpw
assert.ok(composerHTML('说点什么…').includes('<span class="mpw" id="mpw"></span>'));
assert.ok(composerHTML('有问题，随时说', {home: true}).includes('<span class="mpw" id="mpw"></span>'));

// 2. headStatus 同步更新顶栏会话名
headStatus();
assert.equal(headTitleText.textContent, '多窗口支持');

// 3. 输入框内模型弹层向上展开并贴右对齐
const menu = {
  scrollHeight: 300,
  dataset: {},
  style: {},
  closest: sel => sel === '.composer' ? {} : sel === '.main' ? { querySelector: () => ({ getBoundingClientRect: () => ({ bottom: 54 }) }) } : null,
  parentElement: { getBoundingClientRect: () => ({ left: 980, right: 1080, top: 730, bottom: 766 }) },
};
fitModelMenu(menu);
assert.equal(menu.dataset.dir, 'up');
assert.equal(menu.style.bottom, 'calc(100% + 14px)');
assert.equal(menu.style.top, 'auto');
assert.equal(menu.style.left, '-236px');
console.log('CHATGPT_LAYOUT_OK');
"""
    out = subprocess.check_output([shutil.which("node"), "-e", program], text=True)
    assert "CHATGPT_LAYOUT_OK" in out


def test_chatgpt_sidebar_collapsible_search_and_hidden_timestamps():
    html = app_html("")
    list_js = (APP_DIR / "list.js").read_text(encoding="utf-8")
    boot_js = (APP_DIR / "boot.js").read_text(encoding="utf-8")
    theme_css = (APP_DIR / "theme.css").read_text(encoding="utf-8")

    # 顶栏保留放大镜按钮，搜索改为独立搜索层（侧栏内不再嵌搜索框，列表始终隐藏时间戳）
    assert 'id="findBtn"' in html
    assert 'id="searchOverlay"' in html and 'id="searchRecent"' in html and 'id="searchList"' in html and 'id="searchClose"' in html
    side_html = html.split("</aside>", 1)[0]
    assert 'id="q"' not in side_html
    assert "function openSearch(" in list_js and "function closeSearch(" in list_js and "function isSearchOpen(" in list_js
    assert "function saveRecentSearch(" in list_js and "shit-badge" in list_js
    assert "openSearch(true)" in boot_js
    assert ".side #list .item .tm{display:none!important}" in theme_css
    assert ".search-overlay{" in theme_css and ".search-panel{" in theme_css

    # 侧栏移除“协作成果”入口，选中态为 ChatGPT 风格无边框中性灰，课程行与对话行等高
    course_js = Path("src/anzhuo/extensions/course/static/course.js").read_text(encoding="utf-8")
    assert "协作成果" not in course_js
    assert ".side .item.sel{\n  background:#ebebeb!important;\n  box-shadow:none!important;" in theme_css
    assert "html:not(.ipad) .side .ccard{min-height:36px!important}" in theme_css

    # 对标 ChatGPT iOS 2026 侧栏：底部双胶囊 Dock（左新对话 + 右搜索/设置液态玻璃）、顶栏无框纯文字额度、毛玻璃景深绽放转场
    assert 'class="side-dock"' in side_html and 'class="side-dock-glass"' in side_html
    assert side_html.index('id="quota"') < side_html.index('id="projBar"')
    assert side_html.index('id="fab"') < side_html.index('id="findBtn"') < side_html.index('id="moreBtn"')
    assert ".app .side .brand .quota-row .qbar{display:none!important}" in theme_css
    assert ".app:not(.in) .main{" in theme_css and "filter:blur(22px)!important;" in theme_css
    nav_js = (APP_DIR / "nav.js").read_text(encoding="utf-8")
    assert "setImp(main, 'filter', `blur(${(22 * k).toFixed(1)}px)`)" in nav_js

    # 输入框直达系统原生态附件选择（避免 iOS 弹出两层菜单）与横向缩略图预览条
    picker_js = (APP_DIR / "picker.js").read_text(encoding="utf-8")
    assert 'id="attachMenu"' not in picker_js
    assert '<input type="file" multiple id="file" hidden>' in picker_js
    assert ".composer .thumbs .thumb-img{" in theme_css
