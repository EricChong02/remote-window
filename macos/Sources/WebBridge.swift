import Foundation
import WebKit

protocol WebBridgeDelegate: AnyObject {
    func webBridgeDidRequestWindowDrag()
    func webBridgeDidRequestWindowZoom()
    func webBridgeDidRequestNewWindow(sessionNum: Int?)
    func webBridgeDidUpdateActiveSession(num: Int?, title: String)
    func webBridgeDidUpdateSnapshot(_ snapshot: WorkspaceSnapshot)
    func webBridgeDidTriggerNotification(num: Int, name: String, status: String, word: String, detail: String)
}

final class WebBridge: NSObject, WKScriptMessageHandler {
    static let handlerName = "remoteWindow"

    weak var delegate: WebBridgeDelegate?

    static var userScript: WKUserScript {
        WKUserScript(
            source: injectedJS,
            injectionTime: .atDocumentEnd,
            forMainFrameOnly: true
        )
    }

    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == Self.handlerName,
              let body = message.body as? [String: Any],
              let type = body["type"] as? String else { return }

        switch type {
        case "drag":
            delegate?.webBridgeDidRequestWindowDrag()
        case "zoom":
            delegate?.webBridgeDidRequestWindowZoom()
        case "openWindow":
            let num = body["num"] as? Int ?? 0
            delegate?.webBridgeDidRequestNewWindow(sessionNum: num > 0 ? num : nil)
        case "active":
            let num = body["num"] as? Int ?? 0
            let title = body["title"] as? String ?? ""
            delegate?.webBridgeDidUpdateActiveSession(num: num > 0 ? num : nil, title: title)
        case "snapshot":
            let awaiting = body["awaiting"] as? Int ?? 0
            let errors = body["errors"] as? Int ?? 0
            let running = body["running"] as? Int ?? 0
            let unread = body["unread"] as? Int ?? 0
            let unreadNums = Set((body["unreadNums"] as? [Int] ?? []).filter { $0 > 0 })
            let activeNum = body["activeNum"] as? Int
            let activeTitle = body["activeTitle"] as? String ?? ""
            let rawItems = body["highlights"] as? [[String: Any]] ?? []
            let highlights = rawItems.compactMap { item -> SessionSummary? in
                guard let num = item["num"] as? Int else { return nil }
                return SessionSummary(
                    num: num,
                    name: item["name"] as? String ?? "#\(num)",
                    status: item["status"] as? String ?? "idle",
                    detail: item["detail"] as? String ?? "",
                    progress: item["progress"] as? String ?? "",
                    unread: item["unread"] as? Bool ?? false,
                    suggest: item["suggest"] as? Bool ?? false
                )
            }
            let snap = WorkspaceSnapshot(
                awaitingCount: awaiting,
                errorCount: errors,
                runningCount: running,
                unreadCount: unread,
                unreadSessionNums: unreadNums,
                activeSessionNum: (activeNum ?? 0) > 0 ? activeNum : nil,
                activeSessionTitle: activeTitle,
                highlights: highlights
            )
            delegate?.webBridgeDidUpdateSnapshot(snap)
        case "notify":
            let num = body["num"] as? Int ?? 0
            let name = body["name"] as? String ?? "远窗"
            let status = body["status"] as? String ?? "idle"
            let word = body["word"] as? String ?? "有新进展"
            let detail = body["detail"] as? String ?? ""
            delegate?.webBridgeDidTriggerNotification(
                num: num,
                name: name,
                status: status,
                word: word,
                detail: detail
            )
        default:
            break
        }
    }

    private static let injectedJS: String = #"""
