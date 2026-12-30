// AgentRoom for Mac — runs the AgentRoom service (127.0.0.1:8790 unless taken) as its own child process
// and shows its page. Running the service under the app (not launchd) is what lets macOS
// grant it, and the agents it starts, access to ~/Documents (projects live in
// ~/Documents/GitHub). The app also adds what a web page can't: a folder picker, Finder
// reveal, and opening Terminal for the one-time Claude / Antigravity logins.
// Closing the window keeps the service running; ⌘Q stops it.
// Native extras: a notification when an agent finishes while you're elsewhere, an unread count on
// the Dock icon, a menu-bar icon that shows who is working (its menu jumps to a project), the same
// project list on the Dock icon's right-click menu, and "open at login".
import Cocoa
import ServiceManagement
import UserNotifications
import WebKit

let home = FileManager.default.homeDirectoryForCurrentUser
let dataDir = URL(fileURLWithPath: ProcessInfo.processInfo.environment["AGENTROOM_DATA"]
    ?? home.appendingPathComponent("Library/Application Support/AgentRoom").path)
let portFile = dataDir.appendingPathComponent("port")
/// Service port: AGENTROOM_PORT, else the number saved in <data>/port, else 8790.
/// The preview server always takes the next port up.
var servicePort: Int = {
    if let e = ProcessInfo.processInfo.environment["AGENTROOM_PORT"], let n = Int(e) { return n }
    if let t = try? String(contentsOf: portFile, encoding: .utf8),
       let n = Int(t.trimmingCharacters(in: .whitespacesAndNewlines)), (1024...65534).contains(n) { return n }
    return 8790
}()
var baseURL: URL { URL(string: "http://127.0.0.1:\(servicePort)/")! }

/// True when nothing listens on 127.0.0.1:port and we can bind it ourselves.
func portIsFree(_ port: Int) -> Bool {
    func tryPort(_ call: (Int32, UnsafePointer<sockaddr>, socklen_t) -> Int32) -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0)
        if fd < 0 { return false }
        defer { close(fd) }
        // Our own port lingers for a while after a restart. Like the service, don't count that as taken.
        var yes: Int32 = 1
        setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &yes, socklen_t(MemoryLayout<Int32>.size))
        var addr = sockaddr_in()
        addr.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        addr.sin_family = sa_family_t(AF_INET)
        addr.sin_port = in_port_t(UInt16(port).bigEndian)
        addr.sin_addr.s_addr = inet_addr("127.0.0.1")
        return withUnsafePointer(to: &addr) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                call(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0
            }
        }
    }
    // With that option, binding also succeeds next to a program listening on every address, so ask first.
    return !tryPort { connect($0, $1, $2) } && tryPort { bind($0, $1, $2) }
}

/// If another program holds our port, move to the next free pair (service + preview) and remember it.
func ensureFreePort() {
    if portIsFree(servicePort) { return }
    var p = servicePort + 2
    while p < servicePort + 200 {
        if portIsFree(p) && portIsFree(p + 1) {
            servicePort = p
            try? FileManager.default.createDirectory(at: dataDir, withIntermediateDirectories: true)
            try? "\(p)\n".write(to: portFile, atomically: true, encoding: .utf8)
            return
        }
        p += 2
    }
}
let servicePath = "\(home.path)/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
let rootPath = Bundle.main.resourceURL!.appendingPathComponent("AgentRoom").path
// DMG builds always use the interpreter in the copied app, including Terminal logins.
#if BUNDLED_PYTHON
let servicePython = Bundle.main.resourceURL!.appendingPathComponent("Python/bin/python3").path
#else
let servicePython = "/usr/bin/python3"
#endif
let agentOrder = ["claude", "hermes", "gemini", "codex"]
let agentColors: [String: NSColor] = [
    "claude": NSColor(srgbRed: 0xD9 / 255.0, green: 0x77 / 255.0, blue: 0x57 / 255.0, alpha: 1),
    "hermes": NSColor(srgbRed: 0x7C / 255.0, green: 0x5C / 255.0, blue: 0xFF / 255.0, alpha: 1),
    "codex": NSColor(srgbRed: 0x71 / 255.0, green: 0xC9 / 255.0, blue: 0xB2 / 255.0, alpha: 1),
    "gemini": NSColor(srgbRed: 0x1A / 255.0, green: 0x73 / 255.0, blue: 0xE8 / 255.0, alpha: 1),
]

