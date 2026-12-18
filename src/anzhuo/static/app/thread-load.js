function bqPlainText(bd) {
  return String(bd?.innerText ?? bd?.textContent ?? '').replace(/\r\n?/g, '\n').trim();
}
function fitBqTa(ta) {
  if (!ta) return;
  ta.style.height = 'auto';
  ta.style.height = Math.max(ta.scrollHeight || 0, 24) + 'px';
}
function syncBqDirty(box, val) {
  const dirty = String(val ?? '').replace(/\r\n?/g, '\n').trim() !== (box._bqOrigText ?? '');
  box.classList.toggle('bq-dirty', dirty);
  const resetBtn = box.querySelector('.bq-reset');
  if (resetBtn) resetBtn.hidden = !dirty;
  return dirty;
}
function finishBqEdit(box) {
  const bd = box.querySelector('.bq-bd');
  const ta = box.querySelector('.bq-ta');
  const editBtn = box.querySelector('.bq-edit');
  const val = ta ? ta.value.replace(/\r\n?/g, '\n') : (box._bqDraft ?? '');
  const dirty = syncBqDirty(box, val);
  if (bd) {
    if (dirty) {
      box._bqDraft = val;
      bd.textContent = val;
      bd.classList.add('bq-edited');
    } else {
      delete box._bqDraft;
      if (box._bqOrigHtml !== undefined) bd.innerHTML = box._bqOrigHtml;
      bd.classList.remove('bq-edited');
    }
    bd.hidden = false;
  }
  ta?.remove();
  box.classList.remove('bq-editing');
  if (editBtn) {
    editBtn.innerHTML = BQ_EDIT_SVG;
    editBtn.dataset.tip = '编辑';
    editBtn.setAttribute('aria-label', '编辑');
    editBtn.classList.remove('active');
  }
}
function startBqEdit(box) {
  const bd = box.querySelector('.bq-bd'); if (!bd) return;
  if (box._bqOrigText === undefined) {
    box._bqOrigHtml = bd.innerHTML;
    box._bqOrigText = bqPlainText(bd);
  }
  const cur = box._bqDraft ?? box._bqOrigText;
  const editBtn = box.querySelector('.bq-edit');
  let ta = box.querySelector('.bq-ta');
  if (!ta) {
    ta = document.createElement('textarea');
    ta.className = 'bq-ta';
    ta.rows = 1;
    ta.setAttribute('aria-label', '编辑文本框内容');
    ta.oninput = () => {
      box._bqDraft = ta.value;
      syncBqDirty(box, ta.value);
      fitBqTa(ta);
    };
    ta.onkeydown = ev => {
      if (ev.key === 'Escape' || (ev.key === 'Enter' && (ev.metaKey || ev.ctrlKey))) {
        ev.preventDefault();
        finishBqEdit(box);
      }
    };
    box.appendChild(ta);
  }
  ta.value = cur;
  bd.hidden = true;
  box.classList.add('bq-editing');
  syncBqDirty(box, cur);
  if (editBtn) {
    editBtn.innerHTML = BQ_DONE_SVG;
    editBtn.dataset.tip = '完成';
    editBtn.setAttribute('aria-label', '完成');
    editBtn.classList.add('active');
  }
  fitBqTa(ta);
  ta.focus({preventScroll: true});
}
function resetBqEdit(box) {
  if (box._bqOrigText === undefined) return;
  delete box._bqDraft;
  const ta = box.querySelector('.bq-ta');
  const bd = box.querySelector('.bq-bd');
  if (ta) {
    ta.value = box._bqOrigText;
    fitBqTa(ta);
    ta.focus({preventScroll: true});
  } else if (bd) {
    if (box._bqOrigHtml !== undefined) bd.innerHTML = box._bqOrigHtml;
    bd.classList.remove('bq-edited');
  }
  syncBqDirty(box, box._bqOrigText);
}
document.addEventListener('click', e => {
  const edit = e.target.closest('.bq-edit');
  if (edit) {
    const box = edit.closest('blockquote'); if (!box) return;
    e.preventDefault(); e.stopPropagation();
    if (box.classList.contains('bq-editing')) finishBqEdit(box); else startBqEdit(box);
    return;
  }
  const reset = e.target.closest('.bq-reset');
  if (reset) {
    const box = reset.closest('blockquote'); if (!box) return;
    e.preventDefault(); e.stopPropagation();
    resetBqEdit(box);
    return;
  }
  const b = e.target.closest('.cpy'); if (!b) return;
  e.preventDefault(); e.stopPropagation();
  const box = b.closest('.cw, details.code, blockquote'); if (!box) return;
  const pre = box.querySelector('pre');
  if (pre) return copyBtn(b, pre.textContent);
  const ta = box.querySelector('.bq-ta');
  if (ta) return copyBtn(b, ta.value.replace(/\r\n?/g, '\n').trim());
  const bd = box.querySelector('.bq-bd') || box;
  copyBtn(b, bqPlainText(bd));
}, true);
function copyBtn(b, text) {
  navigator.clipboard.writeText(text).then(() => {
    b.innerHTML = IB.ok; b.dataset.tip = '已复制'; b.classList.add('done');
    setTimeout(() => { b.innerHTML = IB.copy; b.dataset.tip = '复制'; b.classList.remove('done'); }, 1500);
  }, () => toast('没复制成'));
}
addEventListener('resize', () => document.querySelectorAll('blockquote.bq-editing .bq-ta').forEach(fitBqTa));
async function forkAt(d, to, text) {
  toast('正在分叉…');
  const r = await api('fork/' + d.num, {to}).catch(() => null);
  if (!r || !r.ok) return toast((r && r.error) || '没分成，再试一次');
  await loadSessions(); openSession(r.num);
  const ta = $('#ta'); if (ta && text) { ta.value = text; ta.oninput(); ta.focus(); }
  toast('已分叉');
}
// 好一会儿没新动静：3 分钟起轻轻提一句，10 分钟起提醒可能卡住了，给个“问问它”
function tickSilence() {
  if (!sel || document.hidden) return;
  const now = Date.now();
  const signal = activity?.num === sel ? activity : null;
  if (esOk && heartbeatAt && now - heartbeatAt > 25000) {
    // 网络切换后浏览器可能仍认为旧流在线，发现心跳中断立即静默重建。
    resumeConnection();
  }
  const el = document.querySelector('.silence');
  if (!el) return;
  const at = signal ? signal.at : +el.dataset.t0 || null;
  const waiting = signal ? signal.confirm : !!$('#col .confirm');
  const m = at && !waiting ? Math.floor(Math.max(0, now / 1000 - at) / 60) : 0;
  const html = m >= 10 ? `<span>${m} 分钟没动静</span><button class="pill" id="askBtn">问问它</button>`
    : m >= 3 ? `<span>${m} 分钟没动静</span>` : '';
  if (el.dataset.h !== html) { el.dataset.h = html; el.innerHTML = html; el.className = 'silence' + (m >= 10 ? ' stuck' : '');
    const b = $('#askBtn'); if (b) b.onclick = async () => { b.disabled = true; b.textContent = '问了';
      await api('send', {num: sel, text: '现在做到哪了？是不是卡住了？卡在哪一步说一下。'}).catch(() => {}); loadThread(); }; }
}

