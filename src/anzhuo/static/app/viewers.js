const downloadIcon = '<svg viewBox="0 0 24 24"><path d="M12 3v12m-5-5 5 5 5-5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4"/></svg>';
const previewIcon = '<svg viewBox="0 0 24 24"><path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12Z"/><circle cx="12" cy="12" r="3"/></svg>';
const fileTypes = {
  doc: 'application/msword', docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xls: 'application/vnd.ms-excel', xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  ppt: 'application/vnd.ms-powerpoint', pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
  txt: 'text/plain', md: 'text/markdown', log: 'text/plain', csv: 'text/csv', zip: 'application/zip', pdf: 'application/pdf',
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', gif: 'image/gif', webp: 'image/webp',
  mp3: 'audio/mpeg', m4a: 'audio/mp4', wav: 'audio/wav', flac: 'audio/flac', aac: 'audio/aac', ogg: 'audio/ogg',
  mp4: 'video/mp4', m4v: 'video/mp4', mov: 'video/quicktime', webm: 'video/webm',
};
// iPad 接键盘或横屏时也使用移动端操作，电脑窗口变窄仍保留下载。
const mobileFiles = isAppleTouch() || /Android|Mobile|Tablet/i.test(navigator.userAgent)
  || matchMedia('(pointer: coarse) and (hover: none)').matches;
function fileActions(url, name) {
  const download = mobileFiles ? '' : `<a class="file-download" href="${esc(url)}?download=1" download="${esc(name)}" target="_blank" rel="noopener" title="下载" aria-label="下载 ${esc(name)}">${downloadIcon}下载</a>`;
  const share = `<button class="file-share" data-file-url="${esc(url)}" data-file-name="${esc(name)}" title="分享" aria-label="分享 ${esc(name)}">${IB.share}分享</button>`;
  return download + share;
}
function attachmentLink({url, name}, label) {
  const kind = previewKind(name);
  const title = label || esc(name);
  if (!kind) return `<a href="${esc(url)}?download=1" download="${esc(name)}">${title}</a>`;
  return `<a class="file-preview md-attachment" data-kind="${kind}" data-file-name="${esc(name)}" href="${esc(url)}">${title}</a>`;
}
function previewKind(name) {
  const ext = name.split('.').pop().toLowerCase();
  if (['html', 'htm'].includes(ext)) return 'html';
  if (ext === 'pdf') return 'application';
  const kind = Object.hasOwn(fileTypes, ext) ? fileTypes[ext].split('/')[0] : '';
  return ['image', 'video', 'audio', 'text'].includes(kind) ? kind : '';
}

