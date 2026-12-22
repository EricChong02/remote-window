import AppKit

final class AppDelegate: NSObject,
                         NSApplicationDelegate,
                         NSMenuDelegate,
                         MainWindowControllerDelegate {
    private var windowControllers: [MainWindowController] = []
    private let hotKeyManager = HotKeyManager()
    private var activityToken: NSObjectProtocol?
    private var latestSnapshot: WorkspaceSnapshot = .empty
    private var closeWindowMenuItem: NSMenuItem?
    private var hotKeyMenu: NSMenu?
    private var notifyMenuItem: NSMenuItem?
    private var launchAtLoginMenuItem: NSMenuItem?

    private var activeVisibleWindowController: MainWindowController? {
        if let key = NSApp.keyWindow,
           let match = windowControllers.first(where: { $0.window === key && $0.isWindowVisible }) {
            return match
        }
        if let main = NSApp.mainWindow,
           let match = windowControllers.first(where: { $0.window === main && $0.isWindowVisible }) {
            return match
        }
        return windowControllers
            .filter { $0.isWindowVisible }
            .max(by: { $0.lastFocusedAt < $1.lastFocusedAt })
    }

    private var activeWindowController: MainWindowController {
        if let visible = activeVisibleWindowController {
            return visible
        }
        if let recent = windowControllers.max(by: { $0.lastFocusedAt < $1.lastFocusedAt }) {
            return recent
        }
        return createWindow(sessionNum: nil, show: false, forceNew: true)
    }

    private var hasAnyVisibleWindow: Bool {
        windowControllers.contains { $0.isWindowVisible }
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)

        // 防止后台隐藏窗口时被 App Nap 冻结 SSE 推送（仍允许系统正常休眠）
        activityToken = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical],
            reason: "Keep Remote Window status and notifications responsive"
        )

        setupMainMenu()

        NotificationManager.shared.configure()
        NotificationManager.shared.onOpenSession = { [weak self] num in
            if num > 0 {
                self?.openSession(num, inNewWindow: false)
            } else {
                self?.showPrimaryWindow()
            }
        }

        let launchInBackground = CommandLine.arguments.contains("--background")
        _ = createWindow(sessionNum: nil, show: !launchInBackground, forceNew: true)

        registerCurrentHotKey()
    }

    func applicationWillTerminate(_ notification: Notification) {
        if windowControllers.count == 1, let win = windowControllers.first?.window {
            win.saveFrame(usingName: MainWindowController.frameAutosaveName)
        }
        for wc in windowControllers {
            wc.cleanup()
        }
        windowControllers.removeAll()
        hotKeyManager.unregister()
        if let token = activityToken {
            ProcessInfo.processInfo.endActivity(token)
            activityToken = nil
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag {
            showPrimaryWindow()
        }
        return true
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        // 最后一个窗口关闭时留在程序坞保持通知与快捷键响应，不退出进程
        return false
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        let menu = NSMenu()
        let newWinItem = NSMenuItem(title: "新建窗口", action: #selector(onNewWindow), keyEquivalent: "")
        newWinItem.target = self
        menu.addItem(newWinItem)

        let newSessionItem = NSMenuItem(title: "新建对话", action: #selector(onNewSession), keyEquivalent: "")
        newSessionItem.target = self
        menu.addItem(newSessionItem)
        return menu
    }

    private func registerCurrentHotKey() {
        hotKeyManager.register(preset: AppConfig.shared.hotKeyPreset) { [weak self] in
            self?.toggleAllWindowsVisibility()
        }
    }

    // MARK: - 多窗口管理

    @discardableResult
    private func createWindow(
        sessionNum: Int? = nil,
        show: Bool = true,
        forceNew: Bool = false
    ) -> MainWindowController {
        // 若所有窗口都藏在菜单栏里（仅剩后台保活窗口），先唤醒它而不是叠加幽灵窗口
        if !forceNew, show, windowControllers.count == 1, let only = windowControllers.first, !only.isWindowVisible {
            if let num = sessionNum, num > 0 {
                only.openSession(num)
            } else {
                only.showAndFocus()
            }
            return only
        }

        let isFirst = windowControllers.isEmpty
        let refFrame = isFirst ? nil : activeVisibleWindowController?.window?.frame
        let autosaveName = isFirst ? MainWindowController.frameAutosaveName : nil

        let wc = MainWindowController(
            initialSessionNum: sessionNum,
            referenceFrame: refFrame,
            autosaveName: autosaveName
        )
        wc.delegate = self
        windowControllers.append(wc)
        updateCloseMenuItemTitle()

        if show {
            wc.showAndFocus()
        }
        return wc
    }

    private func showPrimaryWindow() {
        if NSApp.isHidden {
            NSApp.unhide(nil)
        }
        if hasAnyVisibleWindow {
            NSApp.activate(ignoringOtherApps: true)
            activeVisibleWindowController?.showAndFocus()
        } else {
            activeWindowController.showAndFocus()
        }
        refreshGlobalSnapshot()
    }

    private func toggleAllWindowsVisibility() {
        if NSApp.isActive && hasAnyVisibleWindow {
            // 使用系统级隐藏以完整保留多个窗口的并排布局与层级
            NSApp.hide(nil)
            return
        }
        if NSApp.isHidden {
            NSApp.unhide(nil)
        }
        if hasAnyVisibleWindow {
            NSApp.activate(ignoringOtherApps: true)
            activeVisibleWindowController?.window?.makeKeyAndOrderFront(nil)
            refreshGlobalSnapshot()
        } else {
            activeWindowController.showAndFocus()
        }
    }

    private func openSession(_ num: Int, inNewWindow: Bool) {
        guard num > 0 else {
            showPrimaryWindow()
            return
        }
        if inNewWindow {
            _ = createWindow(sessionNum: num, show: true)
            return
        }
        // 已有窗口正在看这段对话时，直接聚焦那个窗口而不切走其他窗口
        if let existing = windowControllers.first(where: { $0.activeSessionNum == num }) {
            if NSApp.isHidden { NSApp.unhide(nil) }
            existing.showAndFocus()
            return
        }
        if NSApp.isHidden { NSApp.unhide(nil) }
        activeWindowController.openSession(num)
    }

    private func updateCloseMenuItemTitle() {
        closeWindowMenuItem?.title = "关闭窗口"
    }

    private func refreshPreferenceMenuStates() {
        let currentHK = AppConfig.shared.hotKeyPreset
        for item in hotKeyMenu?.items ?? [] {
            let raw = item.representedObject as? String
            item.state = (raw == currentHK.rawValue) ? .on : .off
        }
        notifyMenuItem?.state = AppConfig.shared.notificationsEnabled ? .on : .off
        launchAtLoginMenuItem?.state = AppConfig.shared.launchAtLogin ? .on : .off
    }

    private func refreshGlobalSnapshot() {
        let visibleActiveNums = Set(
            windowControllers
                .filter { $0.isWindowVisible }
                .compactMap { $0.activeSessionNum }
        )
        let unreadCount: Int
        if !latestSnapshot.unreadSessionNums.isEmpty {
            unreadCount = latestSnapshot.unreadSessionNums.subtracting(visibleActiveNums).count
        } else {
            unreadCount = latestSnapshot.unreadCount
        }
        let adjusted = latestSnapshot.withUnreadCount(unreadCount)
        NotificationManager.shared.updateDockBadge(count: adjusted.badgeCount)
    }

    // MARK: - 标准 macOS 顶部菜单栏（确保 WKWebView 内 ⌘C/⌘V/⌘A/⌘Z 等全部原生可用）

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // 远窗（应用菜单）
        let appMenuItem = NSMenuItem()
        let appMenu = NSMenu(title: "远窗")
        appMenu.delegate = self
        appMenu.addItem(withTitle: "关于远窗", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        let urlItem = NSMenuItem(title: "连接地址…", action: #selector(onChangeURL), keyEquivalent: ",")
        urlItem.target = self
        appMenu.addItem(urlItem)

        let hkMenu = NSMenu(title: "全局快捷键")
        for preset in HotKeyPreset.allCases {
            let item = NSMenuItem(title: preset.title, action: #selector(onSelectHotKey(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = preset.rawValue
            hkMenu.addItem(item)
        }
        self.hotKeyMenu = hkMenu
        let hkRoot = NSMenuItem(title: "全局快捷键", action: nil, keyEquivalent: "")
        hkRoot.submenu = hkMenu
        appMenu.addItem(hkRoot)

        let notifyItem = NSMenuItem(title: "原生系统通知", action: #selector(onToggleNotifications), keyEquivalent: "")
        notifyItem.target = self
        self.notifyMenuItem = notifyItem
        appMenu.addItem(notifyItem)

        let testNotifyItem = NSMenuItem(title: "发送测试通知", action: #selector(onTestNotification), keyEquivalent: "")
        testNotifyItem.target = self
        appMenu.addItem(testNotifyItem)

        let loginItem = NSMenuItem(title: "开机自动启动", action: #selector(onToggleLaunchAtLogin), keyEquivalent: "")
        loginItem.target = self
        self.launchAtLoginMenuItem = loginItem
        appMenu.addItem(loginItem)
        refreshPreferenceMenuStates()

        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "隐藏远窗", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        let hideOthers = NSMenuItem(title: "隐藏其他", action: #selector(NSApplication.hideOtherApplications(_:)), keyEquivalent: "h")
        hideOthers.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(hideOthers)
        appMenu.addItem(withTitle: "全部显示", action: #selector(NSApplication.unhideAllApplications(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "退出远窗", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appMenuItem.submenu = appMenu
        mainMenu.addItem(appMenuItem)

        // 文件
        let fileMenuItem = NSMenuItem()
        let fileMenu = NSMenu(title: "文件")
        fileMenu.delegate = self
        let newSessionItem = NSMenuItem(title: "新建对话", action: #selector(onNewSession), keyEquivalent: "n")
        newSessionItem.target = self
        fileMenu.addItem(newSessionItem)
        let newWindowItem = NSMenuItem(title: "新建窗口", action: #selector(onNewWindow), keyEquivalent: "N")
        newWindowItem.keyEquivalentModifierMask = [.command, .shift]
        newWindowItem.target = self
        fileMenu.addItem(newWindowItem)
        fileMenu.addItem(.separator())
        let closeItem = NSMenuItem(title: "关闭窗口", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileMenu.addItem(closeItem)
        self.closeWindowMenuItem = closeItem
        fileMenuItem.submenu = fileMenu
        mainMenu.addItem(fileMenuItem)

        // 编辑（关键：打通 WKWebView 剪贴板与撤销快捷键）
        let editMenuItem = NSMenuItem()
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redoItem = NSMenuItem(title: "重做", action: Selector(("redo:")), keyEquivalent: "Z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(redoItem)
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editMenuItem.submenu = editMenu
        mainMenu.addItem(editMenuItem)

        // 视图
        let viewMenuItem = NSMenuItem()
        let viewMenu = NSMenu(title: "视图")
        let reloadItem = NSMenuItem(title: "重新加载", action: #selector(onReload), keyEquivalent: "r")
        reloadItem.target = self
        viewMenu.addItem(reloadItem)
        viewMenu.addItem(.separator())
        let backItem = NSMenuItem(title: "后退", action: #selector(onGoBack), keyEquivalent: "[")
        backItem.target = self
        viewMenu.addItem(backItem)
        let forwardItem = NSMenuItem(title: "前进", action: #selector(onGoForward), keyEquivalent: "]")
        forwardItem.target = self
        viewMenu.addItem(forwardItem)
        viewMenu.addItem(.separator())
        let zoomInItem = NSMenuItem(title: "放大", action: #selector(onZoomIn), keyEquivalent: "+")
        zoomInItem.target = self
        viewMenu.addItem(zoomInItem)
        let zoomInEq = NSMenuItem(title: "放大", action: #selector(onZoomIn), keyEquivalent: "=")
        zoomInEq.target = self
        zoomInEq.isAlternate = true
        viewMenu.addItem(zoomInEq)
        let zoomOutItem = NSMenuItem(title: "缩小", action: #selector(onZoomOut), keyEquivalent: "-")
        zoomOutItem.target = self
        viewMenu.addItem(zoomOutItem)
        let zoomResetItem = NSMenuItem(title: "实际大小", action: #selector(onResetZoom), keyEquivalent: "0")
        zoomResetItem.target = self
        viewMenu.addItem(zoomResetItem)
        viewMenu.addItem(.separator())
        let fullScreenItem = NSMenuItem(title: "进入全屏幕", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        fullScreenItem.keyEquivalentModifierMask = [.command, .control]
        viewMenu.addItem(fullScreenItem)
        viewMenuItem.submenu = viewMenu
        mainMenu.addItem(viewMenuItem)

        // 窗口
        let windowMenuItem = NSMenuItem()
        let windowMenu = NSMenu(title: "窗口")
        windowMenu.addItem(withTitle: "最小化", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowMenu.addItem(withTitle: "缩放", action: #selector(NSWindow.performZoom(_:)), keyEquivalent: "")
        windowMenu.addItem(.separator())
        windowMenu.addItem(withTitle: "前置全部窗口", action: #selector(NSApplication.arrangeInFront(_:)), keyEquivalent: "")
        windowMenuItem.submenu = windowMenu
        mainMenu.addItem(windowMenuItem)

        NSApp.mainMenu = mainMenu
        NSApp.windowsMenu = windowMenu
    }

    func menuWillOpen(_ menu: NSMenu) {
        updateCloseMenuItemTitle()
        refreshPreferenceMenuStates()
    }

    @objc private func onNewWindow() { _ = createWindow(sessionNum: nil, show: true) }
    @objc private func onNewSession() { activeWindowController.openNewSession() }
    @objc private func onReload() { activeWindowController.reloadPage() }
    @objc private func onGoBack() { activeWindowController.goBack() }
    @objc private func onGoForward() { activeWindowController.goForward() }

    @objc private func onZoomIn() {
        let next = min(AppConfig.shared.pageZoom + 0.1, 1.8)
        applyZoomToAllWindows(next)
    }

    @objc private func onZoomOut() {
        let next = max(AppConfig.shared.pageZoom - 0.1, 0.7)
        applyZoomToAllWindows(next)
    }

    @objc private func onResetZoom() {
        applyZoomToAllWindows(1.0)
    }

    private func applyZoomToAllWindows(_ zoom: CGFloat) {
        AppConfig.shared.pageZoom = zoom
        for wc in windowControllers {
            wc.applyPageZoom(zoom)
        }
    }

    @objc private func onChangeURL() {
        showPrimaryWindow()
        let alert = NSAlert()
        alert.messageText = "设置远窗连接地址"
        alert.informativeText = "留空则自动读取本机配置文件中的地址（当前：\(AppConfig.shared.targetURL.absoluteString)）。"
        alert.addButton(withTitle: "保存并连接")
        alert.addButton(withTitle: "恢复自动")
        alert.addButton(withTitle: "取消")

        let input = NSTextField(frame: NSRect(x: 0, y: 0, width: 340, height: 24))
        input.placeholderString = AppConfig.fallbackURLString
        input.stringValue = AppConfig.shared.customURLString ?? AppConfig.shared.targetURL.absoluteString
        alert.accessoryView = input

        let resp = alert.runModal()
        if resp == .alertFirstButtonReturn {
            let raw = input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
            if raw.isEmpty {
                AppConfig.shared.customURLString = nil
                reloadAllTargetURLs()
            } else if AppConfig.shared.normalizedURL(from: raw) != nil {
                AppConfig.shared.customURLString = raw
                reloadAllTargetURLs()
            }
        } else if resp == .alertSecondButtonReturn {
            AppConfig.shared.customURLString = nil
            reloadAllTargetURLs()
        }
    }

    private func reloadAllTargetURLs() {
        for wc in windowControllers {
            wc.loadTargetURL(sessionNum: wc.activeSessionNum)
        }
    }

    // MARK: - MainWindowControllerDelegate

    func mainWindowDidUpdateSnapshot(_ controller: MainWindowController, snapshot: WorkspaceSnapshot) {
        latestSnapshot = snapshot
        refreshGlobalSnapshot()
    }

    func mainWindowDidUpdateActiveSession(_ controller: MainWindowController) {
        refreshGlobalSnapshot()
    }

    func mainWindowDidChangeVisibility(_ controller: MainWindowController) {
        refreshGlobalSnapshot()
    }

    func mainWindowShouldDestroyOnClose(_ controller: MainWindowController) -> Bool {
        windowControllers.count > 1
    }

    func mainWindowDidClose(_ controller: MainWindowController) {
        windowControllers.removeAll { $0 === controller }
        updateCloseMenuItemTitle()
        refreshGlobalSnapshot()
    }

    func mainWindow(_ controller: MainWindowController, didRequestNewWindowForSession num: Int?) {
        _ = createWindow(sessionNum: num, show: true, forceNew: true)
    }

    func mainWindow(
        _ controller: MainWindowController,
        didTriggerNotification num: Int,
        name: String,
        status: String,
        word: String,
        detail: String
    ) {
        // 仅当远窗在前台且当前聚焦窗口正看着同一个对话时才静默，避免多窗口里被遮挡或侧边对话漏通知
        let watchingSameSession = NSApp.isActive
            && (activeVisibleWindowController?.activeSessionNum == num)
        guard !watchingSameSession else { return }
        NotificationManager.shared.postSessionNotification(
            num: num,
            name: name,
            status: status,
            word: word,
            detail: detail
        )
    }

    // MARK: - 应用偏好菜单动作

    @objc private func onSelectHotKey(_ sender: NSMenuItem) {
        guard let raw = sender.representedObject as? String,
              let preset = HotKeyPreset(rawValue: raw) else { return }
        AppConfig.shared.hotKeyPreset = preset
        registerCurrentHotKey()
        refreshPreferenceMenuStates()
    }

    @objc private func onToggleNotifications() {
        AppConfig.shared.notificationsEnabled.toggle()
        refreshPreferenceMenuStates()
    }

    @objc private func onTestNotification() {
        NotificationManager.shared.sendTestNotification()
    }

    @objc private func onToggleLaunchAtLogin() {
        AppConfig.shared.setLaunchAtLogin(!AppConfig.shared.launchAtLogin)
        refreshPreferenceMenuStates()
    }
}
