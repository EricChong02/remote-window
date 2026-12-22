import AppKit
import WebKit
import UniformTypeIdentifiers

protocol MainWindowControllerDelegate: AnyObject {
    func mainWindowDidUpdateSnapshot(_ controller: MainWindowController, snapshot: WorkspaceSnapshot)
    func mainWindowDidUpdateActiveSession(_ controller: MainWindowController)
    func mainWindowDidChangeVisibility(_ controller: MainWindowController)
    func mainWindowShouldDestroyOnClose(_ controller: MainWindowController) -> Bool
    func mainWindowDidClose(_ controller: MainWindowController)
    func mainWindow(_ controller: MainWindowController, didRequestNewWindowForSession num: Int?)
    func mainWindow(
        _ controller: MainWindowController,
        didTriggerNotification num: Int,
        name: String,
        status: String,
        word: String,
        detail: String
    )
}

final class MainWindowController: NSWindowController,
                                  NSWindowDelegate,
                                  WKNavigationDelegate,
                                  WKUIDelegate,
                                  WKDownloadDelegate,
                                  WebBridgeDelegate {
    static let frameAutosaveName = "RemoteWindowMainFrame"

    weak var delegate: MainWindowControllerDelegate?

    let webView: WKWebView
    private let bridge = WebBridge()
    private var childWindows: [NSWindow] = []
    private var downloadDestinations: [ObjectIdentifier: URL] = [:]
    private var lastSnapshotAt = Date.distantPast
    private var keepAliveTimer: Timer?
    private var isCleanedUp = false

    private(set) var currentSnapshot: WorkspaceSnapshot = .empty
    private(set) var activeSessionNum: Int?
    private(set) var activeSessionTitle: String = ""
    private(set) var lastFocusedAt = Date()

    var isWindowVisible: Bool {
        (window?.isVisible ?? false) && !(window?.isMiniaturized ?? true)
    }

    init(
        initialSessionNum: Int? = nil,
        referenceFrame: NSRect? = nil,
        autosaveName: String? = nil
    ) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.defaultWebpagePreferences.allowsContentJavaScript = true
        config.preferences.javaScriptCanOpenWindowsAutomatically = true
        config.preferences.isElementFullscreenEnabled = true
        config.applicationNameForUserAgent = "Safari/605.1.15 RemoteWindowMac/1.0"

        let contentController = WKUserContentController()
        contentController.addUserScript(WebBridge.userScript)
        config.userContentController = contentController

        let wv = WKWebView(frame: .zero, configuration: config)
        wv.allowsBackForwardNavigationGestures = true
        wv.allowsMagnification = false
        wv.setValue(false, forKey: "drawsBackground")
        self.webView = wv

        let win = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1240, height: 820),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        win.title = "远窗"
        win.titleVisibility = .hidden
        win.titlebarAppearsTransparent = true
        win.isMovableByWindowBackground = false
        win.minSize = NSSize(width: 860, height: 560)
        win.collectionBehavior = [.fullScreenPrimary, .managed]
        win.tabbingMode = .disallowed
        win.isReleasedWhenClosed = false
        win.backgroundColor = Self.adaptiveWindowBackground()
        win.contentView = wv

        if let ref = referenceFrame {
            win.setFrame(Self.cascadedFrame(from: ref), display: false)
        } else {
            win.center()
            if let autosaveName {
                win.setFrameAutosaveName(autosaveName)
            }
        }

        super.init(window: win)

        win.delegate = self
        bridge.delegate = self
        contentController.add(bridge, name: WebBridge.handlerName)
        wv.navigationDelegate = self
        wv.uiDelegate = self
        wv.pageZoom = AppConfig.shared.pageZoom

        if let num = initialSessionNum, num > 0 {
            self.activeSessionNum = num
        }

        startKeepAliveTimer()
        loadTargetURL(sessionNum: initialSessionNum)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) {
        fatalError("init(coder:) has not been implemented")
    }

    deinit {
        cleanup()
    }

    private static func cascadedFrame(from ref: NSRect) -> NSRect {
        let stepX: CGFloat = 28
        let stepY: CGFloat = 28
        let screen = NSScreen.screens.first { $0.visibleFrame.intersects(ref) } ?? NSScreen.main
        var target = NSRect(
            x: ref.origin.x + stepX,
            y: ref.origin.y - stepY,
            width: ref.width,
            height: ref.height
        )
        guard let visible = screen?.visibleFrame else { return target }

        let nearlyFullWidth = ref.width > visible.width - 56
        let nearlyFullHeight = ref.height > visible.height - 56
        if nearlyFullWidth || nearlyFullHeight {
            let width = min(ref.width, max(980, visible.width - 80))
            let height = min(ref.height, max(640, visible.height - 64))
            target.size = NSSize(width: width, height: height)
            target.origin.x = visible.minX + 40
            target.origin.y = visible.maxY - height - 32
        } else {
            let width = min(target.width, visible.width)
            let height = min(target.height, visible.height)
            target.size = NSSize(width: width, height: height)
            let overflowRight = target.maxX > visible.maxX - 8
            let overflowBottom = target.minY < visible.minY + 8
            if overflowRight || overflowBottom {
                target.origin.x = visible.minX + 36
                target.origin.y = visible.maxY - height - 36
            }
        }
        target.origin.x = min(max(target.origin.x, visible.minX), visible.maxX - target.width)
        target.origin.y = min(max(target.origin.y, visible.minY), visible.maxY - target.height)
        return target
    }

    private static func adaptiveWindowBackground() -> NSColor {
        NSColor(name: nil) { appearance in
            let match = appearance.bestMatch(from: [.darkAqua, .aqua])
            if match == .darkAqua {
                return NSColor(calibratedRed: 0.067, green: 0.090, blue: 0.114, alpha: 1.0) // #11171d
            } else {
                return NSColor(calibratedRed: 0.910, green: 0.937, blue: 0.957, alpha: 1.0) // #e8eff4
            }
        }
    }

    // MARK: - 导航与窗口控制

    func loadTargetURL(sessionNum: Int? = nil) {
        var url = AppConfig.shared.targetURL
        if let num = sessionNum, num > 0, var comp = URLComponents(url: url, resolvingAgainstBaseURL: false) {
            comp.fragment = "s\(num)"
            if let withHash = comp.url {
                url = withHash
            }
        }
        var req = URLRequest(url: url, cachePolicy: .useProtocolCachePolicy, timeoutInterval: 30)
        req.setValue("zh-CN,zh;q=0.9", forHTTPHeaderField: "Accept-Language")
        webView.load(req)
    }

    func reloadPage() {
        if webView.url != nil {
            webView.reload()
        } else {
            loadTargetURL(sessionNum: activeSessionNum)
        }
    }

    func showAndFocus() {
        guard let window else { return }
        if window.isMiniaturized {
            window.deminiaturize(nil)
        }
        window.makeKeyAndOrderFront(nil)
        lastFocusedAt = Date()
        NSApp.activate(ignoringOtherApps: true)
        delegate?.mainWindowDidChangeVisibility(self)
    }

    func openSession(_ num: Int) {
        showAndFocus()
        guard num > 0 else { return }
        webView.evaluateJavaScript("window.__rwMac && window.__rwMac.openSession(\(num))") { _, _ in }
    }

    func openNewSession() {
        showAndFocus()
        webView.evaluateJavaScript("window.__rwMac && window.__rwMac.openNew()") { _, _ in }
    }

    func focusSearch() {
        showAndFocus()
        webView.evaluateJavaScript("window.__rwMac && window.__rwMac.focusSearch()") { _, _ in }
    }

    func applyPageZoom(_ zoom: CGFloat) {
        webView.pageZoom = zoom
    }

    func goBack() {
        if webView.canGoBack { webView.goBack() }
    }

    func goForward() {
        if webView.canGoForward { webView.goForward() }
    }

    func cleanup() {
        guard !isCleanedUp else { return }
        isCleanedUp = true
        keepAliveTimer?.invalidate()
        keepAliveTimer = nil
        webView.evaluateJavaScript("window.pauseEvents && window.pauseEvents()") { _, _ in }
        webView.stopLoading()
        webView.navigationDelegate = nil
        webView.uiDelegate = nil
        bridge.delegate = nil
        webView.configuration.userContentController.removeScriptMessageHandler(forName: WebBridge.handlerName)
        window?.delegate = nil
    }

    private func updateWindowTitle(from title: String) {
        let clean = title.trimmingCharacters(in: .whitespacesAndNewlines)
        let target = clean.isEmpty ? "远窗" : "\(clean) — 远窗"
        if window?.title != target {
            window?.title = target
        }
    }

    private func startKeepAliveTimer() {
        keepAliveTimer?.invalidate()
        keepAliveTimer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in
            guard let self else { return }
            let stale = Date().timeIntervalSince(self.lastSnapshotAt) > 25
            let hidden = !self.isWindowVisible || !NSApp.isActive
            if stale && hidden && self.webView.url != nil {
                self.webView.evaluateJavaScript("window.__rwMac && window.__rwMac.keepAliveTick()") { _, _ in }
            }
        }
    }

    // MARK: - NSWindowDelegate

    func windowDidBecomeKey(_ notification: Notification) {
        lastFocusedAt = Date()
        delegate?.mainWindowDidChangeVisibility(self)
    }

    func windowDidBecomeMain(_ notification: Notification) {
        lastFocusedAt = Date()
    }

    func windowDidMiniaturize(_ notification: Notification) {
        delegate?.mainWindowDidChangeVisibility(self)
    }

    func windowDidDeminiaturize(_ notification: Notification) {
        lastFocusedAt = Date()
        delegate?.mainWindowDidChangeVisibility(self)
    }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        if delegate?.mainWindowShouldDestroyOnClose(self) == true {
            return true
        }
        // 最后一个窗口按 ⌘W 或点红灯时藏入后台菜单栏，保持 SSE 与原生通知在线
        sender.saveFrame(usingName: Self.frameAutosaveName)
        sender.orderOut(nil)
        delegate?.mainWindowDidChangeVisibility(self)
        return false
    }

    func windowWillClose(_ notification: Notification) {
        cleanup()
        delegate?.mainWindowDidClose(self)
    }

    func windowDidEnterFullScreen(_ notification: Notification) {
        webView.evaluateJavaScript("window.__rwMac && window.__rwMac.setFullscreen(true)") { _, _ in }
    }

    func windowDidExitFullScreen(_ notification: Notification) {
        webView.evaluateJavaScript("window.__rwMac && window.__rwMac.setFullscreen(false)") { _, _ in }
    }

    // MARK: - WebBridgeDelegate

    func webBridgeDidRequestWindowDrag() {
        guard let window, let event = NSApp.currentEvent else { return }
        window.performDrag(with: event)
    }

    func webBridgeDidRequestWindowZoom() {
        window?.performZoom(nil)
    }

    func webBridgeDidRequestNewWindow(sessionNum: Int?) {
        delegate?.mainWindow(self, didRequestNewWindowForSession: sessionNum)
    }

    func webBridgeDidUpdateActiveSession(num: Int?, title: String) {
        activeSessionNum = num
        activeSessionTitle = title
        updateWindowTitle(from: title)
        delegate?.mainWindowDidUpdateActiveSession(self)
    }

    func webBridgeDidUpdateSnapshot(_ snapshot: WorkspaceSnapshot) {
        lastSnapshotAt = Date()
        currentSnapshot = snapshot
        activeSessionNum = snapshot.activeSessionNum
        activeSessionTitle = snapshot.activeSessionTitle
        updateWindowTitle(from: snapshot.activeSessionTitle)
        delegate?.mainWindowDidUpdateSnapshot(self, snapshot: snapshot)
    }

    func webBridgeDidTriggerNotification(num: Int, name: String, status: String, word: String, detail: String) {
        delegate?.mainWindow(
            self,
            didTriggerNotification: num,
            name: name,
            status: status,
            word: word,
            detail: detail
        )
    }

    // MARK: - WKNavigationDelegate

    private func isSameHost(_ url: URL) -> Bool {
        guard let targetHost = AppConfig.shared.targetURL.host?.lowercased(),
              let host = url.host?.lowercased() else { return false }
        return host == targetHost || host == "127.0.0.1" || host == "localhost"
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationAction: WKNavigationAction,
        decisionHandler: @escaping (WKNavigationActionPolicy) -> Void
    ) {
        guard let url = navigationAction.request.url else {
            decisionHandler(.allow)
            return
        }
        let scheme = (url.scheme ?? "").lowercased()
        if scheme == "mailto" || scheme == "tel" {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        if navigationAction.shouldPerformDownload {
            decisionHandler(.download)
            return
        }
        if navigationAction.navigationType == .linkActivated,
           (scheme == "http" || scheme == "https"),
           !isSameHost(url) {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(
        _ webView: WKWebView,
        decidePolicyFor navigationResponse: WKNavigationResponse,
        decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void
    ) {
        if let http = navigationResponse.response as? HTTPURLResponse,
           let disp = http.value(forHTTPHeaderField: "Content-Disposition")?.lowercased(),
           disp.contains("attachment") {
            decisionHandler(.download)
            return
        }
        if !navigationResponse.canShowMIMEType {
            decisionHandler(.download)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        let nsErr = error as NSError
        if nsErr.code == NSURLErrorCancelled { return }
        showOfflineFallback(error: error)
    }

    private func showOfflineFallback(error: Error) {
        let urlText = AppConfig.shared.targetURL.absoluteString
        let escapedURL = urlText.replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        let escapedErr = error.localizedDescription.replacingOccurrences(of: "&", with: "&amp;")
            .replacingOccurrences(of: "<", with: "&lt;")
            .replacingOccurrences(of: ">", with: "&gt;")
        let html = """
        <!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><style>
        :root{--bg:#e8eff4;--ink:#25313e;--mute:#566474;--acc:#2c4a74;--card:rgba(255,255,255,.72)}
        @media(prefers-color-scheme:dark){:root{--bg:#11171d;--ink:#e6ebf0;--mute:#a3aeb9;--acc:#a9c4ea;--card:rgba(255,255,255,.06)}}
        body{margin:0;height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);
          font:-apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;user-select:none}
        .box{max-width:380px;padding:32px 28px;border-radius:22px;background:var(--card);text-align:center;
          box-shadow:0 16px 40px rgba(0,0,0,.08)}
        h2{margin:0 0 8px;font-weight:500;font-size:19px}
        p{margin:0 0 18px;font-size:13px;line-height:1.6;color:var(--mute);word-break:break-all}
        button{border:0;border-radius:999px;padding:9px 22px;font-size:14px;font-weight:500;
          color:var(--acc);background:rgba(44,74,116,.12);cursor:pointer}
        button:hover{background:rgba(44,74,116,.2)}
        </style></head><body><div class="box">
        <h2>暂时连不上远窗</h2>
        <p>\(escapedURL)<br>\(escapedErr)</p>
        <button onclick="location.href='\(escapedURL)'">重新连接</button>
        </div></body></html>
        """
        webView.loadHTMLString(html, baseURL: nil)
    }

    // MARK: - WKUIDelegate

    func webView(
        _ webView: WKWebView,
        createWebViewWith configuration: WKWebViewConfiguration,
        for navigationAction: WKNavigationAction,
        windowFeatures: WKWindowFeatures
    ) -> WKWebView? {
        guard let url = navigationAction.request.url else { return nil }
        if !isSameHost(url) {
            NSWorkspace.shared.open(url)
            return nil
        }
        // 同域指向远窗主页面或特定对话（如 /_x/#s123）时，直接以完整远窗窗口打开
        let targetPath = AppConfig.shared.targetURL.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        let urlPath = url.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if urlPath == targetPath {
            var sessionNum: Int? = nil
            if let frag = url.fragment, frag.hasPrefix("s"), let num = Int(frag.dropFirst()), num > 0 {
                sessionNum = num
            }
            delegate?.mainWindow(self, didRequestNewWindowForSession: sessionNum)
            return nil
        }
        // 其他同域新开页（如“完整过程”或“试课预览”）用独立子窗口承载，保留登录态与视觉一致性
        let childWV = WKWebView(frame: .zero, configuration: configuration)
        childWV.navigationDelegate = self
        childWV.uiDelegate = self
        childWV.allowsBackForwardNavigationGestures = true
        let childWin = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1120, height: 760),
            styleMask: [.titled, .closable, .miniaturizable, .resizable],
            backing: .buffered,
            defer: false
        )
        childWin.title = "远窗"
        childWin.backgroundColor = Self.adaptiveWindowBackground()
        childWin.contentView = childWV
        childWin.center()
        childWin.isReleasedWhenClosed = false
        childWin.makeKeyAndOrderFront(nil)
        childWindows.append(childWin)
        NotificationCenter.default.addObserver(
            forName: NSWindow.willCloseNotification,
            object: childWin,
            queue: .main
        ) { [weak self, weak childWin] _ in
            self?.childWindows.removeAll { $0 === childWin }
        }
        return childWV
    }

    func webView(
        _ webView: WKWebView,
        runOpenPanelWith parameters: WKOpenPanelParameters,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping ([URL]?) -> Void
    ) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = parameters.allowsDirectories
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.resolvesAliases = true
        if let window {
            panel.beginSheetModal(for: window) { resp in
                completionHandler(resp == .OK ? panel.urls : nil)
            }
        } else {
            completionHandler(panel.runModal() == .OK ? panel.urls : nil)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptAlertPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping () -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "远窗"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        if let window {
            alert.beginSheetModal(for: window) { _ in completionHandler() }
        } else {
            alert.runModal()
            completionHandler()
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptConfirmPanelWithMessage message: String,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (Bool) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = "远窗"
        alert.informativeText = message
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        if let window {
            alert.beginSheetModal(for: window) { resp in
                completionHandler(resp == .alertFirstButtonReturn)
            }
        } else {
            completionHandler(alert.runModal() == .alertFirstButtonReturn)
        }
    }

    func webView(
        _ webView: WKWebView,
        runJavaScriptTextInputPanelWithPrompt prompt: String,
        defaultText: String?,
        initiatedByFrame frame: WKFrameInfo,
        completionHandler: @escaping (String?) -> Void
    ) {
        let alert = NSAlert()
        alert.messageText = prompt
        alert.addButton(withTitle: "确定")
        alert.addButton(withTitle: "取消")
        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24))
        input.stringValue = defaultText ?? ""
        alert.accessoryView = input
        if let window {
            alert.beginSheetModal(for: window) { resp in
                completionHandler(resp == .alertFirstButtonReturn ? input.stringValue : nil)
            }
        } else {
            completionHandler(alert.runModal() == .alertFirstButtonReturn ? input.stringValue : nil)
        }
    }

    @available(macOS 12.0, *)
    func webView(
        _ webView: WKWebView,
        requestMediaCapturePermissionFor origin: WKSecurityOrigin,
        initiatedByFrame frame: WKFrameInfo,
        type: WKMediaCaptureType,
        decisionHandler: @escaping (WKPermissionDecision) -> Void
    ) {
        if let targetHost = AppConfig.shared.targetURL.host?.lowercased(),
           origin.host.lowercased() == targetHost || origin.host == "127.0.0.1" || origin.host == "localhost" {
            decisionHandler(.grant)
        } else {
            decisionHandler(.prompt)
        }
    }

    // MARK: - WKDownloadDelegate

    func download(
        _ download: WKDownload,
        decideDestinationUsing response: URLResponse,
        suggestedFilename: String,
        completionHandler: @escaping (URL?) -> Void
    ) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.directoryURL = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask).first
        let finish: (NSApplication.ModalResponse) -> Void = { resp in
            if resp == .OK, let dest = panel.url {
                self.downloadDestinations[ObjectIdentifier(download)] = dest
                completionHandler(dest)
            } else {
                completionHandler(nil)
            }
        }
        if let window {
            panel.beginSheetModal(for: window, completionHandler: finish)
        } else {
            finish(panel.runModal())
        }
    }

    func downloadDidFinish(_ download: WKDownload) {
        let key = ObjectIdentifier(download)
        if let url = downloadDestinations.removeValue(forKey: key) {
            NSWorkspace.shared.activateFileViewerSelecting([url])
        }
    }

    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        downloadDestinations.removeValue(forKey: ObjectIdentifier(download))
    }
}
