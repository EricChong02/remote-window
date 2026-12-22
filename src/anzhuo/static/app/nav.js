// 历史只留一层：列表 → 某个对话。已经在对话（或新对话页）里再切到别的，就替换当前这一层，返回一次就回到列表
// iPhone / iPad（Safari 与主屏幕 App）上调用 pushState 会激活 WebKit 原生截屏右滑返回，
// 既会和页内跟手右滑叠加出两层列表，松手后 popstate 还会再播一次动画导致卡顿；
// 因此在 iOS / iPadOS 上始终用 replaceState，由页内 1:1 实时跟手右滑与返回键统一接管。
const isAppleTouch = () => /iPhone|iPad|iPod/.test(navigator.userAgent || '')
  || (/Macintosh/.test(navigator.userAgent || '') && navigator.maxTouchPoints > 1);
function navTo(state, hash) {
  if (isAppleTouch()) { history.replaceState(state, '', hash); return; }
  const st = history.state;
  if (st && (st.s || st.n || st.a)) history.replaceState(state, '', hash); else history.pushState(state, '', hash);
}
const isSinglePane = () => matchMedia('(max-width:820px), (pointer:coarse) and (max-height:500px)').matches
  || (document.documentElement.classList.contains('ipad') && innerWidth < 1000);
let navAnimTimer = 0, navAnimating = false, sideDeferred = false, eventsDeferred = false, threadDeferred = null, skipNextPopAnim = false;
function syncSideSelection(num) {
  let found = false;
  document.querySelectorAll('#list .item.sel').forEach(el => { if (+el.dataset.n !== num) el.classList.remove('sel'); });
  if (num) {
    const target = document.querySelector(`#list .item[data-n="${num}"]`);
    if (target) {
      target.classList.add('sel');
      target.classList.remove('unread');
      found = true;
    }
  }
  return found;
}
function beginNavAnim(ms = 340) {
  if (!isSinglePane() || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const app = $('#app'); if (!app) return;
  navAnimating = true;
  app.classList.add('nav-anim');
  clearTimeout(navAnimTimer);
  navAnimTimer = setTimeout(endNavAnim, ms);
}
function endNavAnim() {
  clearTimeout(navAnimTimer); navAnimTimer = 0;
  if (!navAnimating) return;
  navAnimating = false;
  $('#app')?.classList.remove('nav-anim');
  if (sideDeferred) { sideDeferred = false; renderSideNow(); }
  if (threadDeferred) { const apply = threadDeferred; threadDeferred = null; apply(); }
  if (eventsDeferred) { eventsDeferred = false; connectEvents(); }
}
function scheduleConnectEvents() {
  if (navAnimating) { eventsDeferred = true; return; }
  setTimeout(connectEvents);
}
$('#main')?.addEventListener('transitionend', e => {
  if (e.target === $('#main') && e.propertyName === 'transform') endNavAnim();
});
let searchHit = null;
let feedScroll = null;
const scrollGap = el => el.scrollHeight - el.clientHeight - el.scrollTop;

function wireFeedScroll(feed, initialTop) {
  const col = $('#col'), jump = $('#jump');
  const dock = $('#main .dock'), ta = $('#ta'), box = $('#main .composer'), thumbs = $('#thumbs'), warn = $('#warn');
  let top = 0, reading = null, touchY, dockHeld = false, scrollRaf = 0;
  const processReading = () => col.querySelector('.live .plist[data-reading="1"]');
  // 往上翻着看回复时，空着的输入框缩成一条细条，点一下或回到底部就恢复。进出用不同的距离，免得输入条变矮又触发恢复来回跳
  const fitDock = () => {
    if (!dock || !ta) return;
    const activeInBox = !!(box && box.contains(document.activeElement));
    const idle = !ta.value && !activeInBox && !dockHeld && !document.querySelector('.wmenu, .mmenu') && (!thumbs || thumbs.hidden) && (!warn || warn.hidden) && !$('#send .spin');
    const wantSlim = !stick && idle && scrollGap(feed) > (dock.classList.contains('slim') ? 120 : 240);
    if (dock.classList.contains('slim') !== wantSlim) dock.classList.toggle('slim', wantSlim);
  };
  const updateJump = () => {
    turns.update();
    const on = !stick && (feed.scrollHeight - feed.clientHeight > 4 || !!processReading());
    if (jump.classList.contains('on') !== on) jump.classList.toggle('on', on);
    fitDock();
  };
  // 记住正在读的消息及它在屏幕上的位置（二分查找避免每帧 O(N) 强制回流）。上方内容增高后，原来的 scrollTop 会指向别处。
  const remember = () => {
    reading = null;
    if (stick) return;
    const children = col.children, n = children.length;
    if (!n) return;
    const line = feed.getBoundingClientRect().top + 24;
    let lo = 0, hi = n - 1, hitIdx = -1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      if (children[mid].getBoundingClientRect().bottom > line) { hitIdx = mid; hi = mid - 1; }
      else lo = mid + 1;
    }
    if (hitIdx < 0) return;
    let row = null;
    for (let i = hitIdx; i < n; i++) { if (children[i].dataset.message) { row = children[i]; break; } }
    if (!row) return;
    const body = row.querySelector(':scope > .md');
    const inBody = body && body.getBoundingClientRect().top <= line;
    reading = {key: row.dataset.message, body: inBody, y: (inBody ? body : row).getBoundingClientRect().top};
  };
  const setTop = y => {
    feed.scrollTop = y;
    top = feed.scrollTop;
    remember();
    updateJump();
  };
  const pause = () => { if (stick) { stick = false; remember(); updateJump(); } };
  const resumeAtEnd = () => {
    if (scrollGap(feed) < 4 && !processReading()) {
      stick = true;
      remember();
      updateJump();
    }
  };
  const sync = () => {
    const max = Math.max(0, feed.scrollHeight - feed.clientHeight);
    const current = Math.max(0, Math.min(feed.scrollTop, max));
    const previous = Math.min(top, max);
    if (current === previous) return;   // 由重画、图片或输入条高度变化引起的滚动不恢复跟随
    if (current < previous) stick = false;
    else resumeAtEnd();
    top = current;
    remember();
    updateJump();
  };
  const syncOnScroll = () => {
    if (scrollRaf) return;
    scrollRaf = requestAnimationFrame(() => { scrollRaf = 0; if (feed.isConnected) sync(); });
  };
  const restore = () => {
    if (stick) { setTop(feed.scrollHeight); return; }
    const row = reading && col.querySelector(`[data-message="${CSS.escape(reading.key)}"]`);
    const el = reading?.body ? row?.querySelector(':scope > .md') : row;
    if (!el) { setTop(top); return; }
    feed.scrollTop += el.getBoundingClientRect().top - reading.y;
    top = feed.scrollTop;
    updateJump();
  };
  const resized = () => { sync(); restore(); };
  const observer = new ResizeObserver(() => {
    if (feed.isConnected) resized(); else observer.disconnect();
  });
  observer.observe(col);
  feed.addEventListener('load', resized, true);
  feed.addEventListener('scroll', syncOnScroll, {passive: true});
  const releaseDock = () => { if (dockHeld) { dockHeld = false; fitDock(); } };
  feed.addEventListener('pointerdown', releaseDock, {passive: true});
  feed.addEventListener('wheel', e => { releaseDock(); if (e.deltaY < 0 && feed.scrollTop > 0) pause(); }, {passive: true});
  feed.addEventListener('touchstart', e => { touchY = e.touches[0]?.clientY; }, {passive: true});
  feed.addEventListener('touchmove', e => {
    releaseDock();
    const y = e.touches[0]?.clientY;
    if (y > touchY && feed.scrollTop > 0) pause();
    touchY = y;
  }, {passive: true});
  feed.addEventListener('keydown', e => {
    releaseDock();
    if (feed.scrollTop > 0 && ['ArrowUp', 'PageUp', 'Home'].includes(e.key)) pause();
  });
  const turns = turnNavigator(feed, col, jump, setTop, () => reading);
  jump.onclick = () => {
    turns.reset();
    dockHeld = false;
    col.querySelectorAll('.live .plist').forEach(el => { delete el.dataset.reading; el.scrollTop = el.scrollHeight; });
    stick = true;
    restore();
  };
  if (ta && box) {
    ta.addEventListener('focus', () => { dockHeld = false; dock?.classList.remove('slim'); });
    ta.addEventListener('blur', fitDock);
    // 点输入框工具栏（附件、模型等）时，textarea 会先 blur 再触发按钮 click；不能在 blur 时立刻缩回细条把按钮藏掉
    box.addEventListener('pointerdown', e => {
      if (e.target === ta || e.target.closest('#phoneKeyboard')) return;
      dockHeld = true;
      dock?.classList.remove('slim');
    });
    box.addEventListener('click', () => { if (dock?.classList.contains('slim')) ta.focus(); });
  }
  setTop(initialTop);
  const retarget = (from, to) => {
    if (reading && reading.key === from) reading.key = to;
  };
  return {turns, sync, restore, setTop, pause, resumeAtEnd, retarget};
}

