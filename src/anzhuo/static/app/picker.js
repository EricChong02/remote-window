function composerHTML(ph, opts = {}) {
  const kbBtn = `<button class="icon-btn phone-keyboard" id="phoneKeyboard" title="收起键盘" aria-label="收起键盘"><svg viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="12" rx="2"/><path d="M7 7h1m3 0h1m3 0h1M7 11h10m-8 8 3 3 3-3"/></svg></button>`;
  const attachHTML = `<label class="icon-btn attach-btn" title="图片或文件" aria-label="添加图片或文件">${ICON.plus}<input type="file" multiple id="file" hidden></label>`;
  if (opts.home) {
    return `<div class="dock"><div class="composer composer-home"><div class="relay" id="relay" hidden></div><div class="hint" id="hint" hidden></div><div class="cwarn" id="warn" hidden></div><div class="thumbs" id="thumbs" hidden></div>
      <div class="composer-input"><textarea id="ta" rows="1" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="${esc(ph)}"></textarea></div>
      <div class="composer-foot">${attachHTML}<div class="composer-tools"><button class="icon-btn phone-list" id="phoneList" hidden title="返回对话列表" aria-label="返回对话列表">${ICON.back}</button><div class="wbar" id="wbar"></div></div><div class="composer-acts"><span class="mpw" id="mpw"></span>${kbBtn}<button class="send" id="send" disabled title="发送">${ICON.up}</button></div></div></div></div>`;
  }
  return `<div class="dock"><div class="jump-wrap"><button class="jump" id="jump" title="回到底部" aria-label="回到底部">${ICON.down}</button></div><div class="quick" id="quick" hidden></div><div class="composer"><div class="relay" id="relay" hidden></div><div class="hint" id="hint" hidden></div><div class="cwarn" id="warn" hidden></div><div class="thumbs" id="thumbs" hidden></div>
    <div class="composer-bar"><button class="icon-btn phone-list" id="phoneList" hidden title="返回对话列表" aria-label="返回对话列表">${ICON.back}</button>${attachHTML}<textarea id="ta" rows="1" autocapitalize="off" autocorrect="off" spellcheck="false" placeholder="${esc(ph)}"></textarea><span class="mpw" id="mpw"></span>${kbBtn}<button class="send" id="send" disabled title="发送">${ICON.up}</button></div></div></div>`;
}

// 选模型和思考深度：清透玻璃浮岛 + 滑动镜面胶囊 + 远窗光轨深度尺。
// 新对话：顶部“自动”主角卡 + 各引擎分组；已有对话：只显示当前引擎分组 + 思考深度光轨。
let modelOpts = [['gpt', 'GPT'], ['gemini', 'Gemini']];
const EFFORT_OPTS = [['low', '低'], ['medium', '中'], ['high', '高'], ['xhigh', '很高'], ['max', '最高'], ['ultra', '极限'], ['persistent', '持续']];
const BASE_EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'];
let mpOpen = false, mpRedraw = null, mpLastRailEffort = 'xhigh';
const MP_SPARK = '<svg viewBox="0 0 24 24"><path d="M12 3l1.7 4.9L18.6 9.6l-4.9 1.7L12 16.2l-1.7-4.9-4.9-1.7 4.9-1.7z"/><path d="M18.8 15.2l.7 2 2 .7-2 .7-.7 2-.7-2-2-.7 2-.7z"/></svg>';
const MP_INF = '<svg viewBox="0 0 24 24"><path d="M18.178 8c5.096 0 5.096 8 0 8-5.095 0-7.133-8-12.739-8-4.585 0-4.585 8 0 8 5.606 0 7.644-8 12.74-8z" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const MP_CHECK = '<svg class="ok" viewBox="0 0 24 24"><path d="m5 12.5 4.5 4.5L19 7.5" stroke="currentColor" fill="none" stroke-width="2.2"/></svg>';