(() => {
  if (window.__rwMacInstalled) return;
  window.__rwMacInstalled = true;

  const post = payload => {
    try {
      window.webkit?.messageHandlers?.remoteWindow?.postMessage(payload);
    } catch (_) {}
  };

  // 1. 标记 macOS 原生壳，优雅适配红绿灯与标题栏留白
  const root = document.documentElement;
  root.classList.add('macos-app');

  const style = document.createElement('style');
  style.id = 'rw-macos-shell-style';
  style.textContent = `
    html.macos-app:not(.macos-fullscreen) .side .brand {
      padding-top: 38px !important;
    }
    html.macos-app:not(.macos-fullscreen) .sidebar-hidden .desktop-tools {
      left: 82px !important;
      top: 12px !important;
    }
    html.macos-app:not(.macos-fullscreen) .sidebar-hidden .main .head {
      padding-left: 128px !important;
    }
    html.macos-app:not(.macos-fullscreen) .sidebar-hidden .newv-head,
    html.macos-app:not(.macos-fullscreen) .sidebar-hidden .adm-head {
      padding-left: 128px !important;
    }
    html.macos-app #pushBtn {
      display: none !important;
    }
    html.macos-app .side .brand,
    html.macos-app .main .head {
      -webkit-user-select: none;
    }
  `;
  (document.head || document.documentElement).appendChild(style);

  // 2. 顶部空白区域支持原生窗口拖动与双击缩放（不干扰按钮/输入/文本选择）
  const isInteractive = el => {
    if (!el || !el.closest) return false;
    return !!el.closest(
      'button, a, input, textarea, select, label, [role="button"], [contenteditable], ' +
      '.icon-btn, .pill, .pchip, .item, .desktop-tools, .sidebar-grip, .sheet, .amenu, .mmenu, .wmenu, .usage'
    );
  };
  const inDragZone = e => {
    if (isInteractive(e.target)) return false;
    if (e.clientY <= 34) return true;
    const brand = e.target?.closest?.('.brand');
    if (brand && e.clientY <= 78) return true;
    const head = e.target?.closest?.('.head');
    if (head && e.clientY <= 60) return true;
    return false;
  };
  document.addEventListener('mousedown', e => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
    if (!inDragZone(e)) return;
    if (e.detail === 2) {
      e.preventDefault();
      post({ type: 'zoom' });
    } else if (e.detail === 1) {
      e.preventDefault();
      post({ type: 'drag' });
    }
  }, true);

  // 3. 状态快照、活跃对话标题与原生系统通知桥接（零侵入挂载在远窗 XE 扩展点上）
  let prevMap = null;
  let lastNotified = new Map();
  let lastSessionList = [];
  const titleByNum = new Map();
  let lastActiveSent = '';

  const currentActiveNum = () => {
    try {
      if (typeof sel === 'number' && sel > 0) return sel;
    } catch (_) {}
    const m = location.hash.match(/^#s(\d+)/);
    if (m) return Number(m[1]) || 0;
    const item = document.querySelector('#list .item.sel[data-n]');
    if (item) return Number(item.dataset.n) || 0;
    return 0;
  };

  const currentActiveTitle = activeNum => {
    if (activeNum > 0) {
      const fromMap = titleByNum.get(activeNum);
      if (fromMap) return fromMap;
      const found = lastSessionList.find(s => Number(s.num) === activeNum);
      if (found && found.name) return String(found.name);
      const itemTitle = document.querySelector(`#list .item[data-n="${activeNum}"] .nm`);
      if (itemTitle && itemTitle.textContent) return itemTitle.textContent.trim();
      return `#${activeNum}`;
    }
    if (document.querySelector('#main .newv')) return '新对话';
    if (document.querySelector('#adm')) return '管理';
    return '';
  };

  const emitActive = (overrideNum, overrideTitle) => {
    const num = typeof overrideNum === 'number' ? overrideNum : currentActiveNum();
    const title = typeof overrideTitle === 'string' && overrideTitle.trim()
      ? overrideTitle.trim()
      : currentActiveTitle(num);
    const sig = `${num}:${title}`;
    if (sig === lastActiveSent) return;
    lastActiveSent = sig;
    post({ type: 'active', num, title });
  };

  const statusWord = s => {
    if (s.status === 'awaiting') return (s.detail || '').startsWith('等你确认') ? '等你确认' : '等你定';
    if (s.status === 'error') return '出错了';
    if (s.status === 'paused') return '额度用完了';
    if (s.status === 'idle') return s.suggest ? '做完了 · 有建议' : '做完了';
    return '有新进展';
  };

  const emitNotify = s => {
    if (!s || !s.num) return;
    const word = statusWord(s);
    const key = `${s.num}:${s.status}:${word}`;
    const now = Date.now();
    if (now - (lastNotified.get(key) || 0) < 5000) return;
    lastNotified.set(key, now);
    post({
      type: 'notify',
      num: Number(s.num) || 0,
      name: String(s.name || ''),
      status: String(s.status || 'idle'),
      word,
      detail: String(s.detail || '')
    });
  };

  const emitSnapshot = list => {
    if (!Array.isArray(list)) return;
    lastSessionList = list;
    for (const s of list) {
      const n = Number(s.num) || 0;
      if (n > 0 && s.name) titleByNum.set(n, String(s.name));
    }

    const activeNum = currentActiveNum();
    const activeTitle = currentActiveTitle(activeNum);
    lastActiveSent = `${activeNum}:${activeTitle}`;

    let awaiting = 0, errors = 0, running = 0, unread = 0;
    const unreadNums = [];
    const highlights = [];

    for (const s of list) {
      const st = s.status || 'idle';
      const num = Number(s.num) || 0;
      if (st === 'awaiting') awaiting++;
      else if (st === 'error') errors++;
      else if (st === 'running' || st === 'queued') running++;
      if (s.unread && st !== 'awaiting' && st !== 'error') {
        if (num > 0) unreadNums.push(num);
        if (num !== activeNum) unread++;
      }

      if (['awaiting', 'error', 'running', 'queued', 'paused'].includes(st) || s.unread) {
        highlights.push({
          num,
          name: String(s.name || ''),
          status: st,
          detail: String(s.detail || ''),
          progress: String(s.progress || s.last_step || ''),
          unread: !!s.unread,
          suggest: !!s.suggest
        });
      }
    }

    const rank = st => ({ awaiting: 0, error: 1, running: 2, queued: 3, paused: 4, idle: 5 }[st] ?? 6);
    highlights.sort((a, b) => rank(a.status) - rank(b.status));

    if (prevMap) {
      for (const s of list) {
        const was = prevMap[s.num];
        if ((was === 'running' || was === 'queued') && !['running', 'queued'].includes(s.status)) {
          emitNotify(s);
        }
      }
    }
    prevMap = Object.fromEntries(list.map(s => [s.num, s.status]));

    post({
      type: 'snapshot',
      awaiting,
      errors,
      running,
      unread,
      unreadNums,
      activeNum,
      activeTitle,
      highlights: highlights.slice(0, 8)
    });
  };

  const wrapNav = (fnName) => {
    const flag = `__rwWrap_${fnName}`;
    if (typeof window[fnName] === 'function' && !window[flag]) {
      window[flag] = true;
      const orig = window[fnName];
      window[fnName] = function() {
        const ret = orig.apply(this, arguments);
        queueMicrotask(() => emitActive());
        return ret;
      };
    }
  };

  const getXE = () => {
    try {
      if (typeof XE !== 'undefined' && XE) return XE;
    } catch (_) {}
    return window.XE;
  };

  const attachHooks = () => {
    const xe = getXE();
    if (xe && typeof xe.on === 'function' && !window.__rwXEHooks) {
      window.__rwXEHooks = true;
      xe.on('sessions', d => {
        if (d && Array.isArray(d.sessions)) emitSnapshot(d.sessions);
      });
      xe.on('thread', d => {
        if (d && d.num) {
          const n = Number(d.num) || 0;
          if (n > 0 && d.name) titleByNum.set(n, String(d.name));
          emitActive(n, d.name ? String(d.name) : '');
        }
      });
      try {
        if (typeof sessions !== 'undefined' && Array.isArray(sessions) && sessions.length > 0) {
          emitSnapshot(sessions);
        }
      } catch (_) {}
    }
    if (typeof window.notice === 'function' && !window.__rwNoticeWrapped) {
      window.__rwNoticeWrapped = true;
      const origNotice = window.notice;
      window.notice = function(s) {
        emitNotify(s);
        return origNotice.apply(this, arguments);
      };
    }
    wrapNav('openSession');
    wrapNav('openNew');
    wrapNav('openAdmin');
    wrapNav('goList');
  };

  window.addEventListener('hashchange', () => emitActive());
  window.addEventListener('popstate', () => queueMicrotask(() => emitActive()));

  attachHooks();
  let tries = 0;
  const timer = setInterval(() => {
    attachHooks();
    if (++tries > 20 || (window.__rwXEHooks && window.__rwNoticeWrapped && window.__rwWrap_openSession)) clearInterval(timer);
  }, 250);

  // 供原生端调用的干净入口
  window.__rwMac = {
    setFullscreen(on) {
      root.classList.toggle('macos-fullscreen', !!on);
    },
    openSession(num) {
      if (num > 0 && typeof window.openSession === 'function') {
        window.openSession(num);
        queueMicrotask(() => emitActive(num));
        return true;
      }
      return false;
    },
    openNew() {
      if (typeof window.openNew === 'function') {
        window.openNew();
        queueMicrotask(() => emitActive(0, '新对话'));
        return true;
      }
      return false;
    },
    openInNewWindow(num) {
      const n = Number(num) || 0;
      post({ type: 'openWindow', num: n > 0 ? n : 0 });
      return true;
    },
    focusSearch() {
      const q = document.querySelector('#q');
      if (q) { q.focus(); q.select(); return true; }
      return false;
    },
    keepAliveTick() {
      try {
        if (typeof window.connectEvents === 'function') window.connectEvents();
        if (typeof window.loadSessions === 'function') window.loadSessions();
      } catch (_) {}
    }
  };
})();
"""#
}