// 看过的对话记在本机：再点开先显示上次的内容，最新的随后补上（外网服务器出口常只有几 Mbps，整段对话要传一两秒）
const threadCache = new Map();
try { for (const [n, v] of JSON.parse(localStorage.getItem('threads') || '[]')) threadCache.set(n, v); } catch (e) {}
function cacheThread(d) {
  threadCache.delete(d.num);
  threadCache.set(d.num, JSON.stringify({...d, live: null, decision: null, suggested_reply: ""}));   // 进行中、等你定这些只认新鲜的
  while (threadCache.size > 8) threadCache.delete(threadCache.keys().next().value);
  clearTimeout(cacheThread.t);
  cacheThread.t = setTimeout(saveThreads, 1500);
}
function clearThreads() { threadCache.clear(); clearTimeout(cacheThread.t); cacheThread.t = 0; try { localStorage.removeItem('threads'); } catch (e) {} }
function saveThreads() { try { localStorage.setItem('threads', JSON.stringify([...threadCache])); } catch (e) {} }
addEventListener('pagehide', () => { if (cacheThread.t) saveThreads(); });
function showCached(num) {
  const v = threadCache.get(num);
  if (v) try { renderThread({...JSON.parse(v), cached: true, queue: []}); } catch (e) {}
}

let threadRequested = 0, threadApplied = 0, retryThread = 0;
async function loadThread() {
  // 后台通知仍更新列表；只有实际打开对话时才读取，避免请求顺带清掉未读。
  if (!sel || document.hidden || (matchMedia('(max-width:820px)').matches && !$('#app').classList.contains('in'))) return;
  const hit = searchHit, feed = $('#feed'), num = sel, request = ++threadRequested;
  const acknowledged = new Set((pending[num] || []).filter(p => p.acked));
  const current = () => num === sel && feed === $('#feed') && hit === searchHit;
  const retry = () => {
    if (!current() || request < threadApplied) return;
    clearTimeout(retryThread);
    retryThread = setTimeout(() => { if (current()) loadThread(); }, 3000);
  };
  try {
    const suffix = feed?.dataset?.full ? '?full=1' : hit ? '?' + new URLSearchParams({source: hit.source, target: hit.target}) : '';
    const d = await api('thread/' + num + suffix, null, {signal: AbortSignal.timeout(60000), priority: 'high'});
    if (request < threadApplied || !current()) return;
    if (d.num !== num) throw new Error('对话详情返回异常');
    threadApplied = request;
    clearTimeout(retryThread);
    if (d.redirect) { await loadSessions(); if (request === threadApplied && feed === $('#feed') && sel === d.num) followRelay(d.redirect); return; }

    if (hit && !hit.jumped && !d.items.some(i => i.search_hit)) {
      searchHit = null;
      toast('这条消息已变动，请重新搜索');
    }
    if (d.usage?.busy === false && acknowledged.size) {
      pending[num] = (pending[num] || []).filter(p => !acknowledged.has(p));
    }
    const key = JSON.stringify(d) + JSON.stringify(pending[d.num] || []);
    const selText = getSelection && getSelection(); const reading = selText && !selText.isCollapsed && $('#feed') && $('#feed').contains(selText.anchorNode);
    const editingInline = !!document.querySelector('#col .you-edit')
      || !!document.activeElement?.closest?.('#col blockquote.bq-editing');
    if (key !== lastKey && (reading || editingInline)) { retry(); return; }
    if (key !== lastKey) {
      if (!hit && !feed?.dataset?.full) cacheThread(d);
      const apply = () => {
        if (!current()) return;
        renderThread(d);
        lastKey = key;
        // 服务端已在读取完成回复时标记已读，让新完成及时归回原任务分类。
        if (!d.live && sessions.some(s => s.num === d.num && s.unread)) loadSessions();
      };
      // 如果已有缓存内容展示中且正在滑入，等滑入落定再更新 DOM，避免动画中途卡顿
      if (typeof navAnimating !== 'undefined' && navAnimating && $('#col')?.querySelector('[data-message]')) {
        threadDeferred = apply;
      } else {
        apply();
      }
    }
  } catch (e) { if (e.message !== 'login') { console.warn(e); retry(); } }
}

function shrink(file) {
  return new Promise((res, reject) => {
    const img = new Image(), url = URL.createObjectURL(file);
    img.onload = () => {
      const k = Math.min(1, 1600 / Math.max(img.width, img.height));
      const c = document.createElement('canvas'); c.width = img.width * k; c.height = img.height * k;
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url);
      res(c.toDataURL('image/jpeg', .86));
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('image')); };
    img.src = url;
  });
}