// 网页在独立的无源沙箱中运行。仅嵌入同轮已归档的媒体，不按网页里的路径请求本机文件。
function showHtmlAttachment(stage, source, resources, signal) {
  const frame = document.createElement('iframe');
  frame.setAttribute('sandbox', 'allow-scripts');
  frame.referrerPolicy = 'no-referrer';
  frame.title = '网页预览';
  const template = document.createElement('template');
  template.innerHTML = source;
  const root = template.content;
  root.querySelectorAll('base, meta[http-equiv]').forEach(node => node.remove());
  const pages = new Map();
  const media = new Map();
  for (const node of root.querySelectorAll('img[src],video[src],video[poster],audio[src],source[src],a[href]')) {
    for (const attr of ['href', 'src', 'poster']) {
      const raw = node.getAttribute(attr);
      if (!raw || /^(#|data:)/i.test(raw)) continue;
      const [path, hash] = raw.split('#');
      let name;
      try { name = decodeURIComponent(path.replace(/^\.\//, '')); } catch { continue; }
      const matches = resources.filter(([, n]) => n === name);
      if (matches.length !== 1) {
        if (attr === 'href' && !/^https?:/i.test(raw)) {
          node.removeAttribute(attr);
          node.setAttribute('aria-disabled', 'true');
          node.append('（未附文件）');
        }
        continue;
      }
      const url = matches[0][0], kind = previewKind(name);
      if (attr === 'href') {
        const id = String(pages.size);
        pages.set(id, {url, name, hash, kind});
        node.setAttribute('href', '#');
        node.setAttribute('onclick', `parent.postMessage({page:'${id}'},'*');return false`);
      } else if (['video', 'audio', 'image'].includes(kind)) {
        if (!media.has(url)) media.set(url, media.size);
        node.removeAttribute(attr);
        node.setAttribute('data-rw-' + attr, media.get(url));
      }
    }
  }
  window.addEventListener('message', e => {
    if (e.source !== frame.contentWindow || !stage.isConnected ||
        frame.closest('.lightbox') !== [...document.querySelectorAll('.lightbox')].at(-1)) return;
    const page = pages.get(e.data?.page);
    if (!page || !page.kind || page.kind === 'application') return;
    if (page.kind === 'image') viewImage([page.url], 0, page.name);
    else viewMedia(page.url, page.name, page.kind, resources, page.hash);
  }, {signal});
  // 传 Blob 而非把大视频和图片反复转成字符串，网页可先打开。
  let sent = false;
  window.addEventListener('message', e => {
    if (sent || e.source !== frame.contentWindow || e.data !== 'media-ready' || !e.ports[0]) return;
    sent = true;
    const port = e.ports[0];
    signal.addEventListener('abort', () => port.close(), {once: true});
    for (const [url, id] of media) {
      fetch(url, {signal}).then(async r => {
        if (r.ok) port.postMessage({id, blob: await r.blob()});
      }).catch(() => {});
    }
  }, {signal});
  const receive = `<script>
    document.addEventListener('DOMContentLoaded', () => {
      const channel = new MessageChannel();
      parent.postMessage('media-ready', '*', [channel.port2]);
      channel.port1.onmessage = e => {
        const url = URL.createObjectURL(e.data.blob);
        for (const attr of ['src','poster']) {
          document.querySelectorAll('[data-rw-' + attr + '="' + e.data.id + '"]').forEach(el => {
            el.setAttribute(attr, url);
            if (el.tagName === 'SOURCE') el.parentElement.load?.();
          });
        }
      };
    });
  <\/script>`;
  const policy = "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:; connect-src data: blob:; base-uri 'none'; form-action 'none'";
  frame.srcdoc = `<!doctype html><meta http-equiv="Content-Security-Policy" content="${policy}">` + receive + template.innerHTML;
  stage.replaceChildren(frame);
}
function fileCard({url, name, size: bytes}) {
  const ext = name.split('.').pop().toLowerCase();
  const kind = previewKind(name), previewable = !!kind;
  const metadata = `<span class="file-icon">${ICON.doc}</span><span class="file-info"><span class="fn">${esc(name)}</span><span class="fs">${size(bytes)}</span></span>`;
  const preview = content => `<a class="file-preview" href="${esc(url)}${ext === 'pdf' ? '?view=1' : ''}" target="_blank" rel="noopener" data-kind="${kind}" data-file-name="${esc(name)}" title="预览" aria-label="预览 ${esc(name)}">${content}</a>`;
  return `<div class="file file-row">
    ${previewable ? preview(metadata) : `<div class="file-info-row">${metadata}</div>`}
    <div class="file-actions">${previewable ? preview(previewIcon + '预览') : ''}${fileActions(url, name)}</div>
  </div>`;
}

document.addEventListener('click', e => {
  const share = e.target.closest('.file-share');
  if (share) {
    shareFile(share.dataset.fileUrl, share.dataset.fileName);
    return;
  }
  const a = e.target.closest('.file-preview');
  if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
  const {kind, fileName} = a.dataset;
  if (kind === 'application') return; // PDF 使用系统阅读器
  e.preventDefault();
  const url = a.getAttribute('href');
  if (kind === 'image') viewImage([url], 0, fileName);
  else viewMedia(url, fileName, kind, JSON.parse(a.closest('.cl')?.dataset.resources || '[]'));
});

// 取文件时报进度：大文件（几十 MB 的视频）经隧道要下好一阵，不能只显示一句“正在取文件…”
async function fetchFile(url, onp, signal) {
  const r = await fetch(url, {signal}); if (!r.ok) throw new Error(r.status);
  if (r.redirected && new URL(r.url, location.href).pathname.endsWith('/_x/login')) throw new Error('login');
  const total = +r.headers.get('content-length') || 0, type = r.headers.get('content-type') || '';
  if (!onp || !r.body || !r.body.getReader) return r.blob();
  const rd = r.body.getReader(), parts = []; let got = 0;
  for (;;) { const {done, value} = await rd.read(); if (done) break; parts.push(value); got += value.length; onp(got, total); }
  return new Blob(parts, {type});
}
// 分享准备和预览相互独立。关闭预览仍可继续准备，五分钟内重试复用同一份原件。
const fileTransfers = new Map();
const transferShelf = document.createElement('div');
transferShelf.className = 'file-transfers';
transferShelf.setAttribute('aria-label', '文件传输');
document.body.appendChild(transferShelf);

function canShareOriginal(file) {
  try { return !!navigator.share && (!navigator.canShare || navigator.canShare({files: [file]})); }
  catch (_) { return false; }
}

function prepareFile(url, name) {
  const cached = fileTransfers.get(url);
  if (cached) return cached;
  const row = document.createElement('div');
  row.innerHTML = `<button class="transfer-open" disabled><span class="tname">${esc(name)}</span><span class="tstate">准备中…</span></button><button aria-label="取消准备">${ICON.close}</button>`;
  const open = row.firstElementChild, cancel = row.lastElementChild;
  const status = row.querySelector('.tstate');
  const ac = new AbortController();
  const task = {row, open, status, busy: false};
  fileTransfers.set(url, task);
  const forget = () => {
    clearTimeout(task.timer);
    ac.abort();
    row.remove();
    if (fileTransfers.get(url) === task) fileTransfers.delete(url);
  };
  cancel.onclick = forget;
  transferShelf.appendChild(row);
  task.ready = fetchFile(url, (got, total) => {
    status.textContent = '准备中 · ' + (total ? Math.floor(got * 100 / total) + '%' : size(got));
  }, ac.signal).then(blob => {
    ac.signal.throwIfAborted();
    const ext = name.split('.').pop().toLowerCase();
    const type = blob.type && blob.type !== 'application/octet-stream' ? blob.type : fileTypes[ext];
    task.file = new File([blob], name, {type});
    task.timer = setTimeout(forget, 5 * 60 * 1000);
    open.disabled = false;
    cancel.setAttribute('aria-label', '移除已准备的文件');
    return task.file;
  }).catch(err => {
    forget();
    throw err;
  });
  return task;
}

function offerDownload(url, name, message) {
  toast(message, '下载原件', () => {
    const link = document.createElement('a');
    link.href = url + '?download=1';
    link.download = name;
    link.target = '_blank';
    link.rel = 'noopener';
    link.click();
  });
}

async function shareFile(url, name) {
  if (!navigator.share) return offerDownload(url, name, '浏览器不支持系统分享');
  const task = prepareFile(url, name);
  if (task.busy) return;
  task.busy = true;
  const preparing = !task.file;
  try {
    const file = task.file || await task.ready;
    task.row.hidden = true;
    if (!canShareOriginal(file)) {
      offerDownload(url, name, '系统不支持分享此文件');
      return;
    }
    task.open.onclick = () => shareFile(url, name);
    // 系统要求近期点击。大文件准备完成时若手势已失效，用户可以直接点进度条继续。
    if (preparing && (document.hidden || navigator.userActivation?.isActive === false)) {
      task.status.textContent = '已就绪 · 点此分享';
      task.row.hidden = false;
      return;
    }
    await navigator.share({files: [file]});
  } catch (err) {
    if (err.name === 'AbortError') return;
    if (task.file) {
      task.status.textContent = '未能分享 · 重试';
      task.row.hidden = false;
      if (mobileFiles) offerDownload(url, name, '系统分享未打开');
    } else {
      if (err.message === 'login') toast('请重新登录后分享');
      else offerDownload(url, name, '准备分享失败');
    }
  } finally {
    task.busy = false;
  }
}

async function viewMedia(url, name, kind, resources = [], hash = '') {
  const controller = new AbortController();
  const el = document.createElement('div');
  el.className = 'lightbox fv';
  el.innerHTML = `<div class="viewer-bar"><button class="x" aria-label="关闭">${ICON.close}</button><span class="nm">${esc(name)}</span></div>
    <div class="media-stage"></div><div class="file-actions">${fileActions(url, name)}</div>`;
  const stage = el.querySelector('.media-stage');
  const pushHist = !isAppleTouch() && !document.querySelector('.lightbox');
  document.body.appendChild(el);
  if (pushHist) history.pushState({lb: 1}, '', location.hash || location.pathname);
  el.querySelector('.x').onclick = () => pushHist ? history.back() : el.remove();
  new MutationObserver((_, observer) => {
    if (el.isConnected) return;
    observer.disconnect();
    controller.abort();
    const media = stage.querySelector('audio,video');
    if (media) { media.pause(); media.removeAttribute('src'); media.load(); }
  }).observe(document.body, {childList: true});
  if (kind === 'html') {
    stage.textContent = '正在打开…';
    try {
      const response = await fetch(url, {signal: controller.signal});
      if (!response.ok) throw Error();
      const jump = hash && /^[a-z0-9_-]+$/i.test(hash) ? `<script>location.hash="${hash}"<\/script>` : '';
      showHtmlAttachment(stage, await response.text() + jump, resources, controller.signal);
    } catch { stage.textContent = '网页预览失败，请下载后打开'; }
    return;
  }
  if (kind === 'text') {
    stage.textContent = '正在打开…';
    try {
      const task = prepareFile(url, name);
      const blob = await task.ready;
      if (!task.busy && !task.open.onclick) {
        task.status.textContent = '已就绪 · 预览';
        task.open.onclick = () => viewMedia(url, name, kind);
      }
      if (!el.isConnected) return;
      if (!task.busy) task.row.hidden = true;
      const pre = document.createElement('pre');
      pre.textContent = await blob.text();
      stage.replaceChildren(pre);
    } catch (err) {
      stage.textContent = err.name === 'AbortError' ? '已取消预览' : '无法预览，请用其他应用打开';
    }
    return;
  }
  const media = document.createElement(kind);
  media.controls = true;
  media.playsInline = true;
  media.preload = 'metadata';
  media.onplay = () => speechPlayer.pause();
  media.onerror = () => { stage.textContent = '无法播放，请用其他应用打开'; };
  media.src = url + (kind === 'video' ? '#t=0.1' : '');
  stage.appendChild(media);
}

// 看大图：在页面里盖一层（主屏幕 app 里没有浏览器的返回键，不能跳走）。两指捏合放大、双击放大/还原、放大后单指拖动；
// iOS 在点击时要立即拿到 File 才能打开系统面板。用同一份原图显示和保存，切图即释放。
function loadViewerImage(img, save, url, name, index) {
  const ac = new AbortController();
  let objectURL;
  save.disabled = true;
  img.removeAttribute('src');
  img.alt = '正在加载…';
  const load = async () => {
    const blob = await fetchFile(url, null, ac.signal);
    if (ac.signal.aborted) return;
    if (!blob.type.startsWith('image/')) throw new Error('image');
    const ext = blob.type.split('/')[1].split(/[;+]/)[0].replace(/^jpeg$/, 'jpg');
    const file = new File([blob], name || `图片-${index + 1}.${ext}`, {type: blob.type});
    objectURL = URL.createObjectURL(file);
    img.src = objectURL;
    img.alt = file.name;
    const download = () => {
      const link = document.createElement('a');
      link.href = objectURL;
      link.download = file.name;
      link.click();
    };
    save.disabled = false;
    save.onclick = async () => {
      if (!isAppleTouch() || !canShareOriginal(file)) return download();
      try { await navigator.share({files: [file]}); }
      catch (err) {
        if (err.name !== 'AbortError' && !ac.signal.aborted) download();
      }
    };
  };
  load().catch(err => {
    if (!ac.signal.aborted) img.alt = err.message === 'login' ? '请重新登录后查看图片' : '图片加载失败';
  });
  return () => {
    ac.abort();
    save.onclick = null;
    if (objectURL) URL.revokeObjectURL(objectURL);
  };
}

function viewImage(list, at = 0, name = '') {
  if (typeof list === 'string') list = [list];
  let i = Math.max(0, Math.min(at, list.length - 1));
  const many = list.length > 1;
  const el = document.createElement('div'); el.className = 'lightbox';
  el.innerHTML = `<div class="viewer-bar"><button class="x" aria-label="关闭">${ICON.close}</button>
    <span class="cnt"></span><button class="save-image">${downloadIcon}保存</button></div><img draggable="false">`
    + (many ? `<button class="nav prev" aria-label="上一张">‹</button><button class="nav next" aria-label="下一张">›</button>` : '');
  const pushHist = !isAppleTouch() && !document.querySelector('.lightbox');
  const closeLb = () => { if (pushHist) history.back(); else el.remove(); };
  document.body.appendChild(el); if (pushHist) history.pushState({lb: 1}, '', location.hash || location.pathname);
  const img = el.querySelector('img');
  const save = el.querySelector('.save-image');
  let release = loadViewerImage(img, save, list[i], name, i);
  let sc = 1, tx = 0, ty = 0, start = null, lastTap = 0, moved = false, closeTimer = 0, sliding = false;
  const W = () => innerWidth / 2, H = () => innerHeight / 2;
  const apply = (anim) => { img.style.transition = anim ? 'transform .22s ease-out' : 'none'; img.style.transform = `translate(${tx}px,${ty}px) scale(${sc})`; };
  const mark = () => { if (!many) return; el.querySelector('.cnt').textContent = `${i + 1} / ${list.length}`;
    el.querySelector('.prev').hidden = i === 0; el.querySelector('.next').hidden = i === list.length - 1; };
  mark();
  // 下一张从这边滑进来：先把当前这张滑出去，换图后从另一边滑回中间
  const go = d => {
    if (sliding || i + d < 0 || i + d >= list.length) { tx = ty = 0; sc = 1; return apply(true); }
    sliding = true; save.disabled = true; sc = 1; ty = 0; tx = -d * innerWidth; apply(true);
    release();
    setTimeout(() => {
      if (!el.isConnected) return;
      i += d;
      release = loadViewerImage(img, save, list[i], name, i);
      mark();
      tx = d * innerWidth; apply(false);
      requestAnimationFrame(() => requestAnimationFrame(() => { tx = 0; apply(true); setTimeout(() => sliding = false, 230); }));
    }, 200);
  };
  [-1, 1].forEach(d => { const b = el.querySelector(d < 0 ? '.prev' : '.next'); if (b) b.onclick = e => { e.stopPropagation(); go(d); }; });
  const key = e => {
    if (e.key === 'Escape') closeLb();
    if (many && e.key === 'ArrowRight') go(1);
    if (many && e.key === 'ArrowLeft') go(-1);
  };
  addEventListener('keydown', key);
  new MutationObserver((_, ob) => {
    if (el.isConnected) return;
    clearTimeout(closeTimer);
    release();
    removeEventListener('keydown', key);
    ob.disconnect();
  }).observe(document.body, {childList: true});
  const zoomAt = (ns, x, y) => {   // 以屏幕上 (x,y) 为中心缩放到 ns 倍
    ns = Math.min(6, Math.max(1, ns)); const cx = x - W(), cy = y - H();
    tx = cx - (cx - tx) * ns / sc; ty = cy - (cy - ty) * ns / sc; sc = ns; if (sc === 1) tx = ty = 0;
  };
  const dist = t => Math.hypot(t[0].clientX - t[1].clientX, t[0].clientY - t[1].clientY);
  el.addEventListener('touchstart', e => {
    clearTimeout(closeTimer);
    if (e.target.closest('button')) return;
    moved = false;
    if (e.touches.length === 2) start = {d: dist(e.touches), s: sc, x: (e.touches[0].clientX + e.touches[1].clientX) / 2, y: (e.touches[0].clientY + e.touches[1].clientY) / 2, tx, ty};
    else start = {px: e.touches[0].clientX, py: e.touches[0].clientY, tx, ty, swipe: sc === 1 && many};
  }, {passive: true});
  el.addEventListener('touchmove', e => {
    if (!start || sliding) return;
    if (!moved && e.touches.length === 1 && Math.hypot(e.touches[0].clientX - start.px, e.touches[0].clientY - start.py) < 6) return;
    e.preventDefault(); moved = true;
    if (e.touches.length === 2 && start.d) {
      start.swipe = false; sc = start.s; tx = start.tx; ty = start.ty; zoomAt(start.s * dist(e.touches) / start.d, start.x, start.y);
    } else if (e.touches.length === 1 && start.px != null && start.swipe) {
      // 没放大：图跟着手指左右走（到头了只走一点点，像拉不动）
      const dx = e.touches[0].clientX - start.px, edge = (dx > 0 && i === 0) || (dx < 0 && i === list.length - 1);
      tx = edge ? dx / 4 : dx; ty = 0;
    } else if (e.touches.length === 1 && sc > 1 && start.px != null) {
      tx = start.tx + e.touches[0].clientX - start.px; ty = start.ty + e.touches[0].clientY - start.py;
    }
    apply(false);
  }, {passive: false});
  el.addEventListener('touchend', e => {
    if (!start) return;
    if (e.touches.length) { start = {px: e.touches[0].clientX, py: e.touches[0].clientY, tx, ty}; return; }
    const st = start; start = null;
    if (moved) {
      if (st && st.swipe && sc === 1) { const dx = e.changedTouches[0].clientX - st.px; if (Math.abs(dx) > 60) go(dx < 0 ? 1 : -1); else { tx = 0; apply(true); } }
      return;
    }
    const t = e.changedTouches[0], now = Date.now();
    if (now - lastTap < 300) { clearTimeout(closeTimer); zoomAt(sc > 1 ? 1 : 2.5, t.clientX, t.clientY); apply(true); lastTap = 0; e.preventDefault(); return; }
    lastTap = now;
    // 点在图片外面（没放大时）：等一下确认不是双击，就关掉
    if (sc === 1 && e.target !== img) { e.preventDefault(); clearTimeout(closeTimer); closeTimer = setTimeout(() => { if (sc === 1) closeLb(); }, 300); }
  });
  el.addEventListener('wheel', e => { e.preventDefault(); zoomAt(sc * (e.deltaY < 0 ? 1.15 : 1 / 1.15), e.clientX, e.clientY); apply(false); }, {passive: false});
  el.addEventListener('touchcancel', () => { start = null; moved = false; });
  el.addEventListener('dblclick', e => { if (e.target.closest('button')) return; clearTimeout(closeTimer); zoomAt(sc > 1 ? 1 : 2.5, e.clientX, e.clientY); apply(true); });
  el.onclick = e => {
    if (e.target.closest('.x')) return closeLb();
    if (e.target.closest('button') || e.target === img || sc > 1) return;
    clearTimeout(closeTimer); closeTimer = setTimeout(() => { if (sc === 1) closeLb(); }, 320);   // 等等看是不是双击
  };
}
document.addEventListener('click', e => {
  const a = e.target.closest('.imgs a, .md-preview'); if (!a) return;
  e.preventDefault();
  const message = a.closest('.cl') || a.closest('.imgs');
  const all = [...message.querySelectorAll('.imgs a, .md-preview')];
  viewImage(all.map(x => x.getAttribute('href')), all.indexOf(a));
});