function followRelay(num) {
  const feed = $('#feed'), ta = $('#ta');
  const view = feed ? {top: feed.scrollTop, stick, html: $('#col').innerHTML, draft: ta?.value || ''} : null;
  flushComposerText();
  const draft = composerDraft(String(sel));
  if (draft.text || draft.images.length || draft.files.length) {
    composerDrafts.set(String(num), draft);
    saveComposerText(String(num), draft.text);
  }
  relayWait = 0;
  openSession(num, false, view, searchHit);
}
function updateDrawerBadge() {
  const others = (typeof sessions !== 'undefined' ? sessions : []).filter(s => s.num !== sel);
  const urgent = others.some(s => ['awaiting', 'error'].includes(s.status));
  const ready = !urgent && others.some(s => !['running', 'queued'].includes(s.status) && (s.unread || s.suggest));
  const sidebarHidden = !!$('#app')?.classList.contains('sidebar-hidden');
  for (const [btn, show] of [[$('#back'), urgent || ready], [$('#workspaceToggle'), sidebarHidden && (urgent || ready)]]) {
    if (!btn) continue;
    let dot = btn.querySelector('.drawer-dot');
    if (!show) { if (dot) dot.remove(); continue; }
    if (!dot) { dot = document.createElement('i'); dot.className = 'drawer-dot'; btn.appendChild(dot); }
    dot.classList.toggle('w', urgent);
  }
}
function openSession(num, fromPop, view, hit = null, instant = false) {
  const app = $('#app'), wasIn = app.classList.contains('in');
  const single = isSinglePane();
  // 单栏下在抽屉里点了当前已打开的同一个对话：直接丝滑合上抽屉，保留滚动位置与草稿
  if (single && !wasIn && sel === num && !hit && !view && $('#feed')) {
    closeDrawer(instant);
    return;
  }
  const ae = document.activeElement;
  if (ae && single && !wasIn && $('.side')?.contains(ae)) ae.blur();
  searchHit = hit;
  partialText = ''; partialThought = ''; partialThoughtWait = false; threadDeferred = null;
  if (sel && sel !== num) presence(false);
  sel = num; lastKey = '';
  if (!fromPop) navTo({s: num}, '#s' + num);
  const s = sessions.find(x => x.num === num) || {name: '#' + num, cwd: ''};
  const main = $('#main'), ek = engKey(s.engine);
  if (ek) main.dataset.engine = ek; else delete main.dataset.engine;
  main.innerHTML = `<div class="head"><button class="icon-btn back" id="back" aria-label="打开侧栏">${ICON.drawer}</button>
      <div class="head-mid"><button type="button" class="head-title" id="headTitle" title="对话操作"><span class="ht-text">${esc(s.name || '#' + num)}</span>${ICON.chev}</button><span id="hst" hidden></span></div><div class="head-right"><button class="icon-btn head-new" id="headNew" title="新对话" aria-label="新对话">${ICON.compose}</button><button hidden class="icon-btn head-new" id="turnToggle" aria-label="翻阅提问" title="翻阅提问与目录" aria-controls="turnBar" aria-expanded="false">${ICON.list}</button><span id="usageBox"></span><span id="headActs"></span></div></div>
    <div class="feed" id="feed"><div class="col" id="col"><div class="note">读取中…</div></div></div>
    ${composerHTML('说点什么…')}`;
  $('#back').onclick = () => openDrawer();
  $('#headTitle').onclick = () => rowMenu(num);
  $('#headNew').onclick = () => openNew();
  if (instant && single) {
    app.classList.add('nav-instant');
    app.classList.add('in');
    void app.offsetWidth;
    app.classList.remove('nav-instant');
  } else {
    if (!wasIn && single) beginNavAnim(340);
    app.classList.add('in');
  }
  presence(true);
  const feed = $('#feed');
  // 刚点进来：一直贴着最下面（图片、在做卡片后加载撑高也跟着到底），直到你自己往上翻
  stick = hit ? false : view ? view.stick : true;
  if (view) $('#col').innerHTML = view.html;
  feedScroll = wireFeedScroll(feed, view?.top || 0);
  setComposerLive(num, false, false);
  wireComposer((text, attachments) => ({num, text, ...attachments}), (text, imgs) => { const p = {text, imgs, t: Date.now(), base: saidBase(num, text)}; (pending[num] ||= []).push(p); return p; });
  if (view && view.draft && $('#ta')) { $('#ta').value = view.draft; $('#ta').oninput(); }
  if (syncSideSelection(num)) { /* 列表已有该项，原地切换选中态，避免重建列表导致滚动跳回顶部 */ }
  else if (!(single && !wasIn)) renderSide();
  updateDrawerBadge();
  headStatus(); if (!view && !hit) showCached(num);
  scheduleConnectEvents();
  loadThread();
}

