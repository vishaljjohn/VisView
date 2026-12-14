// VisView — the Mac app.
// A window around the local viewer (server.py + the facegroups scanner, both inside the app bundle).
//
// Which photos folder it shows:
//   1. the folder you picked with File › Choose Photos Folder… (remembered for this copy of the app), else
//   2. the folder the app is in, when it sits in a folder of photos (not in Applications, the Desktop or next to its own files), else
//   3. the folder you picked last time, else it asks.
// If that folder is on a drive that isn't plugged in, it waits for the drive (or lets you choose another folder).
// Nothing is ever written to your photos. The index lives in <photos>/_FaceGroups if one is already there,
// otherwise in ~/Library/Application Support/VisView/Libraries/.
import AppKit
import WebKit
import CoreServices
import QuickLookUI
import ImageIO
import UserNotifications
import LocalAuthentication
import Contacts
import ServiceManagement

let appName = "VisView"

final class AppDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler, NSWindowDelegate, NSToolbarDelegate, NSDraggingSource, QLPreviewPanelDataSource, QLPreviewPanelDelegate, UNUserNotificationCenterDelegate, NSMenuItemValidation {
    var window: NSWindow!
    var backItem: NSToolbarItem?
    var forwardItem: NSToolbarItem?
    var navObservers: [NSKeyValueObservation] = []
    var viewerOpen = false   // a photo is open in the viewer (the page tells us): Back closes it
    var web: WKWebView!
    var server: Process?
    var serverURL: URL?
    var library: URL?
    let phone = PhoneImporter()   // iPhone import by cable (mac/PhoneImport.swift)
    var logHandle: FileHandle?
    var pendingOpen: URL?            // a folder handed to us (Dock drop / Open With) before the window existed
    var recentMenu = NSMenu(title: "Open Recent")
    var statusItem: NSStatusItem?
    var fsStream: FSEventStreamRef?
    var watchTimer: Timer?           // fires 5 s after the last change in the library (or 60 s into a long import)
    var watchFirst: Date?            // the first change not scanned yet
    var volumeObservers: [NSObjectProtocol] = []
    var previewURL: URL?             // file shown by Quick Look
    let defaults = UserDefaults.standard
    var bundleKey: String { "library:" + Bundle.main.bundleURL.standardizedFileURL.path }

    // MARK: launch

    func applicationDidFinishLaunching(_ n: Notification) {
        buildMenu()
        buildWindow()
        UNUserNotificationCenter.current().delegate = self
        if flag("menuBarMode", false) { setMenuBar(true) }
        setUpPhoneImport()
        if let u = pendingOpen { pendingOpen = nil; defaults.set(u.path, forKey: bundleKey); open(library: u); return }
        guard let lib = resolveLibrary() else { NSApp.terminate(nil); return }
        open(library: lib)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { !flag("menuBarMode", false) }

    func applicationWillTerminate(_ n: Notification) { stopWatching(); stopServer() }

    /// a boolean preference with a default
    func flag(_ key: String, _ def: Bool) -> Bool { defaults.object(forKey: key) == nil ? def : defaults.bool(forKey: key) }

    // MARK: open a folder from the Dock / Finder ("Open With")

    func application(_ app: NSApplication, open urls: [URL]) {
        guard var u = urls.first else { return }
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: u.path, isDirectory: &isDir) else { return }
        if !isDir.boolValue { u = u.deletingLastPathComponent() }   // a photo or video: show its folder
        if window == nil { pendingOpen = u; return }
        defaults.set(u.path, forKey: bundleKey)
        open(library: u)
        showWindow(nil)
    }

    func applicationShouldHandleReopen(_ app: NSApplication, hasVisibleWindows: Bool) -> Bool {
        window.makeKeyAndOrderFront(nil); return true
    }

    @objc func showWindow(_ s: Any?) {
        window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
    }

    // MARK: which folder

    func isApplicationsFolder(_ u: URL) -> Bool {
        let p = u.standardizedFileURL.path
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        // (also Downloads, Desktop and Documents: an app kept there is not "placed in a photos folder")
        return p == "/Applications" || p.hasPrefix("/Applications/") || p == home + "/Applications" || p.hasPrefix(home + "/Applications/")
            || p.contains("/AppTranslocation/") || p == home + "/Downloads" || p == home + "/Desktop" || p == home + "/Documents"
            || p == home
    }

    /// true when the folder holds the app's own files (its source/index folder sits beside the app), not photos
    func isAppsOwnFolder(_ u: URL) -> Bool {
        let fm = FileManager.default
        guard let items = try? fm.contentsOfDirectory(atPath: u.path) else { return false }
        return items.contains { fm.fileExists(atPath: u.appendingPathComponent($0).appendingPathComponent("server.py").path) }
    }

    /// "/Volumes/<drive>" for a folder on a drive that is not plugged in right now, else nil
    func missingVolume(_ path: String) -> String? {
        let parts = (path as NSString).pathComponents   // ["/", "Volumes", "<drive>", ...]
        guard parts.count >= 3, parts[1] == "Volumes" else { return nil }
        let vol = "/Volumes/" + parts[2]
        return FileManager.default.fileExists(atPath: vol) ? nil : vol
    }

    /// The saved folder is on an unplugged drive: wait for it. Returns the folder once it is back, another folder, or nil to quit.
    func waitForDrive(_ path: String, volume: String) -> URL? {
        while true {
            let a = NSAlert()
            a.messageText = "Connect “\((volume as NSString).lastPathComponent)”"
            a.informativeText = "Your photos are on the drive “\((volume as NSString).lastPathComponent)”, which isn't connected. Plug it in and the photos open by themselves.\n\n\(path)"
            a.addButton(withTitle: "Try Again")
            a.addButton(withTitle: "Choose Another Folder…")
            a.addButton(withTitle: "Quit")
            NSApp.activate(ignoringOtherApps: true)
            // open by itself as soon as the drive is mounted
            let obs = NSWorkspace.shared.notificationCenter.addObserver(forName: NSWorkspace.didMountNotification, object: nil, queue: .main) { _ in
                if FileManager.default.fileExists(atPath: path) { NSApp.abortModal() }
            }
            let r = a.runModal()
            NSWorkspace.shared.notificationCenter.removeObserver(obs)
            if FileManager.default.fileExists(atPath: path) { return URL(fileURLWithPath: path, isDirectory: true) }
            if r == .alertSecondButtonReturn {
                if let u = askForFolder(first: false) { defaults.set(u.path, forKey: bundleKey); return u }
            } else if r == .alertThirdButtonReturn { return nil }
        }
    }

