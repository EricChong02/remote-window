// 引擎归类（供列表右侧渐变色晕与模型按钮使用）；engTag 保留给管理页用量统计
const engKey = e => e === 'codex' || e === 'gpt' ? 'gpt' : e === 'gemini' ? 'gemini' : ['claude', 'sonnet', 'opus', 'fable'].includes(e) ? 'claude' : '';
const engTag = e => e === 'codex' || e === 'gpt' ? '<span class="eng" title="GPT 对话">GPT</span>'
  : e && e !== 'claude' ? `<span class="eng" title="用 ${esc(e)} 做的">${({kimi: 'Kimi', gemini: 'Gemini', deepseek: 'DeepSeek'})[e] || esc(e)}</span>` : '';
// 总管（super_agent）：给总管的消息开头的标记；“期间的情况”拆成一张折叠卡，后面的话照常显示
const SA_TAGS = ['【回报】', '【退回】', '【要用户定】', '【重启】'];
function saSplit(it) {
  const P = '【期间的情况】';
  if (it.who !== 'you' || !(it.text || '').startsWith(P)) return [it];
  const cut = it.text.indexOf('\n\n');
  const notes = (cut < 0 ? it.text : it.text.slice(0, cut)).slice(P.length).trim();
  const rest = cut < 0 ? '' : it.text.slice(cut + 2);
  const inNote = it.search_hit && (!rest || notes.toLowerCase().includes((searchHit?.q || '').toLowerCase()));
  return [{who: 'note', text: `期间的情况 · ${notes.split('\n').length} 条`, sa: notes, search_hit: inNote}]
    .concat(rest ? [{...it, text: rest, search_hit: it.search_hit && !inNote}] : []);
}
let taskGrouping = false, taskGroupAttempt = 0;
let projects = {}, activeProject = '';
let listLimit = 60;
function changeProject(name) {
  activeProject = name; listLimit = 60;
  try { sessionStorage.setItem('taskProject:' + me.name, name); } catch (_) {}
  if (typeof isSearchOpen === 'function' && isSearchOpen()) closeSearch(true);
  if (isSinglePane()) {
    renderSide();
    $('#list').closest('.scroll').scrollTop = 0;
  } else {
    goList();
    $('#list').closest('.scroll').scrollTop = 0;
    if ($('#main .newv')) openNew();
  }
}
// 项目是搜索框下的一排筛选标签（2026-12-07 原来点进项目再“全部项目”退出来的做法太绕）
// 标签上只标要你处理的（等你 / 出错）和在做的，不写对话总数
function renderProjectBar() {
  const bar = $('#projBar'); if (!bar) return;
  const names = Object.keys(projects);
  bar.hidden = !names.length;
  if (!names.length) { bar.innerHTML = ''; return; }
  const mark = n => {
    const xs = sessions.filter(s => s.task_group === n);
    return xs.some(s => ['awaiting', 'error'].includes(s.status)) ? '<i class="pdot w" title="有等你处理的"></i>'
      : xs.some(s => ['running', 'queued'].includes(s.status)) ? '<i class="pdot r" title="有在做的"></i>' : '';
  };
  const keep = bar.querySelector('.pchips')?.scrollLeft || 0;
  bar.innerHTML = '<div class="pchips" role="tablist" aria-label="按项目看">' + ['', ...names].map(n =>
    `<button class="pchip ${n === activeProject ? 'on' : ''}" role="tab" aria-selected="${n === activeProject}" data-project="${esc(n)}">${n ? esc(n) : '全部'}${n ? mark(n) : ''}</button>`).join('') + '</div>';
  const row = bar.querySelector('.pchips'); row.scrollLeft = keep;
  bar.querySelectorAll('[data-project]').forEach(el => el.onclick = () => { if (el.dataset.project !== activeProject) changeProject(el.dataset.project); });
  const on = bar.querySelector('.pchip.on');
  if (on && (on.offsetLeft < row.scrollLeft || on.offsetLeft + on.offsetWidth > row.scrollLeft + row.clientWidth)) row.scrollLeft = on.offsetLeft - 12;
}
function preserveSideScroll(fn) {
  const sc = $('#list')?.closest('.scroll');
  const top = sc ? sc.scrollTop : 0;
  fn();
  if (sc && top > 0) {
    sc.scrollTop = top;
    requestAnimationFrame(() => { if (sc.isConnected && sc.scrollTop === 0 && top > 0) sc.scrollTop = top; });
  }
}
// 列表：置顶、现在（等你 / 在做 / 刚做完），其余按时间分今天、昨天、本周、更早；选了项目就只看这个项目的
function renderProjects() {
  preserveSideScroll(() => {
    const rows = activeProject ? sessions.filter(s => s.task_group === activeProject) : sessions;
    const section = (label, xs) => xs.length ? '<div class="label">' + label + '</div>' + xs.map(sideRow).join('') : '';
    const byDate = (a, b) => b.updated - a.updated;
    const d0 = new Date(); d0.setHours(0, 0, 0, 0);
    const today = d0 / 1000, cuts = [['今天', today], ['昨天', today - 86400], ['本周', today - 6 * 86400], ['更早', -Infinity]];
    const recent = rows.filter(s => !s.pinned && !NOW(s)).sort(byDate), shown = recent.slice(0, listLimit);
    const timeline = cuts.map(([label, t], i) => section(label, shown.filter(s => s.updated >= t && (i === 0 || s.updated < cuts[i - 1][1])))).join('');
    const more = recent.length > shown.length ? `<button class="list-more" id="listMore">再显示 ${Math.min(100, recent.length - shown.length)} 条 · 还有 ${recent.length - shown.length} 条</button>` : '';
    $('#list').innerHTML = section('置顶', rows.filter(s => s.pinned).sort(byDate))
      + section('现在', rows.filter(s => !s.pinned && NOW(s)).sort((a,b) => RANK(a)-RANK(b) || byDate(a,b)))
      + timeline + more
      || `<div class="note" style="padding:10px">${activeProject ? esc(activeProject) + '还没有对话，点右上角新建' : '还没有对话'}</div>`;
    if ($('#listMore')) $('#listMore').onclick = () => { listLimit += 100; renderProjects(); };
    wireRows(); renderSum(); if (typeof updateDrawerBadge === 'function') updateDrawerBadge();
  });
}
function groupPreferences() {
  try { return JSON.parse(localStorage.getItem('taskGroupOpen:' + (me.name || '')) || '{}'); } catch (_) { return {}; }
}
async function organizeTasks(force = false) {
  if (me.role !== 'admin' || taskGrouping || (!force && Date.now() - taskGroupAttempt < 300000)) return;
  taskGroupAttempt = Date.now(); taskGrouping = true; renderSide();
  try {
    const r = await api('task-groups', {force});
    if (r.ok && r.count) toast(`已用 ${r.model} 整理 ${r.count} 个对话`);
    else if (!r.ok && force) toast(r.error || '正在整理，请稍后查看');
  } catch (_) { if (force) toast('整理暂未完成，请稍后重试'); }
  finally { taskGrouping = false; await loadSessions(); }
}
// 侧栏分为置顶、现在（要你看 / 在做 / 刚做完的，按急缓排）、任务（其余按任务收起来）
// 平时的对话一行：名字左、时间右；有状态（在做、等你、出错、做完了）才多一行说明
function rowState(s) {
  if (s.status === 'awaiting') return s.detail || '等你确认';
  if (s.status === 'running') {
    if (s.detail?.startsWith('正在压缩')) return '正在压缩上下文';
    if (s.plan?.length) {
      const done = s.plan.filter(step => step.status === 'done').length;
      const current = s.plan.filter(step => step.status === 'doing').map(step => step.text).join('、');
      return `已完成 ${done}/${s.plan.length}${current ? ' · ' + current : ''}`;
    }
    return s.last_step ? '最近操作 · ' + s.last_step : '正在处理';
  }
  if (['queued', 'error', 'paused'].includes(s.status)) return statusText(s);
  return s.suggest ? '有建议' : s.unread ? '已完成' : '';
}
function elapsedLabel(s) {
  if (!s.started || !['running', 'awaiting'].includes(s.status)) return '';
  return `<small class="elapsed">已用 <span class="tick" data-t0="${Number(s.started)}">${dur(Date.now() / 1000 - s.started)}</span></small>`;
}
const NOW = s => ['awaiting', 'error', 'running', 'queued', 'paused'].includes(s.status) || s.unread || s.suggest;
const RANK = s => ['awaiting', 'error', 'running', 'queued', 'paused', 'idle'].indexOf(s.status);
function sideRow(s) {
  const state = rowState(s), ek = engKey(s.engine), timeText = s.updated ? ago(s.updated) : '';
  const tip = timeText ? `${s.name} · ${timeText}` : s.name;
  return `<button class="item ${s.status} ${s.suggest ? 'suggest' : ''} ${s.unread && s.num !== sel ? 'unread' : ''} ${s.num === sel ? 'sel' : ''} ${state ? '' : 'one'}" data-n="${s.num}"${ek ? ` data-engine="${ek}"` : ''} title="${esc(tip)}">
      <span class="tx"><div class="nl"><span class="nm">${esc(s.name)}</span><span class="tm">${esc(timeText)}</span></div>${state ? `<div class="st"><span class="dot"></span><span class="sx" title="${esc(state)}">${esc(state)}</span>${elapsedLabel(s)}</div>` : ''}</span><span class="more" data-m="${s.num}">⋯</span></button>`;
}
function renderSide() {
  if (typeof navAnimating !== 'undefined' && navAnimating) { sideDeferred = true; return; }
  renderSideNow();
}
function renderSideNow() {
  preserveSideScroll(() => {
    renderProjectBar();
    XE.emit('side', {query: '', project: activeProject, folder: projects[activeProject] || ''});
    if (Object.keys(projects).length) return renderProjects();
    const prefs = groupPreferences(), buckets = new Map(), pinned = [], now = [];
    for (const s of sessions) {
      if (s.pinned) pinned.push(s);
      else if (NOW(s)) now.push(s);
      else {
        const name = s.task_group || '待整理';
        if (!buckets.has(name)) buckets.set(name, []);
        buckets.get(name).push(s);
      }
    }
    pinned.sort((a, b) => b.updated - a.updated);
    now.sort((a, b) => RANK(a) - RANK(b) || b.updated - a.updated);
    const groups = [...buckets].sort((a, b) => Math.max(...b[1].map(s => s.updated)) - Math.max(...a[1].map(s => s.updated)));
    const group = ([name, xs]) => {
      const open = prefs[name] ?? xs.some(s => s.num === sel);
      xs.sort((a, b) => b.updated - a.updated);
      return `<details class="task-group" data-group="${esc(name)}" ${open ? 'open' : ''}><summary>${ICON.chev}<b>${esc(name)}</b><small>${xs.length}</small></summary><div class="task-rows">${xs.map(sideRow).join('')}</div></details>`;
    };
    const html = (pinned.length ? `<div class="label">置顶</div>${pinned.map(sideRow).join('')}` : '')
      + (now.length ? `<div class="label">现在</div>${now.map(sideRow).join('')}` : '')
      + (groups.length ? `<div class="label">${taskGrouping ? '任务 · 正在整理…' : '任务'}</div>${groups.map(group).join('')}` : '');
    $('#list').innerHTML = html || `<div class="note" style="padding:10px">还没有对话</div>`;
    document.querySelectorAll('.task-group').forEach(el => el.ontoggle = () => {
      const prefs = groupPreferences(); prefs[el.dataset.group] = el.open;
      try { localStorage.setItem('taskGroupOpen:' + (me.name || ''), JSON.stringify(prefs)); } catch (_) {}
    });
    wireRows();
    renderSum();
    if (typeof updateDrawerBadge === 'function') updateDrawerBadge();
  });
}