// 告诉 Mac“我正开着这个对话看”：做完时不再弹通知、不发钉钉（切走、锁屏、5 分钟没碰就不算在看）
// Mac 屏幕灭了 Safari 仍算“可见”，只能看人有没有碰：点、按键、滚轮、移鼠标（不算自动滚动）
const LOOK_IDLE = 300000;
let lastAct = Date.now(), looked = false;
const looking = () => !!sel && !document.hidden && document.hasFocus() && Date.now() - lastAct < LOOK_IDLE && (!isSinglePane() || $('#app')?.classList.contains('in'));
for (const ev of ['pointerdown', 'pointermove', 'keydown', 'wheel', 'touchstart', 'focus'])
  addEventListener(ev, () => { const back = !looked; lastAct = Date.now(); if (back && looking()) { looked = true; presence(true); } }, {passive: true, capture: true});
function presence(on) {
  const body = JSON.stringify({num: sel || 0, visible: !!(on && looking()), v: 2});
  if (!on && navigator.sendBeacon) navigator.sendBeacon('/_x/api/presence', new Blob([body], {type: 'application/json'}));
  else fetch('/_x/api/presence', {method: 'POST', headers: {'Content-Type': 'application/json'}, body, keepalive: true}).catch(() => {});
}
setInterval(() => { const on = looking(); if (sel && (on || looked)) presence(on); looked = on; }, 15000);
addEventListener('pagehide', () => presence(false));

function openDrawer(instant = false) {
  const app = $('#app'), wasIn = app.classList.contains('in'), single = isSinglePane();
  if (!single) return;
  const ae = document.activeElement;
  if (ae && $('#main')?.contains(ae)) ae.blur();
  if (typeof swCloseAll === 'function') swCloseAll();
  presence(false);
  if (!instant && wasIn) {
    beginNavAnim(340);
    app.classList.remove('in');
  } else {
    const had = app.classList.contains('nav-instant');
    if (instant && !had) app.classList.add('nav-instant');
    app.classList.remove('in');
    if (instant && !had) { void app.offsetWidth; app.classList.remove('nav-instant'); }
  }
}

function closeDrawer(instant = false) {
  const app = $('#app'), wasIn = app.classList.contains('in'), single = isSinglePane();
  if (!single || wasIn) return;
  const ae = document.activeElement;
  if (ae && $('.side')?.contains(ae)) ae.blur();
  if (typeof swCloseAll === 'function') swCloseAll();
  if (!instant) {
    beginNavAnim(340);
    app.classList.add('in');
  } else {
    const had = app.classList.contains('nav-instant');
    if (!had) app.classList.add('nav-instant');
    app.classList.add('in');
    if (!had) { void app.offsetWidth; app.classList.remove('nav-instant'); }
  }
  if (sel) { presence(true); loadThread(); }
}

function goList(instant = false) {
  if (isSinglePane()) return openDrawer(instant);
  const app = $('#app');
  const ae = document.activeElement;
  if (ae && $('#main')?.contains(ae)) ae.blur();
  presence(false); sel = null; searchHit = null; threadDeferred = null; delete $('#main').dataset.engine;
  if (location.hash) history.replaceState(null, '', location.pathname);
  app.classList.remove('in');
  renderSide();
  setTimeout(connectEvents);
}