final class AppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKNavigationDelegate, WKUIDelegate,
                         UNUserNotificationCenterDelegate, NSMenuDelegate {
    var window: NSWindow!
    let roomMinSize = NSSize(width: 560, height: 420)
    var frameBeforeSetup: NSRect?
    var lastPress: NSEvent?
    var web: WKWebView!
    var server: Process?
    var quitting = false
    var activity: NSObjectProtocol?   // keeps App Nap from throttling the service and the agents it runs
    var watchdog: Timer?
    // activity (polled from the service every 2 s)
    var poller: Timer?
    var pollInFlight = false
    var working: NSObjectProtocol?  // held while an agent works, so the Mac doesn't fall asleep halfway
    var token = ""
    var lastBoot = ""
    var lastSeq = 0
    var unseen = 0              // replies that came in while AgentRoom wasn't the front app
    var viewingPid: String?     // the project the page shows (the page tells us)
    var projectsSnapshot: [[String: Any]] = []
    var waitingSnapshot: [[String: Any]] = []  // questions only the person can answer
    var waitingTold: [String: Int] = [:]       // question id -> the last step told: 0 the question, 1 and 2 the reminders
    var waitingUnseen: Set<String> = []        // told while AgentRoom wasn't the front app, and still open
    var agentNames: [String: String] = ["claude": "Claude", "hermes": "Hermes", "gemini": "Antigravity", "codex": "Codex"]
    var statusItem: NSStatusItem?
    var pulse = false

    // Use the first preferred language, regardless of the Mac's region or secondary languages.
    private static let systemLanguage: String = {
        let locale = Locale.Language(identifier: Locale.preferredLanguages.first ?? "en")
        guard locale.languageCode?.identifier == "zh" else { return "en" }
        switch locale.script?.identifier {
        case "Hant": return "zh-TW"
        case "Hans": return "zh-CN"
        default: return "en"
        }
    }()
    private var language = UserDefaults.standard.string(forKey: "ar.lang") ?? AppDelegate.systemLanguage

    private func ui(_ traditional: String, _ english: String) -> String {
        if language == "en" { return english }
        if language == "zh-CN" {
            return traditional.applyingTransform(StringTransform("Traditional-Simplified"), reverse: false) ?? traditional
        }
        return traditional
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        activity = ProcessInfo.processInfo.beginActivity(
            options: [.userInitiatedAllowingIdleSystemSleep],
            reason: "AgentRoom runs agents in the background")
        buildMenu()
        let config = WKWebViewConfiguration()
        let uc = WKUserContentController()
        uc.add(self, name: "agentroom")
        uc.addUserScript(WKUserScript(
            source: "window.AGENTROOM_SYSTEM_LANGUAGE = '\(Self.systemLanguage)';",
            injectionTime: .atDocumentStart, forMainFrameOnly: true))
        config.userContentController = uc
        config.websiteDataStore = .default()
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.setValue(false, forKey: "drawsBackground")

        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1180, height: 800),
                          styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                          backing: .buffered, defer: false)
        // Dock and menu actions reopen this same window and its existing web view.
        window.isReleasedWhenClosed = false
        window.title = "AgentRoom"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.minSize = roomMinSize
        window.contentView = web
        NSEvent.addLocalMonitorForEvents(matching: .leftMouseDown) { [weak self] press in
            self?.lastPress = press
            return press
        }
        window.setFrameAutosaveName("AgentRoomMain")
        if !window.setFrameUsingName("AgentRoomMain") { window.center() }
        fitWindowToScreen()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        showMessage(ui("正在連線…", "Connecting…"))
        connect(attempt: 0)

        let nc = UNUserNotificationCenter.current()
        nc.delegate = self
        nc.requestAuthorization(options: [.alert, .sound, .badge]) { ok, err in
            NSLog("AgentRoom: notifications allowed=\(ok) \(err.map { "\($0)" } ?? "")")
        }
        setupStatusItem()
        startPoller()
    }

    /// Light or dark, as chosen in the page. nil follows the system.
    func applyLook(follow: Bool, dark: Bool) {
        window.appearance = follow ? nil : NSAppearance(named: dark ? .darkAqua : .aqua)
        window.backgroundColor = dark ? NSColor(srgbRed: 0.114, green: 0.102, blue: 0.145, alpha: 1)
            : NSColor(srgbRed: 0.949, green: 0.949, blue: 0.937, alpha: 1)
    }

    /// The first-launch guide is a small window of its own; afterwards the room gets its usual frame back.
    func setSetupWindow(_ small: Bool) {
        guard small != (frameBeforeSetup != nil), !window.styleMask.contains(.fullScreen) else { return }
        if small {
            frameBeforeSetup = window.frame
            window.setFrameAutosaveName("")  // the small size is not the room's size
            window.minSize = NSSize(width: 440, height: 560)
            let size = NSSize(width: 460, height: 620), old = window.frame
            window.setFrame(NSRect(x: old.midX - size.width / 2, y: old.midY - size.height / 2,
                                   width: size.width, height: size.height), display: true, animate: false)
        } else if let frame = frameBeforeSetup {
            frameBeforeSetup = nil
            window.minSize = roomMinSize
            window.setFrame(frame, display: true, animate: true)
            window.setFrameAutosaveName("AgentRoomMain")
        }
        fitWindowToScreen()
    }

    func fitWindowToScreen() {
        guard let window = window, !window.styleMask.contains(.fullScreen),
              let screen = window.screen ?? NSScreen.main else { return }
        let bounds = screen.visibleFrame
        var frame = window.frame
        frame.size.width = min(frame.width, bounds.width)
        frame.size.height = min(frame.height, bounds.height)
        frame.origin.x = min(max(frame.minX, bounds.minX), bounds.maxX - frame.width)
        frame.origin.y = min(max(frame.minY, bounds.minY), bounds.maxY - frame.height)
        if frame != window.frame { window.setFrame(frame, display: true) }
    }

    func applicationDidChangeScreenParameters(_ notification: Notification) {
        fitWindowToScreen()
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        web?.evaluateJavaScript("window.refreshClaudeOnReturn?.(); window.refreshHermes?.(); void 0")
        unseen = 0
        waitingUnseen = []
        updateBadge()
        if let pid = viewingPid { clearNotifications(pid: pid) }
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        let m = NSMenu()
        fillProjectItems(m)
        return m
    }

    // MARK: activity → notifications, Dock badge, menu-bar icon

    func readToken() -> String {
        let url = home.appendingPathComponent("Library/Application Support/AgentRoom/token")
        return ((try? String(contentsOf: url, encoding: .utf8)) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func startPoller() {
        let t = Timer(timeInterval: 2, repeats: true) { [weak self] _ in self?.poll() }
        t.tolerance = 0.5
        RunLoop.main.add(t, forMode: .common)
        poller = t
    }

    func poll() {
        if pollInFlight { return }
        if token.isEmpty { token = readToken() }
        if token.isEmpty { return }
        var comps = URLComponents(url: baseURL.appendingPathComponent("api/activity"), resolvingAgainstBaseURL: false)!
        comps.queryItems = [URLQueryItem(name: "since", value: String(lastSeq))]
        var req = URLRequest(url: comps.url!)
        req.timeoutInterval = 3
        req.setValue(token, forHTTPHeaderField: "X-AgentRoom-Token")
        pollInFlight = true
        URLSession.shared.dataTask(with: req) { data, resp, _ in
            DispatchQueue.main.async {
                self.pollInFlight = false
                let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
                if code == 401 { self.token = ""; return }  // token file changed: read it again next time
                guard code == 200, let data = data,
                      let j = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { self.stayAwake(false); return }
                self.apply(j)
            }
        }.resume()
    }

    func apply(_ j: [String: Any]) {
        projectsSnapshot = j["projects"] as? [[String: Any]] ?? []
        if let agents = j["agents"] as? [String: [String: Any]] {
            for (k, v) in agents { if let n = v["name"] as? String { agentNames[k] = n } }
        }
        let boot = j["boot"] as? String ?? ""
        let seq = (j["seq"] as? NSNumber)?.intValue ?? 0
        let firstLook = boot != lastBoot
        if firstLook {
            // first look, or the service restarted: start from now instead of replaying old replies
            lastBoot = boot
            lastSeq = seq
        } else {
            for e in j["events"] as? [[String: Any]] ?? [] {
                let s = (e["seq"] as? NSNumber)?.intValue ?? 0
                if s <= lastSeq { continue }
                lastSeq = s
                turnFinished(e)
            }
        }
        waitingSnapshot = j["waiting"] as? [[String: Any]] ?? []
        // Someone who keeps failing at the same thing is told once, and never counts as a question.
        followQuestions(waitingSnapshot + (j["stuck"] as? [[String: Any]] ?? []), quiet: firstLook)
        updateStatusIcon()
        stayAwake(projectsSnapshot.contains { $0["busy"] as? Bool ?? false })
    }

    /// Sleep cuts the connection to another computer and freezes agents on this one. The screen may still turn off,
    /// and closing the lid still sleeps. With no work left, or only a question waiting, the Mac sleeps as usual.
    func stayAwake(_ busy: Bool) {
        if busy, working == nil {
            working = ProcessInfo.processInfo.beginActivity(options: [.userInitiated], reason: "AgentRoom: an agent is working")
        } else if !busy, let held = working {
            ProcessInfo.processInfo.endActivity(held)
            working = nil
        }
    }

    func userIsWatching(_ pid: String) -> Bool {
        NSApp.isActive && window.isVisible && window.isKeyWindow && !window.isMiniaturized && viewingPid == pid
    }

    /// Say each open question once, and again when the service says a reminder is due. An answer, from here or
    /// from a phone, takes its notification away.
    func followQuestions(_ list: [[String: Any]], quiet: Bool) {
        var now: [String: Int] = [:]
        for w in list {
            guard let id = w["id"] as? String else { continue }
            let step = (w["step"] as? NSNumber)?.intValue ?? 0
            now[id] = step
            let told = waitingTold[id] ?? (w["said"] as? Bool ?? false ? 0 : -1)
            if !quiet && step > told { askPerson(id, w, again: step > 0) }
        }
        let answered = waitingTold.keys.filter { now[$0] == nil }
        if !answered.isEmpty {
            UNUserNotificationCenter.current().removeDeliveredNotifications(withIdentifiers: answered.map { "agentroom-waiting-" + $0 })
        }
        waitingTold = now
        let open = waitingUnseen.filter { now[$0] != nil }
        if open != waitingUnseen {
            waitingUnseen = open
            updateBadge()
        }
    }

    func askPerson(_ id: String, _ w: [String: Any], again: Bool) {
        let pid = w["pid"] as? String ?? ""
        if userIsWatching(pid) { return }
        let c = UNMutableNotificationContent()
        let name = w["name"] as? String ?? ""
        c.title = w["kind"] as? String == "stuck" ? ui("\(name) 好像卡住了", "\(name) may be stuck") : again ? ui("\(name) 還在等你", "\(name) is still waiting for you") : ui("\(name) 在等你決定", "\(name) needs your answer")
        c.subtitle = w["project"] as? String ?? ""
        c.body = question(w["kind"] as? String ?? "", w["target"] as? String ?? "")
        c.sound = .default
        c.threadIdentifier = pid
        c.userInfo = ["pid": pid]
        // The same id: a reminder replaces the question it repeats.
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: "agentroom-waiting-" + id, content: c, trigger: nil)) { err in
            if let err = err { NSLog("AgentRoom: notification failed: \(err)") }
        }
        if !NSApp.isActive && w["kind"] as? String != "stuck" {
            waitingUnseen.insert(id)
            updateBadge()
        }
    }

    /// What it asks for. Commands stay on the card: a notification can show on a locked screen.
    func question(_ kind: String, _ target: String) -> String {
        let file = target.contains("/") ? " " + (target as NSString).lastPathComponent : ""
        switch kind {
        case "write", "edit", "file_change": return ui("想改檔案", "It wants to change a file") + file
        case "read": return ui("想讀取檔案", "It wants to read a file") + file
        case "bash", "hermes": return ui("想執行一個指令", "It wants to run a command")
        case "network": return ui("想連上網路", "It wants to use the network")
        case "worktree", "direct", "legacy_handoff": return ui("準備好了，等你同意就開始", "It is ready to start once you agree")
        case "stuck": return ui("同樣的問題一直出現，可以換人接手或先停下來", "The same problem keeps coming back. You can hand it over or stop it")
        case "team": return ui("團隊停下來等你決定", "The team stopped for your decision")
        default: return ui("有一件事要你決定", "Something needs your answer")
        }
    }

    func turnFinished(_ e: [String: Any]) {
        let pid = e["pid"] as? String ?? ""
        if userIsWatching(pid) { return }
        let agent = e["agent"] as? String ?? ""
        let name = agentNames[agent] ?? agent
        let c = UNMutableNotificationContent()
        let status = (e["stopped"] as? Bool ?? false) ? ui("已中止", "stopped")
            : (e["error"] as? Bool ?? false) ? ui("出錯了", "encountered an error") : ui("回覆了", "replied")
        c.title = name + " " + status
        c.subtitle = e["project"] as? String ?? ""
        c.body = e["text"] as? String ?? ""
        c.sound = .default
        c.threadIdentifier = pid
        c.userInfo = ["pid": pid]
        let id = "agentroom-\(lastBoot)-\((e["seq"] as? NSNumber)?.intValue ?? 0)"
        UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: id, content: c, trigger: nil)) { err in
            if let err = err { NSLog("AgentRoom: notification failed: \(err)") }
        }
        if !NSApp.isActive {
            unseen += 1
            updateBadge()
        }
    }

    func updateBadge() {
        let count = unseen + waitingUnseen.count
        NSApp.dockTile.badgeLabel = count > 0 ? String(count) : nil
    }

    func clearNotifications(pid: String) {
        let nc = UNUserNotificationCenter.current()
        nc.getDeliveredNotifications { list in
            let ids = list.filter { ($0.request.content.userInfo["pid"] as? String) == pid }.map { $0.request.identifier }
            if !ids.isEmpty { nc.removeDeliveredNotifications(withIdentifiers: ids) }
        }
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, willPresent notification: UNNotification,
                                withCompletionHandler completionHandler: @escaping (UNNotificationPresentationOptions) -> Void) {
        completionHandler([.banner, .sound])  // we only post when you're not looking at that project
    }

    func userNotificationCenter(_ center: UNUserNotificationCenter, didReceive response: UNNotificationResponse,
                                withCompletionHandler completionHandler: @escaping () -> Void) {
        let pid = response.notification.request.content.userInfo["pid"] as? String
        DispatchQueue.main.async { self.showWindow(pid: pid) }
        completionHandler()
    }

    func showWindow(pid: String?) {
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        if let pid = pid, pid.range(of: "^[a-f0-9]{6,40}$", options: .regularExpression) != nil {
            web.evaluateJavaScript("window.nativeOpenProject && window.nativeOpenProject('\(pid)')")
        }
    }

    // menu-bar icon: a dot per agent; the one(s) working are lit and blink, the rest fade

    func setupStatusItem() {
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        statusItem = item
        updateStatusIcon()
    }

    func updateStatusIcon() {
        let running = Set(projectsSnapshot.flatMap { $0["running_agents"] as? [String] ?? [] })
        pulse.toggle()
        let lit = pulse
        let img = NSImage(size: NSSize(width: CGFloat(agentOrder.count * 7 + 3), height: 16), flipped: false) { rect in
            for (i, a) in agentOrder.enumerated() {
                let on = running.contains(a)
                let d: CGFloat = on ? 6.5 : 5.5
                let cx = 5 + CGFloat(i) * 7
                let alpha: CGFloat = running.isEmpty ? 0.9 : (on ? (lit ? 1 : 0.45) : 0.22)
                (agentColors[a] ?? .gray).withAlphaComponent(alpha).setFill()
                NSBezierPath(ovalIn: NSRect(x: cx - d / 2, y: (rect.height - d) / 2, width: d, height: d)).fill()
            }
            return true
        }
        statusItem?.button?.image = img
        let who = agentOrder.filter { running.contains($0) }.map { agentNames[$0] ?? $0 }
        let asking = waitingSnapshot.compactMap { $0["name"] as? String }
        statusItem?.button?.toolTip = !asking.isEmpty ? "AgentRoom · \(asking.joined(separator: ui("、", ", "))) \(ui("在等你", "waiting for you"))"
            : who.isEmpty ? "AgentRoom" : "AgentRoom · \(who.joined(separator: ui("、", ", "))) \(ui("工作中", "working"))"
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        fillProjectItems(menu)
        menu.addItem(.separator())
        let open = menu.addItem(withTitle: ui("打開 AgentRoom", "Open AgentRoom"), action: #selector(openMain), keyEquivalent: "")
        open.target = self
        let login = menu.addItem(withTitle: ui("登入時自動開啟", "Open at Login"), action: #selector(toggleLogin), keyEquivalent: "")
        login.target = self
        login.state = SMAppService.mainApp.status == .enabled ? .on : .off
        menu.addItem(.separator())
        menu.addItem(withTitle: ui("結束 AgentRoom", "Quit AgentRoom"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "")
    }

    func fillProjectItems(_ menu: NSMenu) {
        if projectsSnapshot.isEmpty {
            menu.addItem(withTitle: ui("還沒有專案", "No projects yet"), action: nil, keyEquivalent: "").isEnabled = false
            return
        }
        for p in projectsSnapshot.prefix(12) {
            var title = p["name"] as? String ?? ""
            let running = p["running"] as? String
            let asking = waitingSnapshot.filter { $0["pid"] as? String == p["id"] as? String }.compactMap { $0["name"] as? String }
            if !asking.isEmpty {
                title += "　\(asking.joined(separator: ui("、", ", "))) \(ui("在等你", "waiting for you"))"
            } else if let a = running {
                let names = (p["running_agents"] as? [String] ?? [a]).map { agentNames[$0] ?? $0 }
                title += "　\(names.joined(separator: ui("、", ", "))) \(ui("工作中", "working"))"
                if let started = (p["started"] as? NSNumber)?.doubleValue {
                    let secs = Int(Date().timeIntervalSince1970 - started / 1000)
                    title += secs < 60 ? " \(secs) \(ui("秒", "s"))" : " \(secs / 60) \(ui("分", "min"))"
                }
            }
            let item = NSMenuItem(title: title, action: #selector(openProjectItem(_:)), keyEquivalent: "")
            item.target = self
            item.representedObject = p["id"] as? String
            item.image = dotImage(running.flatMap { agentColors[$0] } ?? NSColor.tertiaryLabelColor)
            menu.addItem(item)
        }
    }

    func dotImage(_ color: NSColor) -> NSImage {
        NSImage(size: NSSize(width: 10, height: 10), flipped: false) { rect in
            color.setFill()
            NSBezierPath(ovalIn: rect.insetBy(dx: 2, dy: 2)).fill()
            return true
        }
    }

    @objc func openMain() { showWindow(pid: nil) }

    @objc func openProjectItem(_ sender: NSMenuItem) { showWindow(pid: sender.representedObject as? String) }

    @objc func toggleLogin() {
        do {
            if SMAppService.mainApp.status == .enabled {
                try SMAppService.mainApp.unregister()
            } else {
                try SMAppService.mainApp.register()
            }
        } catch {
            let a = NSAlert()
            a.messageText = ui("沒辦法設定「登入時自動開啟」", "Couldn’t change Open at Login")
            a.informativeText = error.localizedDescription + "\n" + ui("也可以到「系統設定 → 一般 → 登入項目」手動加入 AgentRoom。",
                "You can add AgentRoom in System Settings → General → Login Items.")
            a.runModal()
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { false }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        if !flag { window.makeKeyAndOrderFront(nil) }
        return true
    }

    func applicationWillTerminate(_ notification: Notification) {
        quitting = true
        if let s = server, s.isRunning {
            s.terminate()  // the service stops any agent that is still working
            let deadline = Date().addingTimeInterval(4)
            while s.isRunning && Date() < deadline { usleep(100_000) }
        }
    }

    // MARK: service

    func connect(attempt: Int) {
        var req = URLRequest(url: baseURL.appendingPathComponent("api/health"))
        req.timeoutInterval = 2
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            DispatchQueue.main.async {
                if (resp as? HTTPURLResponse)?.statusCode == 200 {
                    self.web.load(URLRequest(url: baseURL))
                    self.startWatchdog()
                    return
                }
                if attempt == 0 { self.startServer() }
                if attempt == 6 {
                    self.showMessage(self.ui("正在啟動…<br>如果 macOS 問「AgentRoom 想取用文件檔案夾」，請按「允許」。", "Starting…<br>If macOS asks for access to Documents, click Allow."))
                }
                if attempt < 120 {
                    DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.connect(attempt: attempt + 1) }
                } else {
                    self.showMessage(self.ui("AgentRoom 服務沒有啟動。<br>看紀錄：<code>~/Library/Logs/AgentRoom/service.log</code><br>按 ⌘R 重試", "AgentRoom couldn’t start.<br>See <code>~/Library/Logs/AgentRoom/service.log</code><br>Press ⌘R to try again."))
                }
            }
        }.resume()
    }

    /// Every 10 s: if the service is gone, start it again (the page reconnects by itself).
    func startWatchdog() {
        guard watchdog == nil else { return }
        let t = Timer(timeInterval: 10, repeats: true) { [weak self] _ in
            guard let self = self, !self.quitting else { return }
            if let s = self.server, s.isRunning { return }
            var req = URLRequest(url: baseURL.appendingPathComponent("api/health"))
            req.timeoutInterval = 2
            URLSession.shared.dataTask(with: req) { _, resp, _ in
                if (resp as? HTTPURLResponse)?.statusCode != 200 {
                    DispatchQueue.main.async { self.startServer() }
                }
            }.resume()
        }
        t.tolerance = 1
        RunLoop.main.add(t, forMode: .common)
        watchdog = t
    }

    func startServer() {
        if quitting { return }
        if let s = server, s.isRunning { return }
        let script = rootPath + "/server/agentroom.py"
        let logDir = home.appendingPathComponent("Library/Logs/AgentRoom")
        try? FileManager.default.createDirectory(at: logDir, withIntermediateDirectories: true)
        let logURL = logDir.appendingPathComponent("service.log")
        if !FileManager.default.fileExists(atPath: logURL.path) {
            FileManager.default.createFile(atPath: logURL.path, contents: nil)
        }
        let logHandle = try? FileHandle(forWritingTo: logURL)
        logHandle?.seekToEndOfFile()
        let stamp = DateFormatter.localizedString(from: Date(), dateStyle: .short, timeStyle: .medium)
        logHandle?.write("\(stamp) app: starting service\n".data(using: .utf8)!)

        ensureFreePort()
        logHandle?.write("\(stamp) app: service port \(servicePort)\n".data(using: .utf8)!)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: servicePython)
        p.arguments = ["-EsBu", script]
        var env = ProcessInfo.processInfo.environment
        // Helpers launched through sys.executable must find this same standard library.
        env.removeValue(forKey: "PYTHONHOME")
        env.removeValue(forKey: "PYTHONPATH")
        env["PATH"] = servicePath
        env["LANG"] = "en_US.UTF-8"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["AGENTROOM_PORT"] = String(servicePort)
        env["AGENTROOM_PREVIEW_PORT"] = String(servicePort + 1)
        p.environment = env
        p.currentDirectoryURL = home
        if let h = logHandle { p.standardOutput = h; p.standardError = h }
        p.terminationHandler = { [weak self] _ in
            // keep the service alive while the app runs (the watchdog is the backstop)
            DispatchQueue.global().asyncAfter(deadline: .now() + 3) {
                DispatchQueue.main.async { self?.startServer() }
            }
        }
        do { try p.run(); server = p } catch { NSLog("AgentRoom: cannot start service: \(error)") }
    }

    func showMessage(_ html: String) {
        let page = """
        <html><body style="font:15px -apple-system,'PingFang TC';color:#8a8a8e;display:flex;align-items:center;
        justify-content:center;height:100vh;margin:0;text-align:center;line-height:1.8">
        <div>\(html)</div></body></html>
        """
        web.loadHTMLString(page, baseURL: nil)
    }

    // MARK: bridge from the page

    func userContentController(_ ucc: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let action = body["action"] as? String else { return }
        switch action {
        case "pickFolder":
            let panel = NSOpenPanel()
            panel.canChooseDirectories = true
            panel.canChooseFiles = false
            panel.canCreateDirectories = true
            panel.allowsMultipleSelection = false
            panel.prompt = ui("選這個資料夾", "Choose this folder")
            panel.message = ui("夥伴會讀取和修改裡面的檔案", "Your agents can read and edit files in this folder.")
            panel.directoryURL = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Documents/GitHub")
            panel.beginSheetModal(for: window) { resp in
                guard resp == .OK, let url = panel.url else { return }
                let data = try? JSONSerialization.data(withJSONObject: [url.path])
                let arg = String(data: data ?? Data(), encoding: .utf8) ?? "[\"\"]"
                self.web.evaluateJavaScript("window.onNativeFolder(\(arg)[0])")
            }
        case "drag":
            if NSEvent.pressedMouseButtons & 1 == 1, let press = lastPress { window.performDrag(with: press) }
        case "look":
            applyLook(follow: body["follow"] as? Bool ?? true, dark: body["dark"] as? Bool ?? false)
        case "language":
            guard message.frameInfo.isMainFrame, let lang = body["lang"] as? String,
                  ["zh-TW", "zh-CN", "en"].contains(lang) else { return }
            // Mirror only manual choices. An automatic default must follow future system changes.
            if body["automatic"] as? Bool == true {
                UserDefaults.standard.removeObject(forKey: "ar.lang")
            } else {
                UserDefaults.standard.set(lang, forKey: "ar.lang")
            }
            guard lang != language else { return }
            language = lang
            buildMenu()
            updateStatusIcon()
        case "setupWindow":
            setSetupWindow(body["small"] as? Bool ?? false)
        case "viewing":
            viewingPid = body["pid"] as? String
            if let pid = viewingPid, NSApp.isActive { clearNotifications(pid: pid) }
        case "reveal":
            if let path = body["path"] as? String {
                NSWorkspace.shared.activateFileViewerSelecting([URL(fileURLWithPath: path)])
            }
        case "openLogin":
            // the sign-in page of a login running on the host: only the providers' own https pages
            let hosts = ["accounts.google.com", "claude.com", "claude.ai"]
            guard let raw = body["url"] as? String, let url = URL(string: raw), url.scheme == "https",
                  let host = url.host, hosts.contains(host) else { return }
            NSWorkspace.shared.open(url)
        case "openTerminal":
            let allowed = ["claude", "agy", "hermes", "codex"]
            guard let cmd = body["cmd"] as? String, allowed.contains(cmd) else { return }
            // log in on the host instead: ssh there with the user's own password (the AgentRoom key can't open a shell)
            let host = (body["host"] as? String) ?? ""
            let onHost = host.range(of: "^[A-Za-z0-9_][A-Za-z0-9._-]*@[A-Za-z0-9][A-Za-z0-9.:-]*$", options: .regularExpression) != nil
            guard host.isEmpty || onHost else { return }
            let file = FileManager.default.temporaryDirectory
                .appendingPathComponent("agentroom-login-\(onHost ? "host-" : "")\(cmd).command")
            let hint: String
            switch cmd {
            case "codex": hint = ui("請依 Codex 提示登入，完成後回到 AgentRoom 按「重新檢查」。", "Follow the Codex sign-in steps. Then return to AgentRoom and check agents again.")
            case "claude": hint = ui("請依 Claude 提示登入，完成後切回 AgentRoom。", "Follow the Claude sign-in steps, then return to AgentRoom.")
            default: hint = ui("照畫面提示登入，完成後可以關掉這個視窗。", "Follow the sign-in steps. You can close this window when done.")
            }
            // on the host, remote/host_login.sh walks through a login that the host's SSH sessions can read
            let which = cmd == "agy" ? "gemini" : cmd
            // The helper resolves the same CLI as the server, including the desktop app bundle.
            func quoted(_ value: String) -> String {
                "'" + value.replacingOccurrences(of: "'", with: "'\\''") + "'"
            }
            let python = quoted(servicePython) + " -EsB "
            let localLogin: String
            switch cmd {
            case "claude", "agy":
                let data = ProcessInfo.processInfo.environment["AGENTROOM_DATA"]
                    ?? home.appendingPathComponent("Library/Application Support/AgentRoom").path
                let helper = quoted(rootPath + "/server/agentroom.py")
                let action = cmd == "agy" ? "--login-antigravity" : "--login-claude"
                localLogin = "AGENTROOM_DATA=\(quoted(data)) PATH=\(quoted(servicePath)) \(python)\(helper) \(action)"
            case "codex":
                localLogin = python + quoted(rootPath + "/server/codex_cli.py")
            default: localLogin = cmd
            }
            let hostHint = ui("這是在主機上登入：先輸入主機的登入密碼（不是 AgentRoom 的）。",
                              "To sign in on the host, enter the password for your account on that computer.")
            let script = onHost
                ? "#!/bin/zsh -l\necho \(quoted(hostHint))\necho\nssh -t -- \(host) '~/.agentroom-remote/login.sh \(which)'\n"
                : "#!/bin/zsh -l\necho \(quoted(hint))\necho\ncd ~\n\(localLogin)\n"
            try? script.write(to: file, atomically: true, encoding: .utf8)
            try? FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: file.path)
            NSWorkspace.shared.open(file)
        default:
            break
        }
    }

    // MARK: links open in the browser, dialogs work

    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        // a file dropped outside the page's drop handling must not replace the page
        if let url = action.request.url, url.isFileURL {
            decisionHandler(.cancel)
            return
        }
        if let url = action.request.url, let host = url.host,
           action.navigationType == .linkActivated, !(host == "127.0.0.1" || host == "localhost") {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
            return
        }
        decisionHandler(.allow)
    }

    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for action: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = action.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        let lines = message.components(separatedBy: "\n")
        a.messageText = lines.first ?? message
        a.informativeText = lines.dropFirst().joined(separator: "\n")
        a.addButton(withTitle: ui("確定", "OK"))
        a.addButton(withTitle: ui("取消", "Cancel"))
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert()
        a.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.addButton(withTitle: ui("確定", "OK"))
        a.addButton(withTitle: ui("取消", "Cancel"))
        a.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    /// The page's 📎 button (<input type=file>): WKWebView shows nothing unless the app opens the panel.
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.prompt = ui("附加", "Attach")
        panel.message = ui("選要給 agent 看的圖片或檔案", "Choose images or files to share with the agent")
        panel.beginSheetModal(for: window) { resp in
            completionHandler(resp == .OK ? panel.urls : nil)
        }
    }

    func webViewWebContentProcessDidTerminate(_ webView: WKWebView) { webView.reload() }

    // MARK: menu (Edit menu is what makes ⌘C / ⌘V work inside the page)

    @objc func reloadPage() { connect(attempt: 0) }

    func buildMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: ui("關於 AgentRoom", "About AgentRoom"), action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: ui("隱藏 AgentRoom", "Hide AgentRoom"), action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: ui("結束 AgentRoom", "Quit AgentRoom"), action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: ui("編輯", "Edit"))
        edit.addItem(withTitle: ui("還原", "Undo"), action: Selector(("undo:")), keyEquivalent: "z")
        let redo = edit.addItem(withTitle: ui("重做", "Redo"), action: Selector(("redo:")), keyEquivalent: "z")
        redo.keyEquivalentModifierMask = [.command, .shift]
        edit.addItem(.separator())
        edit.addItem(withTitle: ui("剪下", "Cut"), action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: ui("拷貝", "Copy"), action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: ui("貼上", "Paste"), action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: ui("全選", "Select All"), action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let view = NSMenu(title: ui("顯示", "View"))
        let reload = view.addItem(withTitle: ui("重新載入", "Reload"), action: #selector(reloadPage), keyEquivalent: "r")
        reload.target = self
        view.addItem(withTitle: ui("進入全螢幕", "Enter Full Screen"), action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
            .keyEquivalentModifierMask = [.command, .control]
        viewItem.submenu = view
        main.addItem(viewItem)

        let winItem = NSMenuItem()
        let win = NSMenu(title: ui("視窗", "Window"))
        win.addItem(withTitle: ui("縮到最小", "Minimize"), action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        win.addItem(withTitle: ui("關閉", "Close"), action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        winItem.submenu = win
        main.addItem(winItem)
        NSApp.windowsMenu = win
        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