function newChatModel(account) {
  const astra = 'gpt-6.3-astra';
  if (account.role === 'admin' && codexModels.some(([id]) => id === astra)) {
    return {model: 'gpt', engine_model: astra, effort: 'medium'};
  }
  return {model: account.default_model || 'auto', effort: account.default_effort || ''};
}

function renderModel(st, onPick, isNew) {
  const el = $('#mpw'); if (!el) return;
  if (!isNew && st.readonly) {
    mpOpen = false;
    el.innerHTML = `<span class="mp" style="opacity:.65;cursor:default" title="原始记录缺失，历史对话只读">只读 · Claude</span>`;
    return;
  }
  if ([st.model, st.engine_model, st.label].some(v => /luna/i.test(v || ''))) {
    st.model = 'gpt';
    delete st.engine_model;
    delete st.label;
  }
  mpRedraw = () => renderModel(st, onPick, isNew);
  const opt = k => (modelOpts.find(m => m[0] === k) || [, ''])[1];
  const findModel = (list, id, fallback) => (list.find(m => m[0] === id) || [, fallback])[1];
  const label = k => k === 'auto' ? '自动'
    : k === 'gpt' && st.engine_model && codexModels.length ? findModel(codexModels, st.engine_model, 'GPT')
    : k === 'gemini' && st.engine_model && geminiModels.length ? findModel(geminiModels, st.engine_model, 'Gemini')
    : (k === st.model && st.label ? st.label : opt(k) || k || '默认').replace(/^Claude /, '');
  const hot = ls => { const h = ls.filter(l => l.pct >= 80).sort((a, b) => b.pct - a.pct)[0]; return h ? `<span class="mh">${esc(h.name)}已用 ${h.pct}%</span>` : ''; };
  const quotaText = limits.filter(l => l.pct != null && (!l.reset_at || l.reset_at * 1000 > Date.now()))
    .map(l => `<span class="mh${l.pct >= 80 ? '' : ' cool'}">${esc(l.name.replace(/^本周 /, '').replace('5 小时', '5小时'))} ${l.pct}%</span>`);
  const failed = typeof claudeCheckFailed !== 'undefined' && claudeCheckFailed;
  const summary = quotaText.length ? (failed ? '<span class="mh">上次已用</span>' : '<span class="mh cool">已用</span>') + quotaText.join('')
    : '<span class="mh cool">' + (failed ? '暂未取得额度' : '发送后更新额度') + '</span>';
  const claudeMeta = '<span class="mhs" aria-label="已用额度">' + summary + '</span>';

  const gptItems = (codexModels.length ? codexModels : [['', opt('gpt') || 'GPT']]).map(([id, t]) => ({m: 'gpt', em: id || '', t}));
  const geminiItems = (geminiModels.length ? geminiModels : [['', opt('gemini') || 'Gemini']]).map(([id, t]) => ({m: 'gemini', em: id || '', t: t.replace(/^Gemini(?:\s+\d+)?\s+/i, '')}));
  const claude = ['sonnet', 'opus', 'fable'].filter(k => opt(k));
  const alt = modelOpts.map(m => m[0]).filter(k => !claude.includes(k) && !['haiku', 'gpt', 'gemini'].includes(k));

  const gptCur = () => st.engine_model || (modelOpts.find(m => m[0] === 'gpt') || [])[2] || codexModels[0]?.[0] || '';
  const geminiCur = () => st.engine_model || geminiDefault || geminiModels[0]?.[0] || '';
  const isItemOn = it => it.m === 'gpt' ? (st.model === 'gpt' && (!it.em || it.em === gptCur()))
    : it.m === 'gemini' ? (st.model === 'gemini' && (!it.em || it.em === geminiCur()))
    : st.model === it.m;

  const groupHTML = (eng, title, meta, items) => {
    if (!items.length) return '';
    const idx = items.findIndex(isItemOn);
    const btns = items.map((it, i) => `<button type="button" class="mp-opt${i === idx ? ' on' : ''}" data-m="${esc(it.m)}"${it.em ? ` data-em="${esc(it.em)}"` : ''}>${esc(it.t)}</button>`).join('');
    return `<div class="mp-grp" data-g="${esc(eng)}"><div class="mp-gh"><span class="mp-gn"><i class="mp-dot"></i>${esc(title)}</span>${meta}</div>`
      + `<div class="mp-track${idx >= 0 ? ' has-on' : ''}" style="--n:${items.length};--i:${Math.max(0, idx)}"><span class="mp-thumb" aria-hidden="true"></span>${btns}</div></div>`;
  };
  const autoRow = `<button type="button" class="mp-auto${st.model === 'auto' ? ' on' : ''}" data-m="auto"><span class="mp-ic">${MP_SPARK}</span><span class="mp-at"><b>自动</b></span><span class="mp-ck">${MP_CHECK}</span></button>`;

  const gptChat = !isNew && st.model === 'gpt', geminiChat = !isNew && st.model === 'gemini', altChat = !isNew && alt.includes(st.model);
  const claudeItems = claude.map(k => ({m: k, em: '', t: label(k)}));
  const altItems = ks => ks.map(k => ({m: k, em: '', t: label(k)}));
  const groups = isNew
    ? (me.role === 'admin' ? autoRow : '')
      + (claudeItems.length ? groupHTML('claude', 'Claude', claudeMeta, claudeItems) : '')
      + (modelOpts.some(m => m[0] === 'gpt') ? groupHTML('gpt', 'GPT', hot(limitsGpt), gptItems) : '')
      + (modelOpts.some(m => m[0] === 'gemini') ? groupHTML('gemini', 'Gemini', hot(limitsGemini), geminiItems) : '')
      + (alt.length ? groupHTML('other', '其他助手', '', altItems(alt)) : '')
    : gptChat ? groupHTML('gpt', 'GPT', hot(limitsGpt), gptItems)
    : geminiChat ? groupHTML('gemini', 'Gemini', hot(limitsGemini), geminiItems)
    : altChat ? groupHTML('other', '其他助手', '', altItems([st.model]))
    : (claudeItems.length ? groupHTML('claude', 'Claude', claudeMeta, claudeItems) : groupHTML('gpt', 'GPT', hot(limitsGpt), gptItems));

  const allowedEfforts = () => {
    if (st.model === 'gpt') {
      const cur = gptCur();
      const probed = codexEfforts && (codexEfforts[cur] || codexEfforts[cur.toLowerCase()]);
      if (Array.isArray(probed) && probed.length) return probed;
      return cur.toLowerCase() === 'gpt-6.3-astra'
        ? ['low', 'medium', 'high', 'xhigh', 'max', 'ultra', 'persistent']
        : ['low', 'medium', 'high', 'xhigh', 'max', 'ultra'];
    }
    return BASE_EFFORTS;
  };
  const railOpts = () => {
    const allowed = new Set(allowedEfforts());
    return EFFORT_OPTS.filter(([k]) => k !== 'persistent' && allowed.has(k));
  };
  const hasPersistent = () => allowedEfforts().includes('persistent');
  const isPersistent = () => st.effort === 'persistent' && hasPersistent();
  const clampStEffort = () => {
    const allowed = allowedEfforts();
    if (!st.effort || allowed.includes(st.effort)) return false;
    if (st.effort === 'persistent') st.effort = allowed.includes('ultra') ? 'ultra' : 'max';
    else if (st.effort === 'ultra') st.effort = 'max';
    else return false;
    return true;
  };

  const effortIdx = () => railOpts().findIndex(([k]) => k === st.effort);
  const effortLabel = () => {
    if (isPersistent()) return '持续';
    const f = EFFORT_OPTS.find(([k]) => k === st.effort);
    return f ? f[1] : (st.effort === '' ? '默认' : '中');
  };
  const depthValueLabel = () => isPersistent() ? '持续工作' : effortLabel();
  const shortModelName = raw => {
    const s = String(raw || '').trim();
    const cut = s.replace(/^(?:Gemini(?:\s+[\d.]+)?|GPT(?:-[\d.]+)?|Codex|Claude)\s+/i, '').trim();
    return cut || s;
  };
  const headLabel = () => {
    const main = esc(shortModelName(label(st.model)));
    if (st.model === 'auto' && !st.effort) return `<span class="mp-main">${main}</span>`;
    return `<span class="mp-main">${main}</span><span class="mp-sub">${esc(effortLabel())}</span>`;
  };
  const curEng = () => engKey(st.model) || (st.model === 'auto' ? 'auto' : '');

  const syncMenu = () => {
    const mpBtn = $('#mp');
    if (mpBtn) {
      const ek = engKey(st.model);
      if (ek) mpBtn.dataset.engine = ek; else delete mpBtn.dataset.engine;
      mpBtn.innerHTML = `${headLabel()}${ICON.chev}`;
    }
    const m = el.querySelector('.mmenu');
    if (!m) return;
    m.dataset.eng = curEng();
    const autoBtn = m.querySelector('.mp-auto');
    if (autoBtn) autoBtn.classList.toggle('on', st.model === 'auto');
    m.querySelectorAll('.mp-track').forEach(track => {
      const opts = [...track.querySelectorAll('.mp-opt')];
      let onIdx = -1;
      opts.forEach((b, i) => {
        const on = isItemOn({m: b.dataset.m, em: b.dataset.em || ''});
        b.classList.toggle('on', on);
        if (on) onIdx = i;
      });
      track.classList.toggle('has-on', onIdx >= 0);
      if (onIdx >= 0) track.style.setProperty('--i', String(onIdx));
    });
    const depth = m.querySelector('.mp-depth');
    if (depth) {
      const ro = railOpts(), ei = effortIdx(), persist = isPersistent(), isDef = ei < 0;
      const pos = persist ? 1 : (isDef ? 0.5 : ei / Math.max(1, ro.length - 1));
      depth.classList.toggle('is-def', isDef);
      depth.classList.toggle('is-persist', persist);
      depth.style.setProperty('--p', String(pos));
      const dv = depth.querySelector('.mp-dv');
      if (dv) dv.textContent = depthValueLabel();
      depth.querySelectorAll('.mp-stop').forEach((s, i) => {
        s.classList.toggle('lit', !isDef && i <= ei);
        s.classList.toggle('cur', !isDef && i === ei);
      });
      depth.querySelectorAll('.mp-ticks button').forEach((b, i) => b.classList.toggle('on', !isDef && i === ei));
      const pBtn = depth.querySelector('.mp-persist');
      if (pBtn) {
        pBtn.classList.toggle('on', persist);
        pBtn.setAttribute('aria-pressed', String(persist));
      }
      const rail = depth.querySelector('.mp-rail');
      if (rail) {
        rail.setAttribute('aria-valuenow', String(isDef ? 2 : ei));
        rail.setAttribute('aria-valuetext', depthValueLabel());
      }
    }
  };

  const mpEng = engKey(st.model);
  const wasOpen = !!el.querySelector('.mmenu');
  const ro0 = railOpts(), ei0 = effortIdx(), persist0 = isPersistent(), isDef0 = ei0 < 0;
  const p0 = persist0 ? 1 : (isDef0 ? 0.5 : ei0 / Math.max(1, ro0.length - 1));
  if (ei0 >= 0) mpLastRailEffort = ro0[ei0][0];
  const persistHTML = hasPersistent()
    ? `<button type="button" class="mp-persist${persist0 ? ' on' : ''}" aria-pressed="${persist0}"><span class="mp-ic">${MP_INF}</span><span class="mp-pt"><b>持续工作</b><small>长任务自动持续打磨</small></span><span class="mp-ck">${MP_CHECK}</span></button>`
    : '';
  const depthHTML = `<div class="mp-depth${isDef0 ? ' is-def' : ''}${persist0 ? ' is-persist' : ''}" style="--p:${p0}">
    <div class="mp-dh"><span class="mp-dl">思考深度</span><span class="mp-dv">${esc(depthValueLabel())}</span></div>
    <div class="mp-rail" role="slider" tabindex="0" aria-label="思考深度" aria-valuemin="0" aria-valuemax="${ro0.length - 1}" aria-valuenow="${isDef0 ? 2 : ei0}" aria-valuetext="${esc(depthValueLabel())}">
      <div class="mp-line"><i class="mp-fill"></i></div>
      <div class="mp-stops">${ro0.map((_, i) => `<i class="mp-stop${!isDef0 && i <= ei0 ? ' lit' : ''}${!isDef0 && i === ei0 ? ' cur' : ''}"></i>`).join('')}</div>
      <span class="mp-orb" aria-hidden="true"></span>
    </div>
    <div class="mp-ticks" style="--en:${ro0.length}">${ro0.map(([k, t], i) => `<button type="button" class="${!isDef0 && i === ei0 ? 'on' : ''}" data-e="${k}">${t}</button>`).join('')}</div>
    ${persistHTML}
  </div>`;

  el.innerHTML = `<button class="mp ${mpOpen ? 'open' : ''}" id="mp"${mpEng ? ` data-engine="${mpEng}"` : ''} title="模型和思考深度">${headLabel()}${ICON.chev}</button>`
    + (mpOpen ? `<div class="mmenu" data-eng="${esc(curEng())}">${groups}${depthHTML}</div>` : '');
  const menu = el.querySelector('.mmenu');
  fitModelMenu(menu);
  if (menu && !wasOpen) menu.classList.add('just-opened');
  $('#mp').onclick = e => { e.stopPropagation(); mpOpen = !mpOpen; renderModel(st, onPick, isNew); };
  if (!menu) return;

  const commitEffort = idx => {
    const ro = railOpts();
    const k = ro[Math.max(0, Math.min(ro.length - 1, idx))][0];
    mpLastRailEffort = k;
    if (st.effort === k) return;
    st.effort = k;
    onPick(st);
    syncMenu();
  };

  menu.querySelectorAll('[data-m]').forEach(b => b.onclick = e => {
    e.stopPropagation();
    const prevKey = allowedEfforts().join(',');
    st.model = b.dataset.m;
    delete st.label;
    if (b.dataset.em) st.engine_model = b.dataset.em; else delete st.engine_model;
    clampStEffort();
    onPick(st);
    if (allowedEfforts().join(',') !== prevKey) renderModel(st, onPick, isNew);
    else syncMenu();
  });
  menu.querySelectorAll('[data-e]').forEach(b => b.onclick = e => {
    e.stopPropagation();
    const idx = railOpts().findIndex(([k]) => k === b.dataset.e);
    if (idx >= 0) commitEffort(idx);
  });
  const persistBtn = menu.querySelector('.mp-persist');
  if (persistBtn) {
    persistBtn.onclick = e => {
      e.stopPropagation();
      if (isPersistent()) {
        const ro = railOpts();
        st.effort = ro.some(([k]) => k === mpLastRailEffort) ? mpLastRailEffort : 'xhigh';
      } else {
        st.effort = 'persistent';
      }
      onPick(st);
      syncMenu();
    };
  }

  // 思考深度光轨：支持任意点点按与平滑拖滑，松手吸附最近档位
  const rail = menu.querySelector('.mp-rail');
  if (rail) {
    const pickAt = clientX => {
      const r = rail.getBoundingClientRect();
      if (!r.width) return;
      const ratio = Math.max(0, Math.min(1, (clientX - r.left) / r.width));
      commitEffort(Math.round(ratio * (railOpts().length - 1)));
    };
    let dragging = false;
    rail.onpointerdown = e => {
      e.stopPropagation();
      dragging = true;
      rail.classList.add('dragging');
      rail.setPointerCapture?.(e.pointerId);
      pickAt(e.clientX);
    };
    rail.onpointermove = e => { if (dragging) pickAt(e.clientX); };
    const endDrag = () => { if (dragging) { dragging = false; rail.classList.remove('dragging'); } };
    rail.onpointerup = endDrag;
    rail.onpointercancel = endDrag;
    rail.onkeydown = e => {
      const cur = isPersistent() ? railOpts().length - 1 : (effortIdx() < 0 ? 2 : effortIdx());
      if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') { e.preventDefault(); commitEffort(cur - 1); }
      else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') { e.preventDefault(); commitEffort(cur + 1); }
    };
  }
}
// 模型与思考深度浮岛：在输入框中默认向上展开（空间不足自动向下），并自动贴边对齐视口边界。
function fitModelMenu(m) {
  if (!m) return;
  const vv = window.visualViewport;
  const vTop = vv?.offsetTop ?? 0;
  const vHeight = vv?.height ?? innerHeight;
  const main = $('#main')?.getBoundingClientRect() || {left: 0, right: innerWidth, top: vTop, bottom: vTop + vHeight};
  const headerBottom = m.closest('.main')?.querySelector('.head')?.getBoundingClientRect().bottom ?? (vTop + 56);
  const safeTop = Math.max(vTop + 8, headerBottom + 4);
  const safeBottom = Math.min(main.bottom, vTop + vHeight) - 10;
  const anchor = m.parentElement.getBoundingClientRect();
  const inComposer = !!m.closest('.composer');
  const above = Math.max(0, anchor.top - 10 - safeTop);
  const below = Math.max(0, safeBottom - anchor.bottom - 10);
  const need = Math.min(m.scrollHeight || 360, 380);
  const openUp = inComposer ? (above >= Math.min(need, 220) || above >= below) : (below < Math.min(need, 220) && above > below);
  const avail = Math.max(160, openUp ? above : below);
  m.dataset.dir = openUp ? 'up' : 'down';
  if (getComputedStyle(m).position === 'fixed') {
    if (openUp) {
      const bottomPx = Math.max(12, innerHeight - anchor.top + 16);
      m.style.top = 'auto';
      m.style.bottom = `${bottomPx}px`;
    } else {
      m.style.top = `${Math.max(safeTop, anchor.bottom + 12)}px`;
      m.style.bottom = 'auto';
    }
    m.style.maxHeight = `${avail}px`;
    return;
  }
  const width = Math.min(336, Math.max(240, main.right - main.left - 24));
  const minLeft = main.left + 12;
  const maxLeft = main.right - 12 - width;
  const idealLeft = inComposer ? (anchor.right - width) : anchor.left;
  const targetLeft = Math.max(minLeft, Math.min(maxLeft, idealLeft));
  Object.assign(m.style, {
    top: openUp ? 'auto' : 'calc(100% + 12px)',
    bottom: openUp ? 'calc(100% + 14px)' : 'auto',
    left: `${targetLeft - anchor.left}px`,
    right: 'auto',
    width: `${width}px`,
    maxHeight: `${avail}px`,
  });
}
const refitOpenModelMenu = () => requestAnimationFrame(() => fitModelMenu($('#mpw .mmenu')));
window.addEventListener('resize', refitOpenModelMenu);
window.visualViewport?.addEventListener('resize', refitOpenModelMenu);
window.visualViewport?.addEventListener('scroll', refitOpenModelMenu);
document.addEventListener('click', e => { if (mpOpen && !e.target.closest('.mpw')) { mpOpen = false; mpRedraw && mpRedraw(); } });

function headStatus() {
  const s = sessions.find(x => x.num === sel), el = $('#hst');
  if (!s || !el) return;
  const main = $('#main'), ek = engKey(s.engine);
  if (main) { if (ek) main.dataset.engine = ek; else delete main.dataset.engine; }
  el.className = s.status;
  el.textContent = s.cwd.split('/').filter(Boolean).pop() || s.cwd;
  const ht = $('#headTitle .ht-text');
  if (ht && s.name && ht.textContent !== s.name) ht.textContent = s.name;
}