// ---------- 列表：搜索、长按菜单（改名 / 删除）；已取消左滑删除，侧栏左滑统一拉回对话页 ----------
let query = '', searchSeq = 0, searchPage = 1;
function swCloseAll() {}
async function delSession(num) {
  const s = sessions.find(x => x.num === num); if (!s) return;
  if (await manage(num, 'delete')) {
    speechPlayer.deleted(num);
    if (sel === num) {
      if (isSinglePane()) { openNew(true, '', true); openDrawer(true); }
      else openNew(true);
    }
    toast(`已删除“${s.name.slice(0, 10)}${s.name.length > 10 ? '…' : ''}”`, '撤销', () => restore(num));
  }
}
function openSessionInNewWindow(num) {
  if (!num) return;
  if (window.__rwMac && typeof window.__rwMac.openInNewWindow === 'function') {
    window.__rwMac.openInNewWindow(num);
  } else {
    window.open(location.pathname + '#s' + num, '_blank');
  }
}
function wireRows() {
  document.querySelectorAll('#list .item[data-n]').forEach(b => {
    let timer = 0, longed = false, x0 = 0, y0 = 0;
    b.onclick = e => {
      if (longed) { longed = false; return; }
      const m = e.target.closest('.more'); if (m) { e.stopPropagation(); return rowMenu(+b.dataset.n); }
      const num = +b.dataset.n;
      const hit = b.dataset.target ? {source: num, target: b.dataset.target, q: b.dataset.query} : null;
      if (b.dataset.del) return restore(num, true, hit);
      if (e.metaKey || e.ctrlKey) { e.preventDefault(); return openSessionInNewWindow(num); }
      openSession(num, false, null, hit);
    };
    b.onauxclick = e => {
      if (e.button !== 1 || b.dataset.del || e.target.closest('.more')) return;
      e.preventDefault();
      openSessionInNewWindow(+b.dataset.n);
    };
    // 手机上长按 0.5 秒出菜单（删除 / 置顶 / 改名等）；手指移动（上下滚动或左滑收起抽屉）即取消长按
    b.addEventListener('touchstart', e => {
      longed = false;
      const t = e.touches[0];
      x0 = t.clientX; y0 = t.clientY;
      timer = setTimeout(() => { longed = true; navigator.vibrate && navigator.vibrate(10); rowMenu(+b.dataset.n); }, 500);
    }, {passive: true});
    b.addEventListener('touchmove', e => {
      if (!timer) return;
      const t = e.touches[0];
      if (Math.hypot(t.clientX - x0, t.clientY - y0) > 8) { clearTimeout(timer); timer = 0; }
    }, {passive: true});
    const endPress = () => { if (timer) { clearTimeout(timer); timer = 0; } };
    b.addEventListener('touchend', endPress, {passive: true});
    b.addEventListener('touchcancel', endPress, {passive: true});
    b.oncontextmenu = e => { e.preventDefault(); rowMenu(+b.dataset.n); };
  });
}
async function manage(num, action, value) {
  const r = await api('manage/' + num, {action, value});
  if (!r.ok) { toast(r.error || '没改成，再试一次'); return false; }
  await loadSessions(); if (typeof isSearchOpen === 'function' && isSearchOpen()) { if (query) renderSearch(); else renderSearchEmpty(); } return true;
}
function sheet(html) {
  const el = document.createElement('div'); el.className = 'amenu'; el.innerHTML = `<div class="box">${html}</div>`;
  el.onclick = e => { if (e.target === el) el.remove(); };
  document.body.appendChild(el); return el;
}
function scheduleDate(ts) {
  return ts ? new Intl.DateTimeFormat('zh-CN', {timeZone:'Asia/Taipei', month:'numeric', day:'numeric', weekday:'short', hour:'2-digit', minute:'2-digit', hourCycle:'h23'}).format(new Date(ts * 1000)) : '—';
}
function scheduleLocal(ts) {
  return new Intl.DateTimeFormat('sv-SE', {timeZone:'Asia/Taipei', year:'numeric', month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit', hourCycle:'h23'}).format(new Date(ts * 1000)).replace(' ', 'T');
}
function scheduleModal(html) {
  const el = sheet(html); el.classList.add('schedule-dialog');
  const box = el.querySelector('.box'); box.setAttribute('role','dialog'); box.setAttribute('aria-modal','true'); box.setAttribute('aria-label','定时任务');
  el.addEventListener('keydown', e => { if (e.key === 'Escape') el.remove(); });
  return el;
}
async function openSchedules() {
  const el = scheduleModal(`<div class="schedule-head"><h2>定时任务</h2><button id="scheduleClose" aria-label="关闭"><svg viewBox="0 0 24 24"><path d="m6 6 12 12M18 6 6 18"/></svg></button></div><div id="scheduleRows" class="schedule-rows">正在读取…</div><button class="on" id="scheduleNew">新建定时任务</button>`);
  el.querySelector('#scheduleClose').onclick = () => el.remove();
  el.querySelector('#scheduleNew').onclick = () => { el.remove(); scheduleForm(); };
  el.querySelector('#scheduleClose').focus();
  const states = {idle:'待执行',dispatching:'正在提交',submitted:'排队中',running:'执行中',completed:'已完成',failed:'执行失败',uncertain:'待确认'};
  let tasks = [];
  async function load() {
    try {
      const d = await api('schedules'); if (!el.isConnected) return;
      tasks = d.tasks || [];
      if (d.error) { el.querySelector('#scheduleRows').textContent = d.error; return; }
      el.querySelector('#scheduleRows').innerHTML = tasks.length ? tasks.map(t => `<article class="schedule-card"><div class="schedule-card-top"><h3>${esc(t.title)}</h3><span class="${['failed','uncertain'].includes(t.state) ? 'bad' : ''}">${['failed','uncertain'].includes(t.state) ? states[t.state] : !t.enabled && !['submitted','running','dispatching'].includes(t.state) ? (t.kind === 'once' && t.state === 'completed' ? '已完成' : '已暂停') : states[t.state] || t.state}</span></div>
        <div class="schedule-meta">${t.kind === 'once' ? '单次' : t.kind === 'daily' ? '每天' : '每周' + ['一','二','三','四','五','六','日'][t.weekday]} · ${t.kind === 'once' ? scheduleDate(Date.parse(t.run_at)/1000) : esc(t.time)} · ${esc((modelOpts.find(m => m[0] === t.model) || [, '继承 / 自动'])[1])}</div>
        ${t.enabled && t.next_at ? `<div class="schedule-meta">下次：${scheduleDate(t.next_at)}</div>` : ''}
        ${t.error ? `<div class="schedule-error">${esc(t.error)}</div>` : ''}
        <div class="schedule-tools">${t.target ? `<button data-open="${t.target}">查看对话</button>` : ''}<button data-edit="${t.id}">${t.kind === 'once' && !t.next_at ? '重新安排' : '修改'}</button>${t.kind === 'once' && !t.next_at ? '' : `<button data-action="${t.enabled ? 'pause' : 'resume'}" data-id="${t.id}">${t.enabled ? '暂停' : '恢复'}</button>`}<button class="bad" data-action="delete" data-id="${t.id}">删除</button></div></article>`).join('') : '<div class="schedule-empty">还没有定时任务</div>';
    } catch (e) { if (el.isConnected) el.querySelector('#scheduleRows').textContent = '暂时读不到任务，请稍后重试'; }
  }
  el.querySelector('#scheduleRows').onclick = async e => {
    const b = e.target.closest('button'); if (!b) return;
    if (b.dataset.open) { el.remove(); openSession(+b.dataset.open); return; }
    if (b.dataset.edit) { const t = tasks.find(t => t.id === b.dataset.edit); el.remove(); scheduleForm(t); return; }
    if (b.dataset.action) {
      if (b.dataset.action === 'delete' && b.dataset.confirm !== 'yes') { b.dataset.confirm = 'yes'; b.textContent = '再次点击删除'; return; }
      b.disabled = true;
      const d = await api('schedules', {action:b.dataset.action,id:b.dataset.id}).catch(() => null);
      if (!d?.ok) toast(d?.error || '没改成功，请重试');
      await load();
    }
  };
  await load();
  const timer = setInterval(() => { if (!el.isConnected) clearInterval(timer); else load(); }, 5000);
}
async function scheduleForm(task = {}) {
  await loadSessions();
  const el = scheduleModal(`<div class="schedule-head"><h2>${task.id ? '修改定时任务' : '新建定时任务'}</h2><button id="scheduleBack" aria-label="返回"><svg viewBox="0 0 24 24"><path d="m15 5-7 7 7 7"/></svg></button></div>
    <form class="schedule-form"><label>名称<input name="title" maxlength="80" placeholder="例如：早间要闻" value="${esc(task.title || '')}"></label>
    <label>要做的事<textarea name="prompt" required maxlength="20000" rows="3" placeholder="写清希望远窗完成的任务">${esc(task.prompt || '')}</textarea></label>
    <div class="schedule-grid"><label>执行频率<select name="kind"><option value="once">单次</option><option value="daily">每天</option><option value="weekly">每周</option></select></label><label id="scheduleWeek">星期<select name="weekday">${['周一','周二','周三','周四','周五','周六','周日'].map((t,i)=>`<option value="${i}">${t}</option>`).join('')}</select></label></div>
    <label id="scheduleOnce">执行日期与时间<input type="datetime-local" name="run_at"></label><label id="scheduleClock">执行时刻<input type="time" name="time"></label>
    <div class="schedule-meta">按台北时间执行</div>
    <label>在哪个对话执行<select name="target"><option value="">新开专用对话</option>${sessions.filter(s=>s.engine !== "claude").map(s=>`<option value="${s.num}">#${s.num} ${esc(s.name)}</option>`).join('')}</select></label>
    <label id="scheduleFolder">工作文件夹<select name="folder"><option value="">独立临时文件夹</option>${folders.map(f=>`<option value="${esc(f)}">${esc(f)}</option>`).join('')}</select></label>
    <div class="schedule-grid"><label>模型<select name="model"><option value="auto">继承 / 自动</option>${modelOpts.filter(([k])=>!['opus','sonnet','haiku','fable'].includes(k)).map(([k,t])=>`<option value="${k}">${esc(t)}</option>`).join('')}</select></label><label>思考深度<select name="effort">${EFFORT_OPTS.map(([k,t])=>`<option value="${k}">${t}</option>`).join('')}</select></label></div>
    <div class="schedule-error" id="scheduleError" role="alert" hidden></div><button class="on" type="submit">保存任务</button></form>`);
  const form = el.querySelector('form'), field = k => form.elements.namedItem(k);
  field('kind').value = task.kind || 'once'; field('weekday').value = task.weekday ?? 0; field('time').value = task.time || '08:00';
  field('run_at').value = scheduleLocal(task.kind === 'once' && task.run_at ? Date.parse(task.run_at)/1000 : Date.now()/1000+3600);
  field('target').value = task.target || ''; field('folder').value = task.folder || ''; field('model').value = task.model || 'auto'; field('effort').value = task.effort || 'medium';
  const change = () => { el.querySelector('#scheduleOnce').hidden = field('kind').value !== 'once'; el.querySelector('#scheduleClock').hidden = field('kind').value === 'once'; el.querySelector('#scheduleWeek').hidden = field('kind').value !== 'weekly'; el.querySelector('#scheduleFolder').hidden = !!field('target').value; };
  field('kind').onchange = change; field('target').onchange = change; change();
  el.querySelector('#scheduleBack').onclick = () => { el.remove(); openSchedules(); };
  form.onsubmit = async e => {
    e.preventDefault(); const b = form.querySelector('button[type=submit]'); b.disabled = true;
    const data = Object.fromEntries(new FormData(form)); data.action = 'save'; if (task.id) data.id = task.id;
    const d = await api('schedules', data).catch(() => null);
    if (!d?.ok) { const err = el.querySelector('#scheduleError'); err.hidden = false; err.textContent = d?.error || '没保存成功，请重试'; b.disabled = false; return; }
    el.remove(); openSchedules();
  };
}

function rowMenu(num) {
  const s = sessions.find(x => x.num === num); if (!s) return;
  const macApp = document.documentElement.classList.contains('macos-app');
  const el = sheet(`<div class="t">${esc(s.name)}</div>
    ${macApp ? `<button data-a="newwin"><svg viewBox="0 0 24 24" style="width:18px;height:18px" aria-hidden="true"><rect x="3" y="5" width="14" height="12" rx="2"/><path d="M9 17v2a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-2"/></svg>在新窗口打开</button>` : ''}
    <button data-a="pin"><svg viewBox="0 0 24 24" style="width:18px;height:18px" aria-hidden="true"><path d="m15 3 6 6-3 1-4 4v3l-7-7h3l4-4zM10 14l-6 6"/></svg>${s.pinned ? '取消置顶' : '置顶'}</button>
    <button data-a="share"><svg viewBox="0 0 24 24" style="width:18px;height:18px" aria-hidden="true"><path d="M12 3v12M8 7l4-4 4 4"/><path d="M4 13v5a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5"/></svg>分享对话</button>
    <button data-a="rename"><svg viewBox="0 0 24 24" style="width:18px;height:18px"><path d="M4 20h4L19 9l-4-4L4 16z"/></svg>改名</button>
    <button data-a="task_group">${ICON.list}${Object.keys(projects).length ? '移到项目' : '移到任务分组'}</button>
    ${['awaiting', 'error'].includes(s.status) && !(s.detail || '').startsWith('等你确认') ? `<button data-a="dismiss"><svg viewBox="0 0 24 24" style="width:18px;height:18px"><path d="m6 6 12 12M18 6 6 18"/></svg>不用回答了（清掉这个状态）</button>` : ''}
    <div class="sep"></div><button class="del" data-a="del"><svg viewBox="0 0 24 24" style="width:18px;height:18px"><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3"/></svg>删除</button>`);
  el.querySelectorAll('button').forEach(b => b.onclick = async () => {
    const a = b.dataset.a;
    if (a === 'newwin') {
      el.remove();
      openSessionInNewWindow(num);
    } else if (a === 'pin') {
      el.remove();
      await manage(num, 'pin', !s.pinned);
    } else if (a === 'share') {
      el.remove();
      openShareDialog(num);
    } else if (a === 'rename') {
      el.querySelector('.box').innerHTML = `<div class="t">改名</div><input id="rn" value="${esc(s.name)}" maxlength="40" enterkeyhint="done"><button class="on" id="rok">好</button>`;
      const inp = el.querySelector('#rn'); inp.focus(); inp.select();
      const ok = async () => { const v = inp.value.trim(); if (!v) return; el.remove(); manage(num, 'rename', v); };
      el.querySelector('#rok').onclick = ok; inp.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) ok(); };
    } else if (a === 'task_group') {
      if (Object.keys(projects).length) {
        el.querySelector('.box').innerHTML = '<div class="t">移到项目</div>' + Object.keys(projects).map(n =>
          '<button data-move="' + esc(n) + '" class="' + (n === s.task_group ? 'on' : '') + '">' + esc(n) + '</button>').join('');
        el.querySelectorAll('[data-move]').forEach(button => button.onclick = async () => {
          if (await manage(num, 'task_group', button.dataset.move)) el.remove();
        });
        return;
      }
      const names = [...new Set(sessions.map(x => x.task_group).filter(Boolean))];
      el.querySelector('.box').innerHTML = `<div class="t">移到任务分组</div><input id="tg" list="taskNames" value="${esc(s.task_group || '')}" maxlength="24" placeholder="选择已有任务，或输入新任务名"><datalist id="taskNames">${names.map(n => `<option value="${esc(n)}"></option>`).join('')}</datalist><button class="on" id="tgok">保存</button>`;
      const inp = el.querySelector('#tg'); inp.focus();
      const save = async () => { const value = inp.value.trim(); if (value.length < 2) return toast('任务名至少2个字'); if (await manage(num, 'task_group', value)) { el.remove(); toast('已归组，自动整理会保留你的选择'); } };
      el.querySelector('#tgok').onclick = save;
      inp.onkeydown = e => { if (e.key === 'Enter' && !e.isComposing) save(); };
    } else if (a === 'dismiss') {
      el.remove(); if (await manage(num, 'dismiss')) { if (sel === num) { lastKey = ''; loadThread(); } toast('已清掉这个状态'); }
    } else if (a === 'del') {
      el.remove();
      if (await manage(num, 'delete')) {
        speechPlayer.deleted(num);
        if (sel === num) {
          if (isSinglePane()) { openNew(true, '', true); openDrawer(true); }
          else openNew(true);
        }
        toast(`已删除“${s.name.slice(0, 10)}${s.name.length > 10 ? '…' : ''}”`, '撤销', () => restore(num));
      }
    }
  });
}
async function restore(num, open, hit) {
  if (await manage(num, 'restore') && open) { closeSearch(true); openSession(num, false, null, hit); }
}
let toastEl = null, toastTimer = 0;
function toast(text, btn, fn, ms = 5000) {
  if (toastEl) toastEl.remove(); clearTimeout(toastTimer);
  toastEl = document.createElement('div'); toastEl.className = 'toast';
  toastEl.innerHTML = `<span>${esc(text)}</span>${btn ? `<button>${esc(btn)}</button>` : ''}`;
  if (btn) toastEl.querySelector('button').onclick = () => { toastEl.remove(); toastEl = null; fn(); };
  document.body.appendChild(toastEl);
  toastTimer = setTimeout(() => { if (toastEl) { toastEl.remove(); toastEl = null; } }, ms);
}
// 独立搜索层：手机端全屏展开、电脑端居中浮层；点结果即关闭，侧栏始终保持对话列表
let searchAbort = null, searchActiveIdx = -1;
const RECENT_SEARCH_LIMIT = 6;
function isSearchOpen() {
  const ov = $('#searchOverlay');
  return !!(ov && !ov.hidden);
}
function recentSearchKey() {
  return 'recentSearch:' + (me?.name || '');
}
function loadRecentSearches() {
  try {
    const xs = JSON.parse(localStorage.getItem(recentSearchKey()) || '[]');
    return Array.isArray(xs) ? xs.filter(x => typeof x === 'string' && x.trim()).slice(0, RECENT_SEARCH_LIMIT) : [];
  } catch (_) { return []; }
}
function saveRecentSearch(term) {
  const t = (term || '').trim();
  if (!t) return;
  const tl = t.toLowerCase();
  const next = [t, ...loadRecentSearches().filter(x => x.toLowerCase() !== tl)].slice(0, RECENT_SEARCH_LIMIT);
  try { localStorage.setItem(recentSearchKey(), JSON.stringify(next)); } catch (_) {}
}
function clearRecentSearches() {
  try { localStorage.removeItem(recentSearchKey()); } catch (_) {}
  renderRecentSearches();
}
function renderRecentSearches() {
  const box = $('#searchRecent');
  if (!box) return;
  if (query) { box.hidden = true; box.innerHTML = ''; return; }
  const xs = loadRecentSearches();
  if (!xs.length) { box.hidden = true; box.innerHTML = ''; return; }
  box.hidden = false;
  box.innerHTML = `<span class="sr-title">最近搜索</span><div class="sr-chips">${xs.map(t => `<button type="button" class="sr-chip" data-term="${esc(t)}">${esc(t)}</button>`).join('')}</div><button type="button" class="sr-clear" id="srClear">清除</button>`;
  box.querySelectorAll('.sr-chip').forEach(b => b.onclick = () => {
    const term = b.dataset.term || '';
    if ($('#q')) { $('#q').value = term; $('#q').focus(); }
    setQuery(term);
  });
  const clr = box.querySelector('#srClear');
  if (clr) clr.onclick = () => { clearRecentSearches(); $('#q')?.focus(); };
}
function setQuery(v) {
  if (query !== v.trim()) searchPage = 1;
  query = v.trim();
  searchActiveIdx = -1;
  $('#find')?.classList.toggle('has', !!v);
  if (!query && searchAbort) { searchAbort.abort(); searchAbort = null; }
  if (!isSearchOpen()) return;
  if (query) renderSearch();
  else renderSearchEmpty();
}
const hl = (t, q) => {
  if (!q) return esc(t);
  const i = t.toLowerCase().indexOf(q.toLowerCase());
  return i < 0 ? esc(t) : esc(t.slice(0, i)) + '<mark>' + esc(t.slice(i, i + q.length)) + '</mark>' + esc(t.slice(i + q.length));
};
function searchRowHTML(r, q, del) {
  const ek = engKey(r.engine);
  const moreHits = !del && Array.isArray(r.hits) && r.hits.length > 1 ? r.hits.slice(1) : [];
  const badge = r.hit_count > 1
    ? `<button type="button" class="shit-badge" data-expand="${r.num}" aria-expanded="false" title="查看这个对话里的其他命中">${r.hit_count} 处</button>`
    : '';
  const time = del ? '' : (r.updated ? `<span class="stm">${esc(ago(r.updated))}</span>` : '');
  const subHits = moreHits.length
    ? `<div class="shit-more" data-more-for="${r.num}" hidden>${moreHits.map(h => `<button type="button" class="shit-sub" data-n="${r.num}" data-target="${esc(h.target)}" data-query="${esc(q)}"><span class="shit">${h.who === 'you' ? '你' : '回复'}：${hl(h.snippet, q)}</span></button>`).join('')}${r.hit_count > r.hits.length ? `<div class="shit-cap">已显示最近 ${r.hits.length} 处，共 ${r.hit_count} 处</div>` : ''}</div>`
    : '';
  return `<div class="srow"><div class="sitem ${r.num === sel ? 'sel' : ''} ${del || r.snippet ? '' : 'one'}" role="option" tabindex="-1" data-n="${r.num}"${ek ? ` data-engine="${ek}"` : ''}${r.target ? ` data-target="${esc(r.target)}" data-query="${esc(q)}"` : ''}${del ? ' data-del="1"' : ''}><div class="snl"><span class="snm">${hl(r.name, q)}</span><span class="smeta">${badge}${time}</span></div>${del ? `<div class="sst">${r.hidden_at ? agoDays(r.hidden_at).replace('动过', '') + '删除 · 点一下找回' : '已删除 · 点一下找回'}</div>` : ''}${r.snippet ? `<div class="shit">${r.who === 'you' ? '你' : '回复'}：${hl(r.snippet, q)}</div>` : ''}</div>${subHits}</div>`;
}
function openSearchResult(el, e) {
  const num = +el.dataset.n;
  if (!num) return;
  const q = el.dataset.query || query;
  if (q) saveRecentSearch(q);
  const hit = el.dataset.target ? {source: num, target: el.dataset.target, q} : null;
  if (el.dataset.del) return restore(num, true, hit);
  if (e && (e.metaKey || e.ctrlKey || e.button === 1)) {
    e.preventDefault();
    closeSearch(true);
    return openSessionInNewWindow(num);
  }
  closeSearch(true);
  openSession(num, false, null, hit);
}
function syncSearchActive(items) {
  items.forEach((el, i) => el.classList.toggle('active', i === searchActiveIdx));
  if (searchActiveIdx >= 0 && items[searchActiveIdx]) {
    items[searchActiveIdx].scrollIntoView({block: 'nearest'});
  }
}
function wireSearchList() {
  const root = $('#searchList');
  if (!root) return;
  root.querySelectorAll('.sitem[data-n], .shit-sub[data-n]').forEach(el => {
    el.onclick = e => {
      if (e.target.closest('.shit-badge')) return;
      openSearchResult(el, e);
    };
    el.onauxclick = e => {
      if (e.button !== 1 || el.dataset.del || e.target.closest('.shit-badge')) return;
      openSearchResult(el, e);
    };
  });
  root.querySelectorAll('.shit-badge[data-expand]').forEach(btn => {
    btn.onclick = e => {
      e.stopPropagation();
      const box = btn.closest('.srow')?.querySelector('.shit-more');
      if (!box) return;
      const opening = box.hidden;
      box.hidden = !opening;
      btn.setAttribute('aria-expanded', opening ? 'true' : 'false');
      btn.classList.toggle('on', opening);
    };
  });
}
function renderSearchEmpty() {
  const root = $('#searchList');
  if (!root) return;
  renderRecentSearches();
  const recent = (sessions || []).slice().sort((a, b) => b.updated - a.updated).slice(0, 10);
  if (!recent.length) {
    root.innerHTML = '<div class="search-empty">输入标题或说过的话来找对话</div>';
    return;
  }
  root.innerHTML = `<div class="slabel">最近对话</div>` + recent.map(r => searchRowHTML(r, '', false)).join('');
  wireSearchList();
}
async function renderSearch() {
  const root = $('#searchList');
  if (!root) return;
  const q = query, page = searchPage, seq = ++searchSeq;
  renderRecentSearches();
  if (!q) return renderSearchEmpty();
  if (searchAbort) searchAbort.abort();
  searchAbort = typeof AbortController !== 'undefined' ? new AbortController() : null;
  if (page === 1) {
    const ql = q.toLowerCase();
    const localTitles = (sessions || []).filter(s => (s.name || '').toLowerCase().includes(ql))
      .sort((a, b) => b.updated - a.updated).slice(0, 30);
    const localExtra = XE.collect('search', q), localLib = localExtra.map(x => x.html || '').join('');
    if (localTitles.length || localLib) {
      root.innerHTML = localLib
        + (localTitles.length ? `<div class="slabel">标题里有（${localTitles.length}）</div>` + localTitles.map(r => searchRowHTML(r, q, false)).join('') : '')
        + `<div class="search-hint">正在检索对话内容…</div>`;
      wireSearchList();
      localExtra.forEach(x => x.wire && x.wire(root));
    } else {
      root.innerHTML = '<div class="search-hint">搜索中…</div>';
    }
  }
  let d;
  try {
    d = await api('search?' + new URLSearchParams({q, page}), null, searchAbort ? {signal: searchAbort.signal} : {});
  } catch (e) { return; }
  if (seq !== searchSeq || q !== query || !isSearchOpen()) return;
  const label = page > 1 ? `第 ${page} 页` : '';
  const pager = page > 1 || d.more ? `<div class="search-pages">
    ${page > 1 ? '<button type="button" class="pill" data-page="-1">上一页</button>' : ''}
    ${label}${d.more ? '<button type="button" class="pill" data-page="1">下一页</button>' : ''}</div>` : '';
  const parts = [['标题里有', d.title, false, d.counts?.title], ['说过的话里有', d.said, false, d.counts?.said], ['已删除里也有', d.deleted, true, d.counts?.deleted]].filter(([, xs]) => xs.length);
  const extra = XE.collect('search', q), lib = extra.map(x => x.html || '').join('');
  root.innerHTML = (lib + parts.map(([t, xs, del, count]) => `<div class="slabel">${t}（${count ?? xs.length}）</div>` + xs.map(r => searchRowHTML(r, q, del)).join('')).join('')
    || (page === 1 ? `<div class="search-empty">没找到“${esc(q)}”</div>` : '')) + pager;
  root.scrollTop = 0;
  searchActiveIdx = -1;
  root.querySelectorAll('[data-page]').forEach(b => b.onclick = () => {
    searchPage += +b.dataset.page;
    renderSearch();
  });
  wireSearchList();
  extra.forEach(x => x.wire && x.wire(root));
}
function openSearch(focus = true) {
  const ov = $('#searchOverlay'), btn = $('#findBtn'), qEl = $('#q');
  if (!ov) return;
  if (searchAbort) { searchAbort.abort(); searchAbort = null; }
  searchSeq++;
  query = '';
  searchPage = 1;
  searchActiveIdx = -1;
  if (qEl) qEl.value = '';
  $('#find')?.classList.remove('has');
  ov.hidden = false;
  ov.classList.add('open');
  if (btn) { btn.classList.add('on'); btn.setAttribute('aria-expanded', 'true'); }
  renderSearchEmpty();
  if ($('#searchList')) $('#searchList').scrollTop = 0;
  if (focus && qEl) qEl.focus();
}
function closeSearch(clear = true) {
  const ov = $('#searchOverlay'), btn = $('#findBtn'), qEl = $('#q');
  if (searchAbort) { searchAbort.abort(); searchAbort = null; }
  searchSeq++;
  searchActiveIdx = -1;
  if (clear) {
    query = '';
    searchPage = 1;
    if (qEl) qEl.value = '';
    $('#find')?.classList.remove('has');
  }
  if (ov) {
    if (document.activeElement && ov.contains(document.activeElement)) document.activeElement.blur();
    ov.classList.remove('open');
    ov.hidden = true;
  }
  if (btn) { btn.classList.remove('on'); btn.setAttribute('aria-expanded', 'false'); }
}
if ($('#findBtn')) {
  $('#findBtn').onmousedown = e => e.preventDefault();
  $('#findBtn').onclick = () => {
    if (isSearchOpen()) closeSearch(true);
    else openSearch(true);
  };
}
if ($('#searchClose')) $('#searchClose').onclick = () => closeSearch(true);
if ($('#searchOverlay')) {
  $('#searchOverlay').onclick = e => { if (e.target === $('#searchOverlay')) closeSearch(true); };
  $('#searchOverlay').addEventListener('keydown', e => {
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      closeSearch(true);
      if (!isSinglePane()) $('#findBtn')?.focus();
    }
  });
}
if ($('#searchList')) {
  $('#searchList').addEventListener('touchstart', () => {
    if (document.activeElement === $('#q')) $('#q').blur();
  }, {passive: true});
}
{ let t = 0; $('#q').oninput = e => { clearTimeout(t); const v = e.target.value; $('#find')?.classList.toggle('has', !!v); t = setTimeout(() => setQuery(v), 120); }; }
$('#q').onkeydown = e => {
  if (e.key === 'Escape') { e.preventDefault(); closeSearch(true); if (!isSinglePane()) $('#findBtn')?.focus(); return; }
  if (e.isComposing) return;
  const items = [...document.querySelectorAll('#searchList .sitem[data-n], #searchList .cgo.lib')];
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
    if (!items.length) return;
    e.preventDefault();
    searchActiveIdx = e.key === 'ArrowDown'
      ? (searchActiveIdx + 1) % items.length
      : (searchActiveIdx <= 0 ? items.length - 1 : searchActiveIdx - 1);
    syncSearchActive(items);
  } else if (e.key === 'Enter') {
    const target = items[searchActiveIdx] || items[0];
    if (target) {
      e.preventDefault();
      target.click();
    }
  }
};
$('#qclr').onmousedown = e => e.preventDefault();
$('#qclr').onclick = e => { e.preventDefault(); $('#q').value = ''; setQuery(''); $('#q').focus(); };