// 手机 / 窄屏 Push 侧边抽屉双向 1:1 跟手拖拽（对标 ChatGPT iOS 2026 毛玻璃景深绽放 + 柔滑入场，纯 GPU 合成 + 速度感知 + 随时可打断）
(() => {
  const app = $('#app'), main = $('#main'), side = $('.side'), scrim = $('#sideScrim'), cover = $('#drawerCover');
  if (!app || !main || !side) return;
  const dock = () => side.querySelector('.side-dock');
  let mode = '', tracking = false, dragging = false, finishing = false;
  let startX = 0, startY = 0, dragBaseX = 0, baseP = 0, lastX = 0, lastT = 0, vx = 0, dw = 320;
  let rafId = 0, pendingP = 0, settleTimer = 0, settleHandler = null;
  const clamp01 = v => v < 0 ? 0 : v > 1 ? 1 : v;
  const setImp = (el, prop, val) => el && el.style.setProperty(prop, val, 'important');
  const clrImp = (el, ...props) => { if (el) for (const k of props) el.style.removeProperty(k); };
  const drawerW = () => Math.max(1, side.getBoundingClientRect().width || app.clientWidth || innerWidth || 360);
  const currentOpenP = () => {
    if (scrim) {
      const op = parseFloat(getComputedStyle(scrim).opacity);
      if (Number.isFinite(op)) return clamp01(op);
    }
    return app.classList.contains('in') ? 0 : 1;
  };
  const blocked = t => !!document.querySelector('.lightbox,.amenu,.sheet,.mmenu,.wmenu')
    || !!t?.closest?.('.mp-rail,input[type="range"]');
  const canScrollX = (el, dir) => {
    for (let p = el; p && p !== main && p !== side; p = p.parentElement) {
      if (p.scrollWidth <= p.clientWidth + 1) continue;
      if (dir > 0 && p.scrollLeft > 0) return true;
      if (dir < 0 && p.scrollLeft + p.clientWidth < p.scrollWidth - 1) return true;
    }
    return false;
  };
  const cancelSettle = () => {
    if (settleTimer) { clearTimeout(settleTimer); settleTimer = 0; }
    if (settleHandler) { side.removeEventListener('transitionend', settleHandler); settleHandler = null; }
    finishing = false;
  };
  const clearInline = () => {
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    clrImp(main, 'transform', 'filter', 'transition');
    clrImp(side, 'transform', 'opacity', 'filter', 'visibility', 'transition');
    clrImp(dock(), 'transform', 'opacity', 'transition');
    clrImp(scrim, 'opacity', 'transition');
    clrImp(cover, 'opacity', 'transition');
    app.classList.remove('nav-dragging');
  };
  // 真实连续高斯虚化 + 柔光雾面绽放 + 侧栏柔焦滑入显影 + 底部双胶囊原地柔升
  const paintProgress = p => {
    const k = clamp01(p);
    const scrimOp = clamp01(k * 1.16);
    const sideOp = clamp01((k - 0.06) / 0.72);
    const dockOp = clamp01((k - 0.14) / 0.68);
    const sideBlur = sideOp >= 0.98 ? 'none' : `blur(${(4 * (1 - sideOp)).toFixed(2)}px)`;
    setImp(main, 'transform', `translate3d(0,0,0) scale(${(1 - 0.035 * k).toFixed(4)})`);
    setImp(main, 'filter', `blur(${(22 * k).toFixed(1)}px)`);
    setImp(side, 'visibility', 'visible');
    setImp(side, 'transform', `translate3d(${(-22 * (1 - k)).toFixed(3)}%,0,0)`);
    setImp(side, 'opacity', sideOp.toFixed(3));
    setImp(side, 'filter', sideBlur);
    const d = dock();
    if (d) {
      setImp(d, 'transform', `translate3d(${(10 * (1 - k)).toFixed(2)}px,${(14 * (1 - k)).toFixed(2)}px,0) scale(${(0.92 + 0.08 * k).toFixed(4)})`);
      setImp(d, 'opacity', dockOp.toFixed(3));
    }
    if (scrim) setImp(scrim, 'opacity', scrimOp.toFixed(3));
    if (cover) setImp(cover, 'opacity', k.toFixed(3));
  };
  const scheduleProgress = p => {
    pendingP = p;
    if (rafId) return;
    rafId = requestAnimationFrame(() => { rafId = 0; paintProgress(pendingP); });
  };
  const freezeAtCurrent = () => {
    cancelSettle();
    endNavAnim();
    dw = drawerW();
    const pNow = currentOpenP();
    app.classList.add('nav-dragging');
    setImp(main, 'transition', 'none');
    setImp(side, 'transition', 'none');
    setImp(dock(), 'transition', 'none');
    setImp(scrim, 'transition', 'none');
    setImp(cover, 'transition', 'none');
    paintProgress(pNow);
    return pNow;
  };
  const settle = (open, p, vel = 0) => {
    if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
    const dist = open ? 1 - p : p;
    const speed = Math.abs(vel);
    const ms = speed > 0.45
      ? Math.max(165, Math.min(240, Math.round((dist * dw) / Math.max(0.95, speed) * 0.72 + 90)))
      : Math.max(210, Math.min(340, Math.round(210 + dist * 130)));
    const curve = `${ms}ms cubic-bezier(.22,1,.36,1)`;
    finishing = true;
    setImp(main, 'transition', `transform ${curve}, filter ${curve}`);
    setImp(side, 'transition', `transform ${curve}, opacity ${Math.round(ms * 0.8)}ms ease, filter ${Math.round(ms * 0.82)}ms ease`);
    setImp(dock(), 'transition', `transform ${curve}, opacity ${Math.round(ms * 0.78)}ms ease`);
    setImp(scrim, 'transition', `opacity ${curve}`);
    setImp(cover, 'transition', `opacity ${Math.round(ms * 0.8)}ms ease`);
    paintProgress(open ? 1 : 0);
    let done = false;
    const cleanup = () => {
      if (done) return; done = true;
      cancelSettle();
      app.classList.add('nav-instant');
      if (open) openDrawer(true); else closeDrawer(true);
      clearInline();
      requestAnimationFrame(() => app.classList.remove('nav-instant'));
    };
    settleHandler = e => { if (e.target === side && e.propertyName === 'transform') cleanup(); };
    side.addEventListener('transitionend', settleHandler);
    settleTimer = setTimeout(cleanup, ms + 60);
  };
  const trackVelocity = x => {
    const now = performance.now(), dt = now - lastT;
    if (dt > 0 && dt < 90) {
      const inst = (x - lastX) / dt;
      vx = vx * 0.55 + inst * 0.45;
    } else if (dt >= 90) {
      vx = 0;
    }
    lastX = x; lastT = now;
  };
  const effectiveVx = () => (performance.now() - lastT > 95 ? 0 : vx);

  // 手势 A：在主视图向右滑拉出毛玻璃侧栏（支持动画中途打断无缝接管，0px 零跳变起步）
  main.addEventListener('touchstart', e => {
    if (!isSinglePane() || e.touches.length !== 1) return;
    const isOpenOrMoving = !app.classList.contains('in') || finishing || navAnimating;
    if (!app.classList.contains('in') && !finishing && !navAnimating) return;
    const t = e.touches[0], vw = app.clientWidth || innerWidth;
    if (!isOpenOrMoving && (t.clientX > vw * 0.75 || blocked(e.target) || canScrollX(e.target, 1))) return;
    if (blocked(e.target)) return;
    mode = 'open'; tracking = true; dragging = false;
    startX = lastX = dragBaseX = t.clientX; startY = t.clientY; lastT = performance.now(); vx = 0;
    dw = drawerW();
    baseP = finishing || navAnimating ? currentOpenP() : 0;
  }, {passive: true});
  main.addEventListener('touchmove', e => {
    if (!tracking || mode !== 'open') return;
    if (e.touches.length !== 1) { tracking = false; if (dragging) { dragging = false; settle(pendingP >= 0.5, pendingP, 0); } return; }
    const t = e.touches[0], dx = t.clientX - startX, dy = t.clientY - startY;
    if (!dragging) {
      if (Math.abs(dy) > 10 && Math.abs(dy) >= Math.abs(dx)) { tracking = false; return; }
      if (dx > 8 && dx > Math.abs(dy) * 1.35) {
        dragging = true;
        const ae = document.activeElement; if (ae && main.contains(ae)) ae.blur();
        baseP = freezeAtCurrent();
        dragBaseX = t.clientX;
        lastX = t.clientX; lastT = performance.now(); vx = 0;
      } else return;
    }
    if (e.cancelable) e.preventDefault();
    trackVelocity(t.clientX);
    const p = clamp01(baseP + (t.clientX - dragBaseX) / (dw * 0.85));
    scheduleProgress(p);
  }, {passive: false});
  const finishOpen = cancelled => {
    if (!tracking || mode !== 'open') return;
    tracking = false;
    if (!dragging) return;
    dragging = false;
    const p = clamp01(baseP + (lastX - dragBaseX) / (dw * 0.85)), vel = effectiveVx();
    const commit = !cancelled && (p >= 0.28 || (p > 0.06 && vel > 0.26));
    settle(commit, p, vel);
  };
  main.addEventListener('touchend', () => finishOpen(false), {passive: true});
  main.addEventListener('touchcancel', () => finishOpen(true), {passive: true});

  // 手势 B：在侧栏任意区域（避开横向分类条与输入框）或 iPad 露边向左滑 1:1 逆向收回毛玻璃侧栏
  let coverMoved = false;
  const beginCloseTouch = (e, fromSide) => {
    if (!isSinglePane() || e.touches.length !== 1) return;
    if (app.classList.contains('in') && !finishing && !navAnimating) return;
    if (fromSide && (e.target.closest('.pchips,input,textarea') || blocked(e.target))) return;
    if (!fromSide) coverMoved = false;
    const t = e.touches[0];
    mode = 'close'; tracking = true; dragging = false;
    startX = lastX = dragBaseX = t.clientX; startY = t.clientY; lastT = performance.now(); vx = 0;
    dw = drawerW();
    baseP = finishing || navAnimating ? currentOpenP() : 1;
  };
  const moveCloseTouch = (e, fromSide) => {
    if (!tracking || mode !== 'close') return;
    if (e.touches.length !== 1) { tracking = false; if (dragging) { dragging = false; settle(pendingP >= 0.5, pendingP, 0); } return; }
    const t = e.touches[0], dx = t.clientX - startX, dy = t.clientY - startY;
    if (!fromSide && Math.hypot(dx, dy) > 6) coverMoved = true;
    if (!dragging) {
      if (Math.abs(dy) > 10 && Math.abs(dy) >= Math.abs(dx)) { tracking = false; return; }
      if (dx < -8 && Math.abs(dx) > Math.abs(dy) * 1.25) {
        dragging = true;
        const ae = document.activeElement; if (ae && side.contains(ae)) ae.blur();
        baseP = freezeAtCurrent();
        dragBaseX = t.clientX;
        lastX = t.clientX; lastT = performance.now(); vx = 0;
      } else return;
    }
    if (e.cancelable) e.preventDefault();
    trackVelocity(t.clientX);
    const p = clamp01(baseP + (t.clientX - dragBaseX) / (dw * 0.85));
    scheduleProgress(p);
  };
  const finishClose = cancelled => {
    if (!tracking || mode !== 'close') return;
    tracking = false;
    if (!dragging) return;
    dragging = false;
    const p = clamp01(baseP + (lastX - dragBaseX) / (dw * 0.85)), vel = effectiveVx();
    const commitClose = !cancelled && (p <= 0.72 || (p < 0.94 && vel < -0.26));
    settle(!commitClose, p, vel);
  };
  if (cover) {
    cover.addEventListener('click', () => {
      if (coverMoved || finishing || !isSinglePane() || app.classList.contains('in')) return;
      closeDrawer();
    });
    cover.addEventListener('touchstart', e => beginCloseTouch(e, false), {passive: true});
    cover.addEventListener('touchmove', e => moveCloseTouch(e, false), {passive: false});
    cover.addEventListener('touchend', () => finishClose(false), {passive: true});
    cover.addEventListener('touchcancel', () => finishClose(true), {passive: true});
  }
  side.addEventListener('touchstart', e => beginCloseTouch(e, true), {passive: true});
  side.addEventListener('touchmove', e => moveCloseTouch(e, true), {passive: false});
  side.addEventListener('touchend', () => finishClose(false), {passive: true});
  side.addEventListener('touchcancel', () => finishClose(true), {passive: true});
})();
// 实时推送：Mac 那边一有变化就推过来（列表 s、这个对话 t、正在写的回复 p、正在想的思路 th），不再每几秒问一次
let es = null, esNum = -1, esOk = false, lastPoll = 0, partialText = '', partialThought = '', partialThoughtWait = false, partialOpen = false;
const pushOn = () => 'Notification' in window && Notification.permission === 'granted';
// 只用任务事件计算最近活动。连接保活单独计时，不能把静默任务显示成刚有进展。
let activity = null, heartbeatAt = 0;
// 正常切回前台或切对话的短暂重连在 3.5 秒内静默完成；真连不上超过阈值才如实显示重连提示。
const RECONNECT_GRACE_MS = 3500;
let reconnUiTimer = 0, reconnRetryTimer = 0, reconnBackoff = 0, lastResumeFetch = 0;
function clearReconnectUi() {
  if (reconnUiTimer) { clearTimeout(reconnUiTimer); reconnUiTimer = 0; }
  document.documentElement.classList.remove('stream-reconnecting');
}
function scheduleReconnectUi(immediate = false) {
  if (document.hidden) return;
  if (immediate) {
    if (reconnUiTimer) { clearTimeout(reconnUiTimer); reconnUiTimer = 0; }
    if (!esOk) {
      document.documentElement.classList.add('stream-reconnecting');
      setConn(navigator.onLine === false ? 'off' : 'wait');
    }
    return;
  }
  if (reconnUiTimer || document.documentElement.classList.contains('stream-reconnecting')) return;
  reconnUiTimer = setTimeout(() => {
    reconnUiTimer = 0;
    if (!esOk && !document.hidden) {
      document.documentElement.classList.add('stream-reconnecting');
      setConn(navigator.onLine === false ? 'off' : 'wait');
    }
  }, RECONNECT_GRACE_MS);
}
function pauseEvents() {
  if (reconnRetryTimer) { clearTimeout(reconnRetryTimer); reconnRetryTimer = 0; }
  clearReconnectUi();
  if (es) { es.close(); es = null; }
  esOk = false;
  heartbeatAt = 0;
}
function scheduleRetryEvents() {
  if (reconnRetryTimer || document.hidden || navigator.onLine === false) return;
  const delay = Math.min(8000, 1500 * Math.pow(1.6, reconnBackoff++));
  reconnRetryTimer = setTimeout(() => {
    reconnRetryTimer = 0;
    if (!esOk && !document.hidden && navigator.onLine !== false) connectEvents(true);
  }, delay);
}
function connectEvents(force = false) {
  const n = sel || 0;
  if (!force && es && esNum === n && es.readyState !== 2) return;
  if (reconnRetryTimer) { clearTimeout(reconnRetryTimer); reconnRetryTimer = 0; }
  if (es) es.close();
  if (esNum !== n) activity = null;
  heartbeatAt = 0;
  esNum = n; esOk = false;
  scheduleReconnectUi(navigator.onLine === false);
  es = new EventSource('/_x/api/events?num=' + n);
  const stream = es;
  stream.addEventListener('activity', e => {
    if (es !== stream || sel !== n) return;
    const data = JSON.parse(e.data);
    heartbeatAt = Date.now();
    activity = {num: n, at: data.idle == null ? null : heartbeatAt / 1000 - data.idle, confirm: data.confirm};
    tickSilence();
  });
  es.onopen = () => {
    if (es !== stream) return;
    esOk = true;
    reconnBackoff = 0;
    if (reconnRetryTimer) { clearTimeout(reconnRetryTimer); reconnRetryTimer = 0; }
    heartbeatAt = Date.now();
    clearReconnectUi();
    setOffline(false);
    // 服务端用建连时的状态作基线，首次连接和恢复后都需要读取一次当前快照（刚主动拉过则短时去重）。
    if (Date.now() - lastResumeFetch > 800) { loadSessions(); loadThread(); }
  };
  es.onerror = () => {
    if (es !== stream) return;
    esOk = false;
    if (document.hidden) return;
    scheduleReconnectUi(navigator.onLine === false);
    // Safari / WebKit 偶尔把失败流置为 CLOSED 或进入长退避，主动按轻退避重建避免干等。
    if (stream.readyState === 2 || !reconnRetryTimer) scheduleRetryEvents();
  };
  es.addEventListener('s', () => loadSessions());
  es.addEventListener('t', () => loadThread());
  es.addEventListener('p', e => { if (stream !== es || n !== sel) return; partialText = JSON.parse(e.data).text || ''; showPartial(); });
  es.addEventListener('th', e => { const d = JSON.parse(e.data); partialThought = d.text || ''; partialThoughtWait = !!d.wait; showThought(); });
}
function showThought() {
  const live = document.querySelector('.live');
  if (!live) return;
  const bar = live.querySelector('.lthought');
  const mark = partialThought ? thoughtLandmark(partialThought) : '';
  if (bar) {
    bar.hidden = !mark;
    if (mark) {
      const span = bar.querySelector('.lth-t');
      if (span && span.textContent !== mark) span.textContent = mark;
      bar.classList.toggle('open', openProc.has('live'));
    }
  }
  const plist = live.querySelector('.plist[data-pid="live"]');
  if (!plist) return;
  let st = plist.querySelector('.pi.think.streaming');
  if (!partialThought) { if (st) st.remove(); return; }
  const atEnd = plist.dataset.reading !== '1' && scrollGap(plist) < 8;
  if (!st) {
    st = document.createElement('div');
    st.className = 'pi think streaming';
    const jb = plist.querySelector('.pjump');
    if (jb) jb.insertAdjacentElement('beforebegin', st);
    else plist.append(st);
  }
  st.innerHTML = `${ICON.bulb}<div class="pt think-box"><div class="think-md md">${md(partialThought, null, null, true)}<i class="caret"></i></div></div>`;
  if (typeof renderMath === 'function') renderMath(st);
  if (atEnd) plist.scrollTop = plist.scrollHeight;
}
function showPartial() {
  const live = document.querySelector('.live'), feed = $('#feed');
  if (!feed) return;
  feedScroll.sync();
  let el = document.querySelector('#col .live-draft');
  // 空增量经常先于归档到达。保留正文，等快照在同一帧里接替，避免滚动高度骤降。
  if (!live || !partialText) return;
  if (!el) {
    el = document.createElement('div');
    el.className = 'cl live-draft';
    el.dataset.message = 'draft';
    live.insertAdjacentElement('beforebegin', el);
  }
  if (el.draftText === partialText) return;
  if (el.draftText && !partialText.startsWith(el.draftText)) el.replaceChildren();
  el.draftText = partialText;
  const html = md(partialText, null, null, true) + '<i class="caret"></i>';
  let body = el.firstElementChild;
  if (!body) {
    el.innerHTML = `<div class="md">${html}</div>`;
    body = el.firstElementChild;
    if (body?.children) for (const child of Array.from(body.children)) child._rawHtml = child.outerHTML;
  } else {
    // 已经读过的段落、公式块和折叠块保留原节点，避免流式输出时公式重排闪烁或折叠块被冲掉。
    const next = document.createElement('template');
    next.innerHTML = html;
    let old = body.firstElementChild;
    for (const node of Array.from(next.content.children)) {
      const raw = node.outerHTML;
      if (!old) { node._rawHtml = raw; body.append(node); continue; }
      const after = old.nextElementSibling;
      if (old._rawHtml && old._rawHtml === raw) {
        old = after;
        continue;
      }
      if (old.matches('details.code') && node.matches('details.code')) {
        old.querySelector('small').textContent = node.querySelector('small').textContent;
        const pre = old.querySelector('pre'), text = node.querySelector('pre').textContent;
        if (pre.textContent !== text) pre.textContent = text;
        old._rawHtml = raw;
      } else if (!old.isEqualNode(node)) {
        node._rawHtml = raw;
        old.replaceWith(node);
      } else {
        old._rawHtml = raw;
      }
      old = after;
    }
    while (old) { const after = old.nextElementSibling; old.remove(); old = after; }
  }
  if (typeof renderMath === 'function') renderMath(body || el);
  feedScroll.restore();
}

