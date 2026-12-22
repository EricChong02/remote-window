// 新对话：和 Claude / ChatGPT 一样只有一个输入框；“在哪做”是输入框下面一个小按钮，默认远窗自动判断，要改才点开
function openNew(fromPop, preset, instant = false) {
  const app = $('#app'), wasIn = app.classList.contains('in'), single = isSinglePane();
  // 单栏下在抽屉里点了“新对话”而当前已经在新对话页：直接合上抽屉，保留草稿
  if (single && !wasIn && !sel && !preset && $('#main .newv')) {
    closeDrawer(instant);
    return;
  }
  const ae = document.activeElement;
  if (ae && single && !wasIn && $('.side')?.contains(ae)) ae.blur();
  if (sel) presence(false);
  sel = null; threadDeferred = null; delete $('#main').dataset.engine; if (!fromPop) navTo({n: 1}, '#new');
  if (instant && single) {
    app.classList.add('nav-instant');
    app.classList.add('in');
    void app.offsetWidth;
    app.classList.remove('nav-instant');
  } else {
    if (!wasIn && single) beginNavAnim(340);
    app.classList.add('in');
  }
  syncSideSelection(null);
  scheduleConnectEvents();
  // 菜单只留 自动 / 聊天 / FOLDER_SAY 里列的文件夹 / 电脑端对话 / 浏览文件夹…，不写解释的小字（2026-11-02、11-03定）；
  // 扩展给的（比如从侧栏点课）、或浏览选中的文件夹，只作为“这次选的”临时加一项，排在浏览前面
  const opts = [...(autoWhere ? [{v: 'auto', ic: 'auto', t: '自动'}] : []), {v: 'scratch', ic: 'chat', t: '聊天'},
    ...Object.keys(FOLDER_SAY).filter(f => folders.includes(f)).map(f => ({v: f, ic: FOLDER_SAY[f][0], t: FOLDER_SAY[f][1]}))];
  const choose = o => { const k = opts.findIndex(x => x.once); if (k >= 0) opts.splice(k, 1); opts.push({...o, once: true}); };
  // 项目：侧栏选着哪个就默认放哪个，可在输入框下改；“自动归类”= 开好后按题意分到项目（2026-12-07）
  let project = preset ? '' : activeProject;
  const projectNames = me.role === 'admin' ? Object.keys(projects) : [];
  const projectFolder = p => projects[p] && folders.includes(projects[p]) ? projects[p] : '';
  const useProjectFolder = () => {
    const f = projectFolder(project); if (!f) return '';
    if (!opts.some(o => o.v === f)) opts.push({v: f, ic: 'folder', t: f});
    return f;
  };
  if (!preset) preset = useProjectFolder();
  XE.collect('where', preset).forEach(choose);
  let pick = preset && opts.some(o => o.v === preset) ? preset : opts[0].v, menuOpen = false;
  const defaultPick = opts[0].v;
  const greetName = me.role === 'admin' || /^admin$/i.test(me.name || '') ? 'Eric' : (me.name && !/^user$/i.test(me.name) ? me.name : '');
  const hour = new Date().getHours();
  const [greetPrefix, defaultSub] = hour >= 5 && hour < 12 ? ['早安', '今天想推进什么？']
    : hour >= 12 && hour < 14 ? ['午安', '接下来想推进什么？']
    : hour >= 14 && hour < 18 ? ['下午好', '下午想推进什么？']
    : hour >= 18 && hour < 23 ? ['晚上好', '今晚想推进什么？']
    : ['夜深了', '此刻想推进什么？'];
  const greetTitle = greetName ? `${greetPrefix}, ${greetName}` : greetPrefix;
  const ctxInfo = () => {
    const cur = opts.find(o => o.v === pick) || opts[0];
    const projDef = project ? projectFolder(project) : '';
    const customOverride = !!project && pick !== defaultPick && pick !== projDef;
    const whereName = cur.v === 'scratch' ? '纯聊天' : cur.t;
    if (project && customOverride) {
      return {ic: WHERE_ICON[cur.ic], label: `${project} · ${whereName}`, active: true, sub: `在「${project} · ${whereName}」中开启新对话`};
    }
    if (project) {
      return {ic: ICON.list, label: project, active: true, sub: `在「${project}」中开启新对话`};
    }
    if (pick !== defaultPick) {
      return {ic: WHERE_ICON[cur.ic], label: whereName, active: true, sub: cur.v === 'scratch' ? '纯聊天，不进入项目目录' : `在「${whereName}」中开启新对话`};
    }
    return {ic: WHERE_ICON[cur.ic], label: cur.v === 'auto' ? '自动' : whereName, active: false, sub: defaultSub};
  };
  const brandMark = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" aria-hidden="true"><defs><linearGradient id="hmsk" x1=".18" y1="0" x2=".92" y2="1"><stop offset="0%" stop-color="#10151c"/><stop offset="50%" stop-color="#1c2531"/><stop offset="84%" stop-color="#334254"/><stop offset="100%" stop-color="#596c82"/></linearGradient><radialGradient id="hmgl" cx="78%" cy="64%" r="58%"><stop offset="0%" stop-color="#9cb7d4" stop-opacity=".34"/><stop offset="55%" stop-color="#9cb7d4" stop-opacity=".10"/><stop offset="100%" stop-color="#9cb7d4" stop-opacity="0"/></radialGradient><linearGradient id="hmpn" x1="0" y1="0" x2="1" y2=".92"><stop offset="0%" stop-color="#ffffff"/><stop offset="58%" stop-color="#f2f4f7"/><stop offset="100%" stop-color="#dde3eb"/></linearGradient><linearGradient id="hmed" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#ffffff" stop-opacity="1"/><stop offset="100%" stop-color="#a8b5c5" stop-opacity=".9"/></linearGradient><filter id="hmsh" x="-25%" y="-25%" width="165%" height="165%"><feDropShadow dx="18" dy="16" stdDeviation="24" flood-color="#04070b" flood-opacity=".45"/></filter></defs><rect width="512" height="512" fill="url(#hmsk)"/><rect width="512" height="512" fill="url(#hmgl)"/><path d="M0 374 C155 344 335 336 512 368 L512 512 L0 512 Z" fill="#e8eef5" opacity=".14"/><g filter="url(#hmsh)"><path d="M-16 -16 L246 40 C278 46.8 300 74.8 300 107.5 L300 404.5 C300 437.2 278 465.2 246 472 L-16 528 Z" fill="url(#hmpn)" stroke="url(#hmed)" stroke-width="4"/></g><rect x="2" y="2" width="508" height="508" fill="none" stroke="#ffffff" stroke-opacity=".24" stroke-width="3"/></svg>';
  $('#main').innerHTML = `<div class="head"><button class="icon-btn back" id="back" aria-label="打开侧栏">${ICON.drawer}</button><div class="head-mid"><span class="head-title is-static" id="newTitle"><span class="ht-text">${project ? esc(project) + ' · ' : ''}新对话</span></span></div></div>
    <div class="newv"><div class="new-stage"><div class="new-hero">${brandMark ? `<span class="new-mark mk" aria-hidden="true">${brandMark}</span>` : ''}<h1>${esc(greetTitle)}</h1><p class="new-sub" id="newSub">${esc(ctxInfo().sub)}</p></div>${composerHTML('有问题，随时说', {home: true})}</div><div id="wmenuHost"></div></div>`;
  $('#back').onclick = () => openDrawer();
  updateDrawerBadge();
  const checkSvg = '<svg class="wck" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>';
  const syncTitle = () => {
    const info = ctxInfo();
    const nt = $('#newTitle .ht-text') || $('#newTitle');
    if (nt) nt.textContent = (project ? project + ' · ' : '') + '新对话';
    const sub = $('#newSub'); if (sub) sub.textContent = info.sub;
  };
  const focusDesktopInput = () => {
    if (!coarsePhone() && !document.documentElement.classList.contains('ipad')) $('#ta')?.focus();
  };
  const draw = (animateMenu = false) => {
    const host = $('#wmenuHost');
    if (me.role === 'user') {   // 受限账号：只在自己的文件夹里做，不给选
      $('#wbar').innerHTML = `<span class="pill is-static">${WHERE_ICON.folder}<span>${esc(me.root || '工作文件夹')}</span></span>`;
      if (host) host.innerHTML = '';
      return;
    }
    const info = ctxInfo();
    const down = ICON.chev.replace('<svg', '<svg class="wchev"');
    $('#wbar').innerHTML = `<button type="button" class="pill ${info.active ? 'on' : ''}${menuOpen ? ' open' : ''}" id="wp" aria-expanded="${menuOpen}" title="项目与工作位置">${info.ic}<span>${esc(info.label)}</span>${down}</button>`;
    if (host) {
      if (!menuOpen) {
        host.innerHTML = '';
      } else {
        const projDef = project ? projectFolder(project) : '';
        const isAutoOn = !project && pick === defaultPick;
        const customOpts = opts.filter(o => o.once && o.v === pick && (!project || o.v !== projDef));
        const topItems = [
          ...(autoWhere ? [`<button type="button" class="wo ${isAutoOn ? 'on' : ''}" data-act="auto">${WHERE_ICON.auto}<span class="tx"><b>自动</b></span>${checkSvg}</button>`] : []),
          ...projectNames.map(n => `<button type="button" class="wo ${n === project ? 'on' : ''}" data-p="${esc(n)}">${ICON.list}<span class="tx"><b>${esc(n)}</b></span>${checkSvg}</button>`),
        ];
        const bottomItems = [
          ...customOpts.map(o => `<button type="button" class="wo on" data-v="${esc(o.v)}">${WHERE_ICON[o.ic]}<span class="tx"><b>${esc(o.t)}</b></span>${checkSvg}</button>`),
          `<button type="button" class="wo" id="wbrowse">${WHERE_ICON.folder}<span class="tx"><b>浏览文件夹…</b></span></button>`,
        ];
        host.innerHTML = `<div class="wmenu${animateMenu ? ' just-opened' : ''}" data-at="wp">${topItems.join('')}${topItems.length ? '<div class="wm-sep"></div>' : ''}${bottomItems.join('')}</div>`;
      }
    }
    if (menuOpen) placeWhereMenu();
    $('#wp').onclick = e => { e.stopPropagation(); const opening = !menuOpen; menuOpen = opening; draw(opening); };
    host?.querySelector('[data-act="auto"]')?.addEventListener('click', e => {
      e.stopPropagation(); project = ''; pick = defaultPick; menuOpen = false;
      syncTitle(); draw(); focusDesktopInput();
    });
    host?.querySelector('[data-act="scratch"]')?.addEventListener('click', e => {
      e.stopPropagation(); project = ''; pick = 'scratch'; menuOpen = false;
      syncTitle(); draw(); focusDesktopInput();
    });
    host?.querySelectorAll('.wo[data-p]').forEach(c => c.onclick = e => {
      e.stopPropagation(); project = c.dataset.p; menuOpen = false;
      const f = useProjectFolder(); pick = f || defaultPick;
      syncTitle(); draw(); focusDesktopInput();
    });
    if ($('#wdesk')) $('#wdesk').onclick = e => { e.stopPropagation(); menuOpen = false; draw(); deskSheet(project); };
    if ($('#wbrowse')) $('#wbrowse').onclick = e => {
      e.stopPropagation(); menuOpen = false; draw();
      browseSheet('', path => {
        if (!opts.some(o => o.v === path)) choose({v: path, ic: 'folder', t: path.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || path});
        pick = path; syncTitle(); draw(); focusDesktopInput();
      });
    };
    host?.querySelectorAll('.wo[data-v]').forEach(c => c.onclick = e => {
      e.stopPropagation(); pick = c.dataset.v; menuOpen = false;
      syncTitle(); draw(); focusDesktopInput();
    });
  };
  draw();
  $('.newv').onscroll = placeWhereMenu;
  $('#main').onclick = e => { if (menuOpen && !e.target.closest('.wmenu')) { menuOpen = false; draw(); } };
  const ms = newChatModel(me);
  renderModel(ms, () => {}, true);
  const extra = () => ({...(ms.model !== 'auto' ? {model: ms.model} : {}), ...(['gpt', 'gemini'].includes(ms.model) && ms.engine_model ? {engine_model: ms.engine_model} : {}), ...(ms.effort ? {effort: ms.effort} : {})});
  wireComposer((text, attachments) => ({...((opts.find(o => o.v === pick) || {}).send || {folder: pick}), ...extra(), ...(project ? {project} : {}), text, ...attachments}),
    null, (text, imgs) => {
      // 一按发送就进“正在开”：你的话先摆出来，隐藏底层新对话表单，说清楚在等什么（开好了自动进去）
      const view = $('.newv');
      const old = $('#opening'); if (old) old.remove();
      if (text === null) { view?.classList.remove('is-opening'); return; }
      view?.classList.add('is-opening');
      const el = document.createElement('div'); el.id = 'opening'; el.className = 'opening';
      el.innerHTML = `<div class="col"><div class="you">${youImgs(imgs || [])}${esc(text)}</div>
        <div class="live"><div class="lh"><i class="spin"></i><span class="lt">正在开新对话</span></div>
        <div class="lsub">正在等待接收确认…</div></div></div>`;
      view.appendChild(el);
    }, project ? 'new:' + project : 'new');
  if (!coarsePhone() && !document.documentElement.classList.contains('ipad')) $('#ta').focus();
}
$('#newBtn').onclick = () => openNew();
$('#fab').onclick = () => openNew();