// 标题下一行：问候 + 几件在做、几件等你，一眼看清现在的情况
const OWNER = '';   // 想在问候里带称呼就填上，比如 '张老师'
function renderSum() {
  const h = new Date().getHours(), hi = h < 5 ? '夜深了' : h < 11 ? '早上好' : h < 13 ? '中午好' : h < 18 ? '下午好' : '晚上好';
  const run = sessions.filter(s => ['running', 'queued', 'paused'].includes(s.status)).length, wait = sessions.filter(s => ['awaiting', 'error'].includes(s.status)).length;
  const bits = [esc(hi + '，' + OWNER)];
  if (run) bits.push(`<span class="r">${run} 件在做</span>`);
  if (wait) bits.push(`<span class="w">${wait} 件等你</span>`);
  if (!run && !wait) bits.push('都做完了');
  if ($('#sum')) $('#sum').innerHTML = bits.join(' · ');
}

let sessionsRequested = 0, sessionsApplied = 0;
async function loadSessions() {
  const request = ++sessionsRequested;
  try {
    const d = await api('sessions');
    if (request < sessionsApplied) return;
    sessionsApplied = request;
    sendReceiptsSupported = d.send_receipts === true;
    if (d.me) { me = d.me; document.documentElement.classList.toggle('fenced', me.role === 'user'); }
    const quotaChanged = claudeEnabled !== (d.claude_enabled !== false)
      || claudeCheckedAt !== (d.claude_checked_at || 0) || claudeCheckFailed !== !!d.claude_check_failed
      || limits.length !== (d.limits || []).length;
    claudeEnabled = d.claude_enabled !== false;
    claudeCheckedAt = d.claude_checked_at || 0; claudeCheckFailed = !!d.claude_check_failed;
    sessions = d.sessions; folders = d.folders; autoWhere = d.auto_where !== false; limits = d.limits || []; limitsGpt = d.limits_gpt || []; limitsGemini = d.limits_gemini || []; hasGpt = !!d.has_gpt; hasGemini = !!d.has_gemini;
    codexModels = (d.codex_models || []).filter(([id]) => !/luna/i.test(id));
    codexEfforts = d.codex_efforts || {};
    geminiModels = d.gemini_models || [];
    geminiDefault = d.gemini_default || 'gemini-4-neon';
    modelOpts = (d.models || modelOpts).filter(([id]) => !/luna|haiku/i.test(id));
    projects = me.role === 'admin' ? (d.projects || {}) : {};
    try { activeProject = sessionStorage.getItem('taskProject:' + me.name) || ''; } catch (_) {}
    if (!Object.hasOwn(projects, activeProject)) activeProject = '';
    XE.emit('sessions', d); renderSide(); renderQuota(); headStatus(); watchStatus();
    if (quotaChanged) {
      if (mpOpen && mpRedraw) mpRedraw();
      if (sel && sessions.some(s => s.num === sel && s.engine === 'claude')) { lastKey = ''; loadThread(); }
    }
    if (d.task_grouping && me.role === 'admin' && sessions.some(s => !s.task_group || (Object.keys(projects).length && !Object.hasOwn(projects, s.task_group)))) organizeTasks();
  }
  catch (e) { if (e.message !== 'login') console.warn(e); }
}