    func resolveLibrary() -> URL? {
        let fm = FileManager.default
        var isDir: ObjCBool = false
        // a saved folder that is there, or on a drive that is unplugged (wait for it); nil if neither
        func saved(_ key: String) -> URL?? {
            guard let p = defaults.string(forKey: key) else { return nil }
            if fm.fileExists(atPath: p, isDirectory: &isDir), isDir.boolValue { return .some(URL(fileURLWithPath: p, isDirectory: true)) }
            if let vol = missingVolume(p) { return .some(waitForDrive(p, volume: vol)) }
            return nil
        }
        if let u = saved(bundleKey) { return u }
        let parent = Bundle.main.bundleURL.deletingLastPathComponent()
        if !isApplicationsFolder(parent) && !isAppsOwnFolder(parent) {
            return parent
        }
        if let u = saved("lastLibrary") { return u }
        return askForFolder(first: true)
    }

    func askForFolder(first: Bool) -> URL? {
        NSApp.activate(ignoringOtherApps: true)
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true
        panel.canChooseFiles = false
        panel.allowsMultipleSelection = false
        panel.canCreateDirectories = false
        panel.prompt = "Show Photos"
        panel.message = first ? "Where are your photos? Choose the folder to show — everything inside it (and its subfolders) is found. Your files are only read, never changed."
                              : "Choose the folder of photos to show. Your files are only read, never changed."
        if let l = library { panel.directoryURL = l }
        guard panel.runModal() == .OK, let u = panel.url else { return nil }
        return u
    }

    @objc func chooseFolder(_ sender: Any?) {
        guard let u = askForFolder(first: false) else { return }
        defaults.set(u.path, forKey: bundleKey)
        open(library: u)
    }

    // MARK: server

    func open(library lib: URL) {
        library = lib
        defaults.set(lib.path, forKey: "lastLibrary")
        window.title = appName + " — " + (lib.lastPathComponent.isEmpty ? lib.path : lib.lastPathComponent)
        window.representedURL = lib
        addRecent(lib)
        startWatching()
        showMessage("Opening your photos…", detail: lib.path)
        stopServer()
        startServer()
    }