// 点手机通知进来：打开通知说的那个对话。编号可能在地址里（?s=4），也可能在后台脚本记下的缓存里，或者直接发消息过来
let lastNoticeOpen = {num: 0, at: 0};
function openNoticeSession(num, instant = false) {
  if (!num) return;
  const now = Date.now();
  const dup = lastNoticeOpen.num === num && now - lastNoticeOpen.at < 1500 && sel === num && $('#feed');
  lastNoticeOpen = {num, at: now};
  if (dup) {
    if (isSinglePane() && !$('#app')?.classList.contains('in')) closeDrawer(instant);
    return;
  }
  openSession(num, false, null, null, instant);
}
async function openFromNotice(instant = false) {
  let n = +new URLSearchParams(location.search).get('s') || 0;
  try {
    const c = await caches.open('anzhuo'), r = await c.match('/_x/__open');
    if (r) { n = n || +(await r.text()); await c.delete('/_x/__open'); }
  } catch (e) {}
  if (!n) return false;
  history.replaceState(null, '', location.pathname);
  openNoticeSession(n, instant);
  return true;
}
if ('serviceWorker' in navigator) navigator.serviceWorker.addEventListener('message', e => {
  if (e.data && e.data.open) {
    caches.open('anzhuo').then(c => c.delete('/_x/__open')).catch(() => {});
    openNoticeSession(+e.data.open);
  }
});

// 手机通知：只有加到主屏幕后打开（全屏模式）iPhone 才允许；第一次要点一下“开启通知”，之后每次打开悄悄续上订阅
async function setupPush() {
  if (!('serviceWorker' in navigator) || !('PushManager' in window)) return;
  const reg = await navigator.serviceWorker.register('/_x/sw.js', {scope: '/_x/'});
  const standalone = matchMedia('(display-mode: standalone)').matches || navigator.standalone;
  const subscribe = async () => {
    const {key} = await api('push/key');
    const raw = Uint8Array.from(atob(key.replace(/-/g, '+').replace(/_/g, '/') + '=='.slice(0, (4 - key.length % 4) % 4)), c => c.charCodeAt(0));
    const sub = (await reg.pushManager.getSubscription()) || await reg.pushManager.subscribe({userVisibleOnly: true, applicationServerKey: raw});
    await api('push', sub.toJSON());
  };
  if (Notification.permission === 'granted') return subscribe().catch(() => {});
  if (!standalone || Notification.permission === 'denied') return;
  const b = $('#pushBtn'); b.hidden = false;
  b.onclick = async () => {
    b.querySelector('.nm').textContent = '正在开启…';
    if (await Notification.requestPermission() === 'granted') { await subscribe().catch(() => {}); b.hidden = true; }
    else b.querySelector('.nm').textContent = '没允许通知，可到 设置 → 通知 → 远窗 里打开';
  };
}
setupPush().catch(() => {});