    func startServer() {
        guard let res = Bundle.main.resourceURL else { return }
        let py = ["/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"].first { FileManager.default.isExecutableFile(atPath: $0) }
        guard let python = py else {
            showMessage("Python 3 is needed", detail: "Install Apple's Command Line Tools (run “xcode-select --install” in Terminal), then open the app again.")
            return
        }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: python)
        p.arguments = ["-u", res.appendingPathComponent("server.py").path, "--no-browser"] + (flag("scanOnOpen", true) ? ["--scan"] : [])
        var env = ProcessInfo.processInfo.environment
        env["FG_LIBRARY"] = library!.path
        env.removeValue(forKey: "FG_STORE")
        env["FACEGROUPS_PORT"] = env["FACEGROUPS_PORT"] ?? String(serverPort)
        p.environment = env
        p.currentDirectoryURL = res
        let pipe = Pipe()
        p.standardOutput = pipe
        p.standardError = pipe
        // keep a log, and watch for the line that says where the viewer is running
        let logs = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Logs")
        try? FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true)
        let logURL = logs.appendingPathComponent("VisView.log")
        if !FileManager.default.fileExists(atPath: logURL.path) { FileManager.default.createFile(atPath: logURL.path, contents: nil) }
        logHandle = try? FileHandle(forWritingTo: logURL)
        logHandle?.seekToEndOfFile()
        var buffer = ""
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let d = h.availableData
            guard !d.isEmpty else { h.readabilityHandler = nil; return }
            try? self?.logHandle?.write(contentsOf: d)
            buffer += String(decoding: d, as: UTF8.self)
            while let nl = buffer.firstIndex(of: "\n") {
                let line = String(buffer[..<nl]); buffer.removeSubrange(...nl)
                self?.handleServerLine(line)
            }
        }
        p.terminationHandler = { [weak self] proc in
            DispatchQueue.main.async {
                guard let self = self, self.server === proc else { return }
                self.server = nil
                // it exits at once when a viewer for this folder is already running: that one is used instead
                if self.serverURL == nil {
                    self.showMessage("The viewer stopped unexpectedly", detail: "Details are in ~/Library/Logs/VisView.log")
                }
            }
        }
        serverURL = nil
        do { try p.run(); server = p } catch {
            showMessage("Could not start the viewer", detail: error.localizedDescription)
        }
    }

    func handleServerLine(_ line: String) {
        var url: URL? = nil
        if let r = line.range(of: "running at ") {
            let rest = line[r.upperBound...].split(separator: " ").first.map(String.init) ?? ""
            url = URL(string: rest)
        } else if let r = line.range(of: "already running on port ") {
            let port = line[r.upperBound...].trimmingCharacters(in: .whitespaces)
            url = URL(string: "http://127.0.0.1:\(port)/")
        }
        guard let u = url else { return }
        DispatchQueue.main.async {
            // the port asked for was taken by another program: keep the one that worked, so the page's own settings
            // (kept by the browser engine per address) stay the same next time, and say so once
            if let got = u.port, got != self.serverPort, ProcessInfo.processInfo.environment["FACEGROUPS_PORT"] == nil {
                let was = self.serverPort
                self.defaults.set(got, forKey: "serverPort")
                DispatchQueue.main.asyncAfter(deadline: .now() + 3) {
                    self.web.evaluateJavaScript("window.toast && toast('Port \(was) was in use by another program, so VisView now uses port \(got). You can change it in Settings.')")
                }
            }
            self.serverURL = u
            self.web.load(URLRequest(url: u))
            DispatchQueue.main.asyncAfter(deadline: .now() + 10) { self.checkMemories() }
            if self.flag("contactsSync", false) { self.syncContacts(ask: false) }   // pick up contacts added since last time
        }
    }

    /// the port the viewer runs on (Settings › Advanced); 8766 unless that was taken or you chose another
    var serverPort: Int { let p = defaults.integer(forKey: "serverPort"); return (1024...65535).contains(p) ? p : 8766 }

    /// the port is locked: changing it needs the Mac's password (or Touch ID), asked here in the app, so a page can't
    /// change it by itself. Unlocking lasts 2 minutes. (VisView moving to a free port by itself needs nothing.)
    var portUnlockedUntil = Date.distantPast

    func askOwner(_ reason: String, _ done: @escaping (Bool) -> Void) {
        let ctx = LAContext(); var err: NSError?
        guard ctx.canEvaluatePolicy(.deviceOwnerAuthentication, error: &err) else { done(false); return }
        ctx.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason) { ok, _ in DispatchQueue.main.async { done(ok) } }
    }

    func unlockPort() {
        askOwner("change the port VisView uses") { ok in
            if ok { self.portUnlockedUntil = Date().addingTimeInterval(120) }
            self.web.evaluateJavaScript("window.onPortUnlock && onPortUnlock(\(ok ? "true" : "false"))")
        }
    }

    func requestPort(_ p: Int) {
        guard (1024...65535).contains(p), p != serverPort else { return }
        if Date() < portUnlockedUntil { portUnlockedUntil = .distantPast; setPort(p); return }
        askOwner("change the port VisView uses") { ok in if ok { self.setPort(p) } }
    }

    func setPort(_ p: Int) {
        guard (1024...65535).contains(p), p != serverPort else { return }
        defaults.set(p, forKey: "serverPort")
        stopServer()
        showMessage("Restarting on port \(p)…", detail: library?.path ?? "")
        startServer()
    }

    // MARK: the app's own options, shown and changed on the page's Settings tab

    var openAtLogin: Bool { SMAppService.mainApp.status == .enabled }

    func sendPrefs() {
        let p: [String: Any] = ["watchFolder": flag("watchFolder", true), "scanOnOpen": flag("scanOnOpen", true),
                                "menuBarMode": flag("menuBarMode", false), "memoryNotify": flag("memoryNotify", true),
                                "contactsSync": flag("contactsSync", false), "openAtLogin": openAtLogin, "iphoneImport": flag("iphoneImport", false), "port": serverPort,
                                "version": Bundle.main.object(forInfoDictionaryKey: "CFBundleVersion") as? String ?? ""]
        guard let d = try? JSONSerialization.data(withJSONObject: p), let j = String(data: d, encoding: .utf8) else { return }
        web.evaluateJavaScript("window.onAppPrefs && onAppPrefs(\(j))")
    }

    /// "key:1" / "key:0" from the Settings tab
    func setPref(_ kv: String) {
        let parts = kv.split(separator: ":").map(String.init)
        guard parts.count == 2 else { return }
        let on = parts[1] == "1"
        switch parts[0] {
        case "watchFolder": defaults.set(on, forKey: "watchFolder"); startWatching()
        case "scanOnOpen": defaults.set(on, forKey: "scanOnOpen")
        case "menuBarMode": defaults.set(on, forKey: "menuBarMode"); setMenuBar(on)
        case "memoryNotify": defaults.set(on, forKey: "memoryNotify")
        case "iphoneImport": defaults.set(on, forKey: "iphoneImport"); if on { phone.start() }
        case "openAtLogin":
            do { if on { try SMAppService.mainApp.register() } else { try SMAppService.mainApp.unregister() } } catch {
                web.evaluateJavaScript("window.toast && toast('macOS didn’t allow that. Check System Settings › General › Login Items.')")
            }
        default: return
        }
        sendPrefs()
    }

    func setUpPhoneImport() {
        phone.auto = { [weak self] in self?.flag("iphoneImport", false) ?? false }
        phone.server = { [weak self] in self?.serverURL }
        phone.status = { [weak self] t in
            guard let self = self, let d = try? JSONSerialization.data(withJSONObject: [t]), let j = String(data: d, encoding: .utf8) else { return }
            self.web.evaluateJavaScript("window.onPhoneStatus && onPhoneStatus(\(j)[0])")
        }
        phone.finished = { [weak self] n in
            guard let self = self, n > 0 else { return }
            self.notify(##"{"id":"iphone-import","title":"iPhone import","body":"\##(n) new photo\##(n == 1 ? "" : "s") imported","hash":"#/recent"}"##)
        }
        if flag("iphoneImport", false) { phone.start() }
    }

    func stopServer() {
        if let p = server, p.isRunning { p.terminate() }   // a scan it started keeps going on its own and is picked up next time
        server = nil
    }

    // MARK: window

    func buildWindow() {
        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []   // grid videos play silently while scrolling
        cfg.preferences.isElementFullscreenEnabled = true
        cfg.userContentController.add(self, name: "app")
        cfg.applicationNameForUserAgent = "VisView/1.0 Safari/605.1.15"
        web = WKWebView(frame: .zero, configuration: cfg)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.allowsMagnification = true
        web.allowsBackForwardNavigationGestures = true   // two-finger swipe left/right on the trackpad
        web.setValue(false, forKey: "drawsBackground")
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let w = min(1400, screen.width * 0.9), h = min(900, screen.height * 0.9)
        window = NSWindow(contentRect: NSRect(x: screen.midX - w / 2, y: screen.midY - h / 2, width: w, height: h),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView], backing: .buffered, defer: false)
        window.title = appName
        window.isReleasedWhenClosed = false   // menu bar mode keeps the window around
        window.minSize = NSSize(width: 640, height: 420)
        window.backgroundColor = NSColor(calibratedRed: 0.075, green: 0.075, blue: 0.08, alpha: 1)
        window.appearance = NSAppearance(named: .darkAqua)
        window.contentView = web
        window.delegate = self
        window.setFrameAutosaveName("MainWindow")
        window.tabbingMode = .disallowed
        let tb = NSToolbar(identifier: "main")
        tb.delegate = self
        tb.displayMode = .iconOnly
        tb.allowsUserCustomization = false
        window.toolbar = tb
        window.toolbarStyle = .unifiedCompact
        navObservers = [web.observe(\.canGoBack) { [weak self] _, _ in self?.updateNav() },
                        web.observe(\.canGoForward) { [weak self] _, _ in self?.updateNav() },
                        web.observe(\.url) { [weak self] _, _ in self?.updateNav() }]
        // the back / forward buttons on a mouse
        NSEvent.addLocalMonitorForEvents(matching: .otherMouseDown) { [weak self] e in
            if e.buttonNumber == 3 { self?.goBack(nil); return nil }
            if e.buttonNumber == 4 { self?.goForward(nil); return nil }
            return e
        }
        // ⌘[ and ⌘] (there's no Go menu: the toolbar has the back / forward buttons)
        NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard e.modifierFlags.intersection(.deviceIndependentFlagsMask) == .command, let self = self, e.window == self.window else { return e }
            if e.charactersIgnoringModifiers == "[" { self.goBack(nil); return nil }
            if e.charactersIgnoringModifiers == "]" { self.goForward(nil); return nil }
            return e
        }
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    // MARK: back / forward

    /// Back is possible to an earlier page of the viewer (not to the "Opening your photos…" screen shown while it starts).
    var canBack: Bool { viewerOpen || (web.backForwardList.backItem.map { $0.url.host == "127.0.0.1" } ?? false) }
    var canForward: Bool { web.backForwardList.forwardItem.map { $0.url.host == "127.0.0.1" } ?? false }

    func updateNav() {
        DispatchQueue.main.async {
            self.backItem?.isEnabled = self.canBack
            self.forwardItem?.isEnabled = self.canForward
        }
    }

    @objc func goBack(_ s: Any?) {
        if viewerOpen { web.evaluateJavaScript("closeViewer()"); return }   // like Google Photos: Back leaves the photo first
        if canBack { web.goBack() }
    }

    @objc func goForward(_ s: Any?) { if canForward { web.goForward() } }

    func toolbarAllowedItemIdentifiers(_ t: NSToolbar) -> [NSToolbarItem.Identifier] { [.init("back"), .init("forward")] }
    func toolbarDefaultItemIdentifiers(_ t: NSToolbar) -> [NSToolbarItem.Identifier] { [.init("back"), .init("forward")] }

    func toolbar(_ t: NSToolbar, itemForItemIdentifier id: NSToolbarItem.Identifier, willBeInsertedIntoToolbar flag: Bool) -> NSToolbarItem? {
        let back = id.rawValue == "back"
        let item = NSToolbarItem(itemIdentifier: id)
        item.label = back ? "Back" : "Forward"
        item.toolTip = back ? "Back (⌘[)" : "Forward (⌘])"
        item.image = NSImage(systemSymbolName: back ? "chevron.backward" : "chevron.forward", accessibilityDescription: item.label)
        item.isBordered = true
        item.isNavigational = true   // sits next to the window buttons, like Finder and Safari
        item.autovalidates = false
        item.isEnabled = false
        item.target = self
        item.action = back ? #selector(goBack(_:)) : #selector(goForward(_:))
        if back { backItem = item } else { forwardItem = item }
        return item
    }

    func showMessage(_ title: String, detail: String) {
        func e(_ s: String) -> String { s.replacingOccurrences(of: "&", with: "&amp;").replacingOccurrences(of: "<", with: "&lt;") }
        web.loadHTMLString("""
        <html><body style="background:#131314;color:#e3e3e3;font:15px -apple-system;display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
        <div style="text-align:center;max-width:520px;line-height:1.5"><div style="font-size:22px;margin-bottom:8px">\(e(title))</div>
        <div style="color:#9aa0a6;word-break:break-all">\(e(detail))</div></div></body></html>
        """, baseURL: nil)
    }

    // links that leave the viewer (maps, "Open original" in a new tab) open in the default browser
    func webView(_ w: WKWebView, decidePolicyFor a: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        if let u = a.request.url, let host = u.host, host != "127.0.0.1" && host != "localhost" {
            // anything that leaves the viewer goes to the default browser (web links only) and never loads in this window
            if a.navigationType == .linkActivated, ["http", "https"].contains(u.scheme?.lowercased() ?? "") { NSWorkspace.shared.open(u) }
            decisionHandler(.cancel); return
        }
        decisionHandler(.allow)
    }

    func webView(_ w: WKWebView, createWebViewWith c: WKWebViewConfiguration, for a: WKNavigationAction, windowFeatures f: WKWindowFeatures) -> WKWebView? {
        if let u = a.request.url, ["http", "https"].contains(u.scheme?.lowercased() ?? "") { NSWorkspace.shared.open(u) }   // never file:// or custom schemes
        return nil
    }

    func webView(_ w: WKWebView, runJavaScriptAlertPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert(); a.messageText = m; a.runModal(); completionHandler()
    }

    func webView(_ w: WKWebView, runJavaScriptConfirmPanelWithMessage m: String, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert(); a.messageText = m; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        completionHandler(a.runModal() == .alertFirstButtonReturn)
    }

    func webView(_ w: WKWebView, runJavaScriptTextInputPanelWithPrompt p: String, defaultText: String?, initiatedByFrame f: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert(); a.messageText = p; a.addButton(withTitle: "OK"); a.addButton(withTitle: "Cancel")
        let tf = NSTextField(frame: NSRect(x: 0, y: 0, width: 280, height: 24)); tf.stringValue = defaultText ?? ""; a.accessoryView = tf
        completionHandler(a.runModal() == .alertFirstButtonReturn ? tf.stringValue : nil)
    }

    func webView(_ w: WKWebView, didCommit n: WKNavigation!) { viewerOpen = false; updateNav() }   // a fresh page has no photo open

    func webViewWebContentProcessDidTerminate(_ w: WKWebView) { if let u = serverURL { w.load(URLRequest(url: u)) } }

    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        // only the viewer's own page (served from this Mac) may ask for files; a page loaded from anywhere else is ignored
        let host = m.frameInfo.request.url?.host ?? ""
        guard m.frameInfo.isMainFrame, host == "127.0.0.1" || host == "localhost" else { return }
        let body = m.body as? String ?? ""
        if body.hasPrefix("drag:") { startDrag(String(body.dropFirst(5))); return }
        if body.hasPrefix("share:") { share(String(body.dropFirst(6))); return }
        if body.hasPrefix("quicklook:") { quickLook(String(body.dropFirst(10))); return }
        if body.hasPrefix("savefiles:") { saveCopies(String(body.dropFirst(10))); return }
        if body.hasPrefix("sharefiles:") { shareMany(String(body.dropFirst(11))); return }
        if body.hasPrefix("notify:") { notify(String(body.dropFirst(7))); return }
        if body == "port:unlock" { unlockPort(); return }
        if body.hasPrefix("port:") { requestPort(Int(body.dropFirst(5)) ?? 0); return }
        if body == "prefs" { sendPrefs(); return }
        if body == "iphone:import" { phone.importNow(); return }
        if body.hasPrefix("pref:") { setPref(String(body.dropFirst(5))); return }
        if body == "showsaved" { if !lastSaved.isEmpty { NSWorkspace.shared.activateFileViewerSelecting(lastSaved) }; return }
        switch body {
        case "chooseFolder": chooseFolder(nil)
        case "contacts:on": defaults.set(true, forKey: "contactsSync"); syncContacts(ask: true)
        case "contacts:off":
            defaults.set(false, forKey: "contactsSync")
            try? FileManager.default.removeItem(at: contactsFile)
            web.evaluateJavaScript("window.onContactsSynced && onContactsSynced(0, 'off')")
        case "viewer:1": viewerOpen = true; updateNav()
        case "viewer:0": viewerOpen = false; updateNav()
        case "unlock":   // Hidden photos: Touch ID (or the Mac's password) before showing them
            let ctx = LAContext(); var err: NSError?
            let policy: LAPolicy = .deviceOwnerAuthentication
            guard ctx.canEvaluatePolicy(policy, error: &err) else { web.evaluateJavaScript("window.onUnlockResult && onUnlockResult(true)"); return }
            ctx.evaluatePolicy(policy, localizedReason: "show your hidden photos") { ok, _ in
                DispatchQueue.main.async { self.web.evaluateJavaScript("window.onUnlockResult && onUnlockResult(\(ok ? "true" : "false"))") }
            }
        case "dictate":   // voice search: macOS Dictation types into the focused search box (no extra permissions)
            web.window?.makeFirstResponder(web)
            NSApp.sendAction(Selector(("startDictation:")), to: nil, from: nil)
        default: break
        }
    }

    // MARK: names from Contacts (off until turned on in Settings; plugins/contacts.py reads the file)

    var contactsFile: URL {
        FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/\(appName)/contacts.json")
    }

    /// names, nicknames and birthdays only (no numbers, addresses or photos), written for the viewer to suggest names
    func syncContacts(ask: Bool) {
        let report: (Int, String) -> Void = { n, err in
            DispatchQueue.main.async { self.web.evaluateJavaScript("window.onContactsSynced && onContactsSynced(\(n), '\(err)')") }
        }
        let read = {
            DispatchQueue.global(qos: .utility).async {
                let keys = [CNContactFormatter.descriptorForRequiredKeys(for: .fullName), CNContactNicknameKey as CNKeyDescriptor,
                            CNContactBirthdayKey as CNKeyDescriptor]
                var people: [[String: String]] = []
                do {
                    try CNContactStore().enumerateContacts(with: CNContactFetchRequest(keysToFetch: keys)) { c, _ in
                        let name = CNContactFormatter.string(from: c, style: .fullName) ?? ""
                        guard !name.isEmpty || !c.nickname.isEmpty else { return }
                        var e = ["name": name]
                        if !c.nickname.isEmpty { e["nickname"] = c.nickname }
                        if let b = c.birthday, let m = b.month, let d = b.day {
                            e["birthday"] = b.year.map { String(format: "%04d-%02d-%02d", $0, m, d) } ?? String(format: "--%02d-%02d", m, d)
                        }
                        people.append(e)
                    }
                    let out: [String: Any] = ["synced": Date().timeIntervalSince1970, "people": people]
                    try FileManager.default.createDirectory(at: self.contactsFile.deletingLastPathComponent(), withIntermediateDirectories: true)
                    try JSONSerialization.data(withJSONObject: out).write(to: self.contactsFile, options: .atomic)
                    report(people.count, "")
                } catch {
                    report(0, "failed")
                }
            }
        }
        switch CNContactStore.authorizationStatus(for: .contacts) {
        case .notDetermined:
            guard ask else { return }
            CNContactStore().requestAccess(for: .contacts) { ok, _ in ok ? read() : report(0, "denied") }
        case .denied, .restricted:
            if ask { report(0, "denied") }
        default:   // authorized (or limited to some contacts)
            read()
        }
    }

    // MARK: files from the page (drag out, Share, Quick Look)

    /// A library-relative path from the page, as a file inside the library (never outside it), else nil.
    func resolve(_ rel: String) -> URL? {
        guard let lib = library, !rel.isEmpty, !rel.hasPrefix("/"), !(rel as NSString).pathComponents.contains("..") else { return nil }
        // resolve symlinks on both sides: a link inside the library that points elsewhere must not escape it
        let base = lib.resolvingSymlinksInPath().standardizedFileURL.path
        let u = lib.appendingPathComponent(rel).resolvingSymlinksInPath().standardizedFileURL
        guard u.path.hasPrefix(base + "/"), !u.path.hasPrefix(base + "/_FaceGroups/"), FileManager.default.fileExists(atPath: u.path) else { return nil }
        return u
    }

    func startDrag(_ json: String) {
        guard let data = json.data(using: .utf8), let rels = try? JSONSerialization.jsonObject(with: data) as? [String] else { return }
        let urls = rels.compactMap(resolve)
        guard !urls.isEmpty else { return }
        let pt = web.convert(window.mouseLocationOutsideOfEventStream, from: nil)
        let items: [NSDraggingItem] = urls.enumerated().map { (i, u) in
            let it = NSDraggingItem(pasteboardWriter: u as NSURL)
            var img = NSWorkspace.shared.icon(forFile: u.path)
            let size = (try? u.resourceValues(forKeys: [.fileSizeKey]).fileSize) ?? Int.max
            if i < 4, size < 60_000_000, let src = CGImageSourceCreateWithURL(u as CFURL, nil),   // a small thumbnail for the first few (no full decodes on the main thread)
               let cg = CGImageSourceCreateThumbnailAtIndex(src, 0, [kCGImageSourceCreateThumbnailFromImageAlways: true, kCGImageSourceCreateThumbnailWithTransform: true,
                                                                     kCGImageSourceThumbnailMaxPixelSize: 128] as CFDictionary) {
                img = NSImage(cgImage: cg, size: NSSize(width: cg.width, height: cg.height))
            }
            let side: CGFloat = 72, k = min(side / max(img.size.width, 1), side / max(img.size.height, 1))
            let sz = NSSize(width: img.size.width * k, height: img.size.height * k)
            let off = CGFloat(min(i, 4)) * 6   // a little fan for several files
            it.setDraggingFrame(NSRect(x: pt.x - sz.width / 2 + off, y: pt.y - sz.height / 2 + off, width: sz.width, height: sz.height), contents: img)
            return it
        }
        var ev = NSApp.currentEvent
        if ev == nil || !(ev!.type == .leftMouseDragged || ev!.type == .leftMouseDown) {
            ev = NSEvent.mouseEvent(with: .leftMouseDragged, location: window.mouseLocationOutsideOfEventStream, modifierFlags: [], timestamp: ProcessInfo.processInfo.systemUptime,
                                    windowNumber: window.windowNumber, context: nil, eventNumber: 0, clickCount: 1, pressure: 1)
        }
        guard let event = ev else { return }
        web.beginDraggingSession(with: items, event: event, source: self)
    }

    func draggingSession(_ s: NSDraggingSession, sourceOperationMaskFor c: NSDraggingContext) -> NSDragOperation { .copy }

    func share(_ rel: String) {
        guard let u = resolve(rel) else { return }
        let r = NSRect(x: web.bounds.maxX - 60, y: 44, width: 1, height: 1)   // near the top-right corner
        NSSharingServicePicker(items: [u]).show(relativeTo: r, of: web, preferredEdge: .maxY)
    }

    // MARK: export: save copies to a folder you pick, or share several files (Messages, Mail, AirDrop…)

    var lastSaved: [URL] = []

    /// {"paths": [...], "jpeg": bool} from the page → files inside the library
    func exportRequest(_ json: String) -> (urls: [URL], jpeg: Bool)? {
        guard let d = json.data(using: .utf8), let o = try? JSONSerialization.jsonObject(with: d) as? [String: Any],
              let rels = o["paths"] as? [String] else { return nil }
        let urls = rels.compactMap(resolve)
        return urls.isEmpty ? nil : (urls, (o["jpeg"] as? Bool) ?? false)
    }

    let imageExts: Set<String> = Set(((CGImageSourceCopyTypeIdentifiers() as? [String]) ?? []).flatMap {
        UTType($0)?.tags[.filenameExtension]?.map { $0.lowercased() } ?? [] })

    /// Copy (or convert to JPEG, keeping date, place and camera details) into a folder; never overwrites: "IMG_1 2.jpg".
    func exportFiles(_ urls: [URL], to dir: URL, jpeg: Bool) -> [URL] {
        let fm = FileManager.default
        var out: [URL] = []
        for u in urls {
            let isPhoto = imageExts.contains(u.pathExtension.lowercased())   // any type macOS decodes (RAW, PSD, JXL …)
            let convert = jpeg && isPhoto && !["jpg", "jpeg"].contains(u.pathExtension.lowercased())
            let stem = u.deletingPathExtension().lastPathComponent, ext = convert ? "jpg" : u.pathExtension
            var dst = dir.appendingPathComponent(stem).appendingPathExtension(ext), k = 2
            while fm.fileExists(atPath: dst.path) { dst = dir.appendingPathComponent("\(stem) \(k)").appendingPathExtension(ext); k += 1 }
            if convert, let src = CGImageSourceCreateWithURL(u as CFURL, nil),
               let dest = CGImageDestinationCreateWithURL(dst as CFURL, "public.jpeg" as CFString, 1, nil) {
                CGImageDestinationAddImageFromSource(dest, src, 0, [kCGImageDestinationLossyCompressionQuality: 0.92] as CFDictionary)
                if CGImageDestinationFinalize(dest) { out.append(dst); continue }
                try? fm.removeItem(at: dst)   // never leave a half-written .jpg behind
            }
            if convert { continue }   // conversion failed: do not copy the original's bytes under a .jpg name
            if (try? fm.copyItem(at: u, to: dst)) != nil { out.append(dst) }
        }
        return out
    }

    func saveCopies(_ json: String) {
        guard let (urls, jpeg) = exportRequest(json) else { return }
        let panel = NSOpenPanel()
        panel.canChooseDirectories = true; panel.canChooseFiles = false; panel.canCreateDirectories = true
        panel.prompt = "Save Here"; panel.message = "Choose where to save copies of \(urls.count) item\(urls.count == 1 ? "" : "s")"
        panel.beginSheetModal(for: window) { r in
            guard r == .OK, let dir = panel.url else { return }
            DispatchQueue.global(qos: .userInitiated).async {
                let saved = self.exportFiles(urls, to: dir, jpeg: jpeg)
                DispatchQueue.main.async {
                    self.lastSaved = saved
                    let msg = "Saved \(saved.count) of \(urls.count) to “\(dir.lastPathComponent)”"
                    let q = (try? JSONSerialization.data(withJSONObject: [msg], options: [])).flatMap { String(data: $0, encoding: .utf8) } ?? "[\"Saved\"]"   // a JSON string literal: safe for any folder name
                    self.web.evaluateJavaScript("toast(\(q)[0], 'Show in Finder', () => window.webkit.messageHandlers.app.postMessage('showsaved'))")
                }
            }
        }
    }

    func shareMany(_ json: String) {
        guard let (urls, jpeg) = exportRequest(json) else { return }
        var items = urls
        if jpeg {   // converted copies in a temporary folder (cleared each time)
            let tmp = FileManager.default.temporaryDirectory.appendingPathComponent("VisViewShare", isDirectory: true)
            try? FileManager.default.removeItem(at: tmp)
            try? FileManager.default.createDirectory(at: tmp, withIntermediateDirectories: true)
            items = exportFiles(urls, to: tmp, jpeg: true)
        }
        let r = NSRect(x: web.bounds.maxX - 60, y: 44, width: 1, height: 1)
        NSSharingServicePicker(items: items).show(relativeTo: r, of: web, preferredEdge: .maxY)
    }

    func quickLook(_ rel: String) {
        guard let u = resolve(rel) else { return }
        previewURL = u
        let panel = QLPreviewPanel.shared()!
        panel.dataSource = self; panel.delegate = self
        panel.reloadData()
        panel.makeKeyAndOrderFront(nil)
    }

    @objc override func acceptsPreviewPanelControl(_ p: QLPreviewPanel!) -> Bool { true }
    @objc override func beginPreviewPanelControl(_ p: QLPreviewPanel!) { p.dataSource = self; p.delegate = self }
    @objc override func endPreviewPanelControl(_ p: QLPreviewPanel!) { p.dataSource = nil; p.delegate = nil }
    func numberOfPreviewItems(in p: QLPreviewPanel!) -> Int { previewURL == nil ? 0 : 1 }
    func previewPanel(_ p: QLPreviewPanel!, previewItemAt i: Int) -> QLPreviewItem! { previewURL as NSURL? }

    // MARK: recent folders

    func recents() -> [String] { defaults.stringArray(forKey: "recentLibraries") ?? [] }

    func addRecent(_ u: URL) {
        let p = u.standardizedFileURL.path
        defaults.set(Array(([p] + recents().filter { $0 != p }).prefix(8)), forKey: "recentLibraries")
        rebuildRecent()
    }

    func rebuildRecent() {
        recentMenu.removeAllItems()
        recentMenu.autoenablesItems = false
        for p in recents() {
            let i = NSMenuItem(title: (p as NSString).lastPathComponent.isEmpty ? p : (p as NSString).lastPathComponent, action: #selector(openRecent(_:)), keyEquivalent: "")
            i.target = self; i.representedObject = p; i.toolTip = p
            i.isEnabled = FileManager.default.fileExists(atPath: p) && missingVolume(p) == nil   // folders on unplugged drives are greyed out
            recentMenu.addItem(i)
        }
        recentMenu.addItem(.separator())
        let c = NSMenuItem(title: "Clear Menu", action: #selector(clearRecent(_:)), keyEquivalent: "")
        c.target = self; c.isEnabled = !recents().isEmpty
        recentMenu.addItem(c)
    }

    @objc func openRecent(_ s: NSMenuItem) {
        guard let p = s.representedObject as? String else { return }
        defaults.set(p, forKey: bundleKey)
        open(library: URL(fileURLWithPath: p, isDirectory: true))
    }

    @objc func clearRecent(_ s: Any?) { defaults.removeObject(forKey: "recentLibraries"); rebuildRecent() }

    // MARK: watch for new photos

    func startWatching() {
        stopWatching()
        watchVolumes()
        guard flag("watchFolder", true), let lib = library, FileManager.default.fileExists(atPath: lib.path) else { return }
        var ctx = FSEventStreamContext(version: 0, info: Unmanaged.passUnretained(self).toOpaque(), retain: nil, release: nil, copyDescription: nil)
        let cb: FSEventStreamCallback = { _, info, n, paths, _, _ in
            let me = Unmanaged<AppDelegate>.fromOpaque(info!).takeUnretainedValue()
            let list = Unmanaged<CFArray>.fromOpaque(paths).takeUnretainedValue() as? [String] ?? []
            me.libraryChanged(list)
        }
        guard let st = FSEventStreamCreate(nil, cb, &ctx, [lib.path] as CFArray, FSEventStreamEventId(kFSEventStreamEventIdSinceNow), 2.0,
                                           FSEventStreamCreateFlags(kFSEventStreamCreateFlagUseCFTypes | kFSEventStreamCreateFlagFileEvents | kFSEventStreamCreateFlagWatchRoot)) else { return }
        FSEventStreamSetDispatchQueue(st, .main)
        FSEventStreamStart(st)
        fsStream = st
    }

    func stopWatching() {
        watchTimer?.invalidate(); watchTimer = nil; watchFirst = nil
        if let st = fsStream { FSEventStreamStop(st); FSEventStreamInvalidate(st); FSEventStreamRelease(st); fsStream = nil }
    }

    /// The drive with the photos was unplugged and plugged back in: the old watch went with it. Watch again and look for
    /// whatever was added while it was away. (Set up once; stays for the life of the app.)
    func watchVolumes() {
        guard volumeObservers.isEmpty else { return }
        let nc = NSWorkspace.shared.notificationCenter
        volumeObservers.append(nc.addObserver(forName: NSWorkspace.didMountNotification, object: nil, queue: .main) { [weak self] _ in
            guard let self = self, let lib = self.library, self.fsStream == nil, FileManager.default.fileExists(atPath: lib.path) else { return }
            self.startWatching()
            self.scanSoon(after: 3)
        })
        volumeObservers.append(nc.addObserver(forName: NSWorkspace.didUnmountNotification, object: nil, queue: .main) { [weak self] _ in
            guard let self = self, let lib = self.library, !FileManager.default.fileExists(atPath: lib.path) else { return }
            self.stopWatching()
        })
    }

    /// ask the viewer to look for new photos. queue: if a scan is already running, it runs one more after it.
    func watchScan() {
        watchTimer?.invalidate(); watchTimer = nil; watchFirst = nil
        guard let base = serverURL, let url = URL(string: "api/scan", relativeTo: base) else { return }
        var r = URLRequest(url: url)
        r.httpMethod = "POST"
        r.setValue("application/json", forHTTPHeaderField: "Content-Type")
        r.httpBody = #"{"mode":"all","queue":true}"#.data(using: .utf8)
        URLSession.shared.dataTask(with: r) { [weak self] _, _, _ in
            DispatchQueue.main.async { self?.web.evaluateJavaScript("window.pollStatus && pollStatus()") }   // show the scan pill now
        }.resume()
    }

    func scanSoon(after secs: Double) {
        watchTimer?.invalidate()
        watchTimer = Timer.scheduledTimer(withTimeInterval: secs, repeats: false) { [weak self] _ in self?.watchScan() }
    }

    /// real changes (not our own index folder, not hidden files) restart a 5 s quiet timer, then a scan; a long import
    /// (files still arriving) gets a scan every minute so its photos show up as it goes
    func libraryChanged(_ paths: [String]) {
        let base = library?.standardizedFileURL.path ?? ""
        let relevant = paths.contains { p in
            if p.contains("/_FaceGroups/") || p.hasSuffix("/_FaceGroups") { return false }
            let rel = p.hasPrefix(base) ? String(p.dropFirst(base.count)) : p
            return !rel.split(separator: "/").contains { $0.hasPrefix(".") }
        }
        guard relevant else { return }
        if let lib = library, !FileManager.default.fileExists(atPath: lib.path) { stopWatching(); return }   // the drive went away
        let first = watchFirst ?? Date()
        watchFirst = first
        if Date().timeIntervalSince(first) > 60 { watchScan() } else { scanSoon(after: 5) }
    }

    @objc func toggleWatch(_ s: Any?) {
        defaults.set(!flag("watchFolder", true), forKey: "watchFolder")
        startWatching()
    }

    // MARK: menu bar mode

    @objc func toggleMenuBar(_ s: Any?) {
        let on = !flag("menuBarMode", false)
        defaults.set(on, forKey: "menuBarMode"); setMenuBar(on)
    }

    func setMenuBar(_ on: Bool) {
        if !on {
            if let s = statusItem { NSStatusBar.system.removeStatusItem(s) }
            statusItem = nil; return
        }
        guard statusItem == nil else { return }
        let si = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        si.button?.image = NSImage(systemSymbolName: "photo.on.rectangle", accessibilityDescription: appName)
        let m = NSMenu()
        func add(_ t: String, _ a: Selector) { let i = NSMenuItem(title: t, action: a, keyEquivalent: ""); i.target = self; m.addItem(i) }
        add("Open \(appName)", #selector(showWindow(_:)))
        add("Search…", #selector(menuSearch(_:)))
        add("On This Day", #selector(menuOnThisDay(_:)))
        add("Scan for New Photos", #selector(scanNow(_:)))
        m.addItem(.separator())
        add("Hide Menu Bar Icon", #selector(toggleMenuBar(_:)))
        let q = NSMenuItem(title: "Quit", action: #selector(NSApplication.terminate(_:)), keyEquivalent: ""); q.target = NSApp; m.addItem(q)
        si.menu = m
        statusItem = si
    }

    @objc func menuSearch(_ s: Any?) { showWindow(nil); search(nil) }
    @objc func menuOnThisDay(_ s: Any?) { showWindow(nil); web.evaluateJavaScript("location.hash='#/photos'") }

    // MARK: "On this day" notification

    @objc func toggleMemories(_ s: Any?) { defaults.set(!flag("memoryNotify", true), forKey: "memoryNotify") }

    /// once a day, shortly after the viewer is up: ask the server for today's memories and mention them
    func checkMemories() {
        guard flag("memoryNotify", true), let base = serverURL else { return }
        let f = DateFormatter(); f.dateFormat = "yyyy-MM-dd"; f.locale = Locale(identifier: "en_US_POSIX")
        let today = f.string(from: Date())
        guard defaults.string(forKey: "lastMemoryNotify") != today,
              let url = URL(string: "api/memories", relativeTo: base) else { return }
        URLSession.shared.dataTask(with: url) { data, _, _ in
            guard let data = data, let arr = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]],
                  let m = arr.first, let ago = m["ago"] as? Int, let n = m["n"] as? Int,
                  let t0 = m["t0"] as? Double, let t1 = m["t1"] as? Double else { return }
            let center = UNUserNotificationCenter.current()
            center.requestAuthorization(options: [.alert]) { granted, _ in
                guard granted else { return }
                DispatchQueue.main.async { self.defaults.set(today, forKey: "lastMemoryNotify") }
                let title = "\(ago) year\(ago == 1 ? "" : "s") ago"
                let c = UNMutableNotificationContent()
                c.title = "On this day"
                c.body = "\(title): \(n) photo\(n == 1 ? "" : "s")"
                let enc = title.addingPercentEncoding(withAllowedCharacters: .alphanumerics) ?? ""
                c.userInfo = ["hash": "#/photos-of?after=\(Int(t0.rounded(.down)))&before=\(Int(t1.rounded(.up)) + 1)&asc=1&title=\(enc)"]
                center.add(UNNotificationRequest(identifier: "memories-" + today, content: c, trigger: nil))
            }
        }.resume()
    }

    /// a Mac notification asked for by the page: {"id","title","body","hash"} (e.g. photos hidden for review)
    func notify(_ json: String) {
        guard let d = json.data(using: .utf8), let j = try? JSONSerialization.jsonObject(with: d) as? [String: String],
              let title = j["title"], let text = j["body"] else { return }
        let center = UNUserNotificationCenter.current()
        center.requestAuthorization(options: [.alert, .sound]) { granted, _ in
            guard granted else { return }
            let c = UNMutableNotificationContent()
            c.title = title; c.body = text
            if let h = j["hash"], h.hasPrefix("#/") { c.userInfo = ["hash": h] }
            center.add(UNNotificationRequest(identifier: j["id"] ?? UUID().uuidString, content: c, trigger: nil))
        }
    }

    func userNotificationCenter(_ c: UNUserNotificationCenter, didReceive r: UNNotificationResponse, withCompletionHandler done: @escaping () -> Void) {
        if let h = r.notification.request.content.userInfo["hash"] as? String, h.hasPrefix("#/") {
            DispatchQueue.main.async { self.showWindow(nil); self.web.evaluateJavaScript("location.hash='\(h)'") }
        }
        done()
    }

    func userNotificationCenter(_ c: UNUserNotificationCenter, willPresent n: UNNotification, withCompletionHandler done: @escaping (UNNotificationPresentationOptions) -> Void) { done([.banner]) }

    func validateMenuItem(_ i: NSMenuItem) -> Bool {
        switch i.action {
        case #selector(toggleWatch(_:)): i.state = flag("watchFolder", true) ? .on : .off
        case #selector(toggleMenuBar(_:)) where i.menu !== statusItem?.menu: i.state = flag("menuBarMode", false) ? .on : .off
        case #selector(toggleMemories(_:)): i.state = flag("memoryNotify", true) ? .on : .off
        default: break
        }
        return true
    }

    // MARK: menus

    @objc func openInBrowser(_ s: Any?) { if let u = serverURL { NSWorkspace.shared.open(u) } }
    @objc func revealLibrary(_ s: Any?) { if let l = library { NSWorkspace.shared.open(l) } }
    @objc func reloadPage(_ s: Any?) { if let u = serverURL { web.load(URLRequest(url: web.url?.host == "127.0.0.1" ? web.url! : u)) } }
    @objc func goTo(_ s: NSMenuItem) { web.evaluateJavaScript("location.hash = '\(s.representedObject as? String ?? "#/photos")'") }
    @objc func search(_ s: Any?) { web.evaluateJavaScript("document.getElementById('search').focus()") }
    @objc func scanNow(_ s: Any?) { web.evaluateJavaScript("startScan('all')") }
    @objc func zoomIn(_ s: Any?) { gridOrPage(1) { self.web.pageZoom = min(2, self.web.pageZoom + 0.1) } }
    @objc func zoomOut(_ s: Any?) { gridOrPage(-1) { self.web.pageZoom = max(0.5, self.web.pageZoom - 0.1) } }
    @objc func zoomReset(_ s: Any?) { web.pageZoom = 1; web.evaluateJavaScript("window.gridZoom && gridZoom(0)") }
    /// ⌘+ / ⌘− make the photos in the grid bigger or smaller (like pinching); with a photo open they zoom the page
    func gridOrPage(_ dir: Int, page: @escaping () -> Void) {
        web.evaluateJavaScript("window.gridZoom ? gridZoom(\(dir)) : false") { r, _ in if (r as? Bool) != true { page() } }
    }

    /// File › Open Recent
    func recentItem() -> NSMenuItem {
        rebuildRecent()
        let i = NSMenuItem(title: "Open Recent", action: nil, keyEquivalent: ""); i.submenu = recentMenu
        return i
    }

    func buildMenu() {
        let main = NSMenu()
        func item(_ t: String, _ a: Selector?, _ k: String = "", _ mods: NSEvent.ModifierFlags = .command, target: AnyObject? = nil) -> NSMenuItem {
            let i = NSMenuItem(title: t, action: a, keyEquivalent: k); i.keyEquivalentModifierMask = mods
            if let t = target { i.target = t } else if let a = a, responds(to: a) { i.target = self }
            return i
        }
        func sub(_ title: String, _ items: [NSMenuItem]) {
            let m = NSMenu(title: title); items.forEach { m.addItem($0) }
            let top = NSMenuItem(title: title, action: nil, keyEquivalent: ""); top.submenu = m; main.addItem(top)
        }
        sub(appName, [
            item("About \(appName)", #selector(NSApplication.orderFrontStandardAboutPanel(_:)), target: NSApp),
            .separator(),
            item("Hide \(appName)", #selector(NSApplication.hide(_:)), "h", target: NSApp),
            item("Hide Others", #selector(NSApplication.hideOtherApplications(_:)), "h", [.command, .option], target: NSApp),
            item("Show All", #selector(NSApplication.unhideAllApplications(_:)), target: NSApp),
            .separator(),
            item("Quit \(appName)", #selector(NSApplication.terminate(_:)), "q", target: NSApp),
        ])
        sub("File", [
            item("Choose Photos Folder…", #selector(chooseFolder(_:)), "o"),
            recentItem(),
            item("Show Photos Folder in Finder", #selector(revealLibrary(_:)), "r", [.command, .shift]),
            .separator(),
            item("Scan for New Photos", #selector(scanNow(_:)), "s", [.command, .shift]),
            item("Open in Browser", #selector(openInBrowser(_:)), "b", [.command, .shift]),
            .separator(),
            item("Close Window", #selector(NSWindow.performClose(_:)), "w"),
        ])
        sub("Edit", [
            item("Undo", Selector(("undo:")), "z"), item("Redo", Selector(("redo:")), "z", [.command, .shift]), .separator(),
            item("Cut", #selector(NSText.cut(_:)), "x"), item("Copy", #selector(NSText.copy(_:)), "c"),
            item("Paste", #selector(NSText.paste(_:)), "v"), item("Select All", #selector(NSText.selectAll(_:)), "a"),
            .separator(), item("Search Photos", #selector(search(_:)), "f"),
        ])
        let places: [(String, String, String)] = [("Photos", "#/photos", "1"), ("Explore", "#/explore", "2"), ("People", "#/people", "3"),
                                                   ("Places", "#/places", "4"), ("Videos", "#/videos", "5"), ("Albums", "#/albums", "6"),
                                                   ("Favorites", "#/favorites", "7"), ("Folders", "#/folders", "8")]
        sub("View", places.map { p in let i = item(p.0, #selector(goTo(_:)), p.2); i.representedObject = p.1; return i } + [
            .separator(),
            item("Watch for New Photos", #selector(toggleWatch(_:))),
            item("Show in Menu Bar", #selector(toggleMenuBar(_:))),
            item("Daily Memories Notification", #selector(toggleMemories(_:))),
            .separator(),
            item("Reload", #selector(reloadPage(_:)), "r"),
            item("Zoom In", #selector(zoomIn(_:)), "+"), item("Zoom Out", #selector(zoomOut(_:)), "-"), item("Actual Size", #selector(zoomReset(_:)), "0"),
            .separator(),
            item("Enter Full Screen", #selector(NSWindow.toggleFullScreen(_:)), "f", [.command, .control]),
        ])
        sub("Window", [
            item("Minimize", #selector(NSWindow.performMiniaturize(_:)), "m"),
            item("Zoom", #selector(NSWindow.performZoom(_:))),
        ])
        NSApp.mainMenu = main
    }
}

@main enum VisViewMain {
    static func main() {
        let app = NSApplication.shared
        let delegate = AppDelegate()
        app.delegate = delegate
        app.setActivationPolicy(.regular)
        app.run()
    }
}