// 轮次只取实际显示的本人气泡，沿用正文的滚动锚点和跟随状态。
function turnNavigator(feed, col, jump, setTop, snapshot) {
  const bar = document.createElement('nav');
  bar.className = 'turn-bar';
  bar.hidden = true;
  bar.setAttribute('aria-label', '按提问翻阅');
  const angle = '<svg viewBox="0 0 24 24"><path d="m6 15 6-6 6 6"/></svg>';
  bar.innerHTML = `<button hidden title="返回刚才的阅读位置">回原处</button><button aria-label="上一条我的消息">${angle}</button>
    <button aria-label="打开对话目录" aria-haspopup="dialog"></button><button aria-label="下一条我的消息">${angle}</button>`;
  jump.parentNode.append(bar);
  const [back, prev, index, next] = bar.children;
  let pinned, nodes = [], current = -1, origin, dialog, items = [], num, cached, signature;
  const head = feed.parentNode.querySelector('.head');
  const toggle = head.querySelector('#turnToggle');
  bar.id = 'turnBar';
  function expand(open) {
    bar.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (open) update();
  }
  toggle.onclick = () => expand(bar.hidden);
  feed.addEventListener('click', () => {
    if (!bar.hidden && !String(getSelection() || '')) expand(false);
  });
  jump.parentNode.closest('.dock').querySelector('textarea')?.addEventListener('focus', () => expand(false));
  for (const el of [bar, toggle]) el.addEventListener('keydown', e => {
    if (e.key === 'Escape' && !bar.hidden) { expand(false); toggle.focus(); }
  });
  const offset = i => {
    const line = Math.max(feed.getBoundingClientRect().top + 24, (head?.getBoundingClientRect().bottom || 0) + 12);
    return nodes[i].getBoundingClientRect().top - line;
  };
  function update() {
    if (bar.hidden || !nodes.length) return;
    if (pinned && (stick || Math.abs(feed.scrollTop - pinned.top) > 2)) pinned = null;
    let lo = 0, hi = nodes.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (offset(mid) <= 2) lo = mid + 1; else hi = mid;
    }
    current = pinned ? pinned.i : stick ? nodes.length - 1 : Math.max(0, lo - 1);
    const label = (current + 1) + ' / ' + nodes.length;
    if (index.textContent !== label) index.textContent = label;
    prev.disabled = !current && offset(0) >= -2;
    next.disabled = current === nodes.length - 1;
  }
  function reset() { pinned = null; origin = null; back.hidden = true; }
  back.onclick = () => {
    const {anchor, top, following} = origin;
    reset();
    if (following) return jump.click();
    const row = anchor && col.querySelector(`[data-message="${CSS.escape(anchor.key)}"]`);
    const el = anchor?.body ? row?.querySelector(':scope > .md') : row;
    stick = false;
    setTop(el ? feed.scrollTop + el.getBoundingClientRect().top - anchor.y : top);
  };
  function go(i) {
    if (!nodes[i]) return;
    if (!origin) origin = {top: feed.scrollTop, following: stick, anchor: snapshot()};
    back.hidden = false;
    stick = false;
    setTop(feed.scrollTop + offset(i));
    // 短回复不足一屏时仍可逐条选择。
    pinned = {i, top: feed.scrollTop};
    update();
    nodes[i].querySelector('.you')?.animate?.([{backgroundColor:'var(--accsoft)'}, {}], {
      duration: matchMedia('(prefers-reduced-motion:reduce)').matches ? 0 : 650
    });
  }
  prev.onclick = () => go(offset(current) < -3 ? current : current - 1);
  next.onclick = () => go(current + 1);
  index.onclick = () => {
    dialog = document.createElement('dialog');
    dialog.className = 'turn-sheet';
    dialog.setAttribute('aria-label', '对话目录');
    dialog.innerHTML = `<header><strong>对话目录</strong><small></small><button aria-label="关闭目录">${ICON.close}</button></header>
      <input type="search" placeholder="搜索我的提问" aria-label="搜索我的提问"><section></section>`;
    feed.parentNode.append(dialog);
    const panel = dialog, list = panel.querySelector('section'), search = panel.querySelector('input');
    const status = panel.querySelector('small');
    panel.querySelector('button').onclick = () => panel.close();
    panel.onclose = () => panel.remove();
    panel.onclick = e => {
      if (e.target !== panel) return;
      const r = panel.getBoundingClientRect();
      if (e.clientX < r.left || e.clientY < r.top || e.clientX > r.right || e.clientY > r.bottom) panel.close();
    };
    const questions = nodes.map(n => items[+n.dataset.y]?.text?.trim() || '图片或附件');
    const key = signature;
    const smart = questions.length >= 8 && me.role === 'admin';
    let groups = cached, loading = smart && !groups;
    function draw(center) {
      const q = search.value.trim().toLowerCase();
      const rows = questions.map((t, i) => {
        const start = t.toLowerCase().indexOf(q);
        if (start < 0) return '';
        const before = Math.max(0, start - 18);
        const snippet = (before ? '…' : '') + esc(t.slice(before, start))
          + (q ? '<mark>' + esc(t.slice(start, start + q.length)) + '</mark>' : '') + esc(t.slice(start + q.length, start + q.length + 140));
        return `<button data-turn="${i}" aria-current="${current === i}"><small>${String(i+1).padStart(2,'0')}</small><span>${snippet}</span></button>`;
      });
      status.textContent = q ? rows.filter(Boolean).length + ' 条匹配' : loading ? '正在整理章节…' : questions.length + ' 轮';
      list.innerHTML = !q && groups?.length ? groups.map(([first, title], k) => {
        const end = (groups[k+1]?.[0] || rows.length + 1) - 1;
        return `<details ${current+1 >= first && current < end ? 'open' : ''}><summary>${angle}<b>${esc(title)}</b><small>${first}–${end} 轮</small></summary>${rows.slice(first-1,end).join('')}</details>`;
      }).join('') : rows.join('') || '<p>没有找到相关提问</p>';
      const active = list.querySelector('[aria-current=true]');
      if (center && active) active.scrollIntoView({block:'center'});
      else list.scrollTop = 0;
    }
    list.onclick = e => {
      const row = e.target.closest('[data-turn]');
      if (!row) return;
      panel.close();
      go(+row.dataset.turn);
    };
    search.oninput = () => draw(!search.value);
    search.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) list.querySelector('button')?.click(); };
    if (!feed.dataset.full && (items.length >= 300 || searchHit)) {
      const more = document.createElement('button');
      more.className = 'turn-more';
      more.textContent = '加载完整历史';
      panel.insertBefore(more, list);
      more.onclick = async () => {
        more.disabled = true;
        more.textContent = '正在读取…';
        feed.dataset.full = '1';
        searchHit = null;
        lastKey = '';
        await loadThread();
        if (!feed.isConnected || !panel.isConnected) return;
        if (!lastKey) {
          delete feed.dataset.full;
          more.disabled = false;
          more.textContent = '重新加载完整历史';
          return;
        }
        panel.close();
        index.click();
      };
    }
    panel.showModal();
    draw(true);
    if (loading) {
      const initial = list.scrollTop;
      api('chapters/' + num + (feed.dataset.full ? '?full=1' : searchHit ? '?' + new URLSearchParams({source: searchHit.source, target: searchHit.target}) : ''), {}).then(r => r.rows || []).catch(() => []).then(rows => {
        if (signature !== key || !feed.isConnected) return;
        if (rows.length && rows.at(-1)[0] <= questions.length) cached = groups = rows;
        loading = false;
        if (!panel.open || search.value) return;
        if (list.scrollTop === initial && !list.contains(document.activeElement)) draw(true);
        else status.textContent = groups ? '重新打开可查看章节' : questions.length + ' 轮';
      });
    }
  };
  function refresh(d) {
    nodes = Array.from(col.querySelectorAll(':scope > .yw[data-y]'));
    num = d.num;
    items = d.items;
    const key = JSON.stringify(nodes.map(n => items[+n.dataset.y]?.text));
    if (signature !== key) {
      pinned = null;
      signature = key;
      cached = null;
      if (!dialog?.querySelector('.turn-more:disabled')) dialog?.close();
    }
    toggle.hidden = !nodes.length;
    if (!nodes.length) expand(false);
    update();
  }
  return {update, refresh, reset};
}
