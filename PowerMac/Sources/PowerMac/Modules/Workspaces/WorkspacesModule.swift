import AppKit
import ApplicationServices
import PowerMacCore
import SwiftUI

/// Saves the current set of running apps and their window frames, and later
/// relaunches the apps and puts their windows back.
@MainActor
final class WorkspacesModule: ObservableObject, PowerModule {
    let id = "workspaces"
    let name = "Workspaces"
    let symbol = "square.stack.3d.up"
    let summary = "Capture the apps you have open and where their windows are, then relaunch the whole setup in one click."
    let category = ModuleCategory.windows
    var permissions: [PermissionKind] { [.accessibility] }

    struct Config: Codable, Equatable {
        var captureHotkey: Hotkey? = nil
        var restoreMinimized = true
        var showHUD = true

        init() {}
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            captureHotkey = (try? c.decodeIfPresent(Hotkey.self, forKey: .captureHotkey)) ?? nil
            restoreMinimized = (try? c.decodeIfPresent(Bool.self, forKey: .restoreMinimized)) ?? true
            showHUD = (try? c.decodeIfPresent(Bool.self, forKey: .showHUD)) ?? true
        }
    }

    struct LaunchReport: Equatable {
        var workspaceName: String
        var date: Date
        var launchedApps: Int
        var positionedWindows: Int
        var problems: [String]
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "workspaces.config")
            if oldValue.captureHotkey != config.captureHotkey { registerHotkey() }
        }
    }
    @Published private(set) var workspaces: [Workspace] {
        didSet { SettingsStore.save(workspaces, key: "workspaces.list") }
    }
    /// Non-nil while a capture or launch is running (shown in the UI).
    @Published private(set) var status: String?
    @Published private(set) var lastReport: LaunchReport?
    @Published private(set) var lastError: String?

    private var active = false
    private var task: Task<Void, Never>?
    static let maxWorkspaces = 50

    init() {
        config = SettingsStore.load(Config.self, key: "workspaces.config") ?? Config()
        workspaces = (SettingsStore.load([Workspace].self, key: "workspaces.list") ?? [])
            .prefix(Self.maxWorkspaces).map { $0.sanitized() }
    }

    func start() {
        active = true
        registerHotkey()
    }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        task?.cancel()
        task = nil
        status = nil
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.captureHotkey) { [weak self] in
            MainActor.assumeIsolated { self?.capture(name: nil) }
        }
    }

    var quickActions: [QuickAction] {
        var a = [QuickAction(title: "Capture Workspace", symbol: "camera.viewfinder") { [weak self] in self?.capture(name: nil) }]
        for w in workspaces.prefix(5) {
            let wid = w.id
            a.append(QuickAction(title: "Launch “\(w.name)”", symbol: "play.rectangle") { [weak self] in
                guard let self, let ws = self.workspaces.first(where: { $0.id == wid }) else { return }
                self.launch(ws)
            })
        }
        return a
    }

    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Capture workspace", hotkey: config.captureHotkey)] }

    func makeSettingsView() -> AnyView { AnyView(WorkspacesSettingsView(module: self)) }

    // MARK: Library

    func rename(_ wid: UUID, to newName: String) {
        guard let i = workspaces.firstIndex(where: { $0.id == wid }) else { return }
        let others = workspaces.filter { $0.id != wid }.map(\.name)
        workspaces[i].name = WorkspaceRules.uniqueName(WorkspaceRules.sanitizeName(newName, fallback: workspaces[i].name), existing: others)
    }

    func delete(_ wid: UUID) { workspaces.removeAll { $0.id == wid } }

    private func fail(_ message: String) {
        lastError = message
        Log.error("workspaces: \(message)")
        HUD.show(message, symbol: "exclamationmark.triangle.fill", duration: 2.5)
    }

    // MARK: Capture

    private struct AppInfo {
        let pid: pid_t
        let bundleID: String
        let name: String
        let path: String
    }

    private struct CaptureResult {
        var apps: [WorkspaceApp] = []
        var unresponsive: [String] = []
        var permissionDenied = false
    }

    /// Captures every regular app (except PowerMac) and its visible windows.
    /// `replacing` updates an existing workspace in place instead of adding one.
    func capture(name: String?, replacing wid: UUID? = nil) {
        guard task == nil else { HUD.show("Workspaces is busy — try again in a moment", symbol: "hourglass"); return }
        guard WindowAX.isTrusted else { fail("Workspaces needs Accessibility permission to read window positions."); return }
        if wid == nil && workspaces.count >= Self.maxWorkspaces {
            fail("You can save up to \(Self.maxWorkspaces) workspaces. Delete one first.")
            return
        }
        let ownPID = ProcessInfo.processInfo.processIdentifier
        let ownBundle = Bundle.main.bundleIdentifier
        let apps: [AppInfo] = NSWorkspace.shared.runningApplications.compactMap { app in
            guard app.activationPolicy == .regular, !app.isTerminated, app.processIdentifier != ownPID,
                  let bid = app.bundleIdentifier, bid != ownBundle else { return nil }
            return AppInfo(pid: app.processIdentifier, bundleID: bid, name: app.localizedName ?? bid,
                           path: app.bundleURL?.path ?? "")
        }
        status = "Capturing \(apps.count) apps…"
        lastError = nil
        task = Task { [weak self] in
            // AX reads run off the main thread so an unresponsive app can't freeze the UI.
            let result = await Task.detached { Self.readWindows(apps) }.value
            guard let self, !Task.isCancelled else { return }
            self.task = nil
            self.status = nil
            self.finishCapture(result, name: name, replacing: wid)
        }
    }

    private nonisolated static func readWindows(_ apps: [AppInfo]) -> CaptureResult {
        var r = CaptureResult()
        for app in apps {
            let (windows, err) = WindowAX.windows(pid: app.pid)
            if err == .apiDisabled { r.permissionDenied = true; return r }
            if let err, err != .noValue { r.unresponsive.append("\(app.name) (\(WindowAX.describe(err)))") }
            var snaps: [WindowSnapshot] = []
            for (i, w) in windows.enumerated() {
                guard WindowAX.role(w) == kAXWindowRole as String, !WindowAX.isMinimized(w),
                      let f = WindowAX.frame(w) else { continue }
                let sub = WindowAX.subrole(w)
                guard sub == nil || sub == kAXStandardWindowSubrole as String || sub == kAXDialogSubrole as String else { continue }
                let s = WindowSnapshot(title: WindowAX.title(w), x: f.minX, y: f.minY, w: f.width, h: f.height, index: i)
                if s.isPlausible && !s.isTransientHelper { snaps.append(s) }
            }
            r.apps.append(WorkspaceApp(bundleID: app.bundleID, appName: app.name, appPath: app.path, windows: snaps))
        }
        return r
    }

    private func finishCapture(_ r: CaptureResult, name: String?, replacing wid: UUID?) {
        if r.permissionDenied { fail("Accessibility permission was revoked; nothing was captured."); return }
        guard !r.apps.isEmpty else { fail("No apps with windows are open to capture."); return }
        if let wid, let i = workspaces.firstIndex(where: { $0.id == wid }) {
            workspaces[i].apps = r.apps
            workspaces[i] = workspaces[i].sanitized()
            if config.showHUD { HUD.show("Updated “\(workspaces[i].name)”", symbol: "camera.viewfinder") }
        } else {
            let existing = workspaces.map(\.name)
            let base = (name?.trimmingCharacters(in: .whitespacesAndNewlines)).flatMap { $0.isEmpty ? nil : $0 }
                ?? "Workspace \(workspaces.count + 1)"
            let ws = Workspace(name: WorkspaceRules.uniqueName(base, existing: existing), apps: r.apps).sanitized()
            workspaces.insert(ws, at: 0)
            if config.showHUD { HUD.show("Captured “\(ws.name)”: \(ws.apps.count) apps, \(ws.windowCount) windows", symbol: "camera.viewfinder") }
            Log.info("workspaces: captured \(ws.apps.count) apps / \(ws.windowCount) windows")
        }
        if !r.unresponsive.isEmpty {
            lastError = "Some apps didn't report their windows: \(r.unresponsive.joined(separator: ", "))"
            Log.error("workspaces: \(lastError ?? "")")
        }
    }

    // MARK: Launch

    func launch(_ ws: Workspace) {
        guard task == nil else { HUD.show("Workspaces is busy — try again in a moment", symbol: "hourglass"); return }
        guard WindowAX.isTrusted else { fail("Workspaces needs Accessibility permission to position windows."); return }
        lastError = nil
        status = "Launching “\(ws.name)”…"
        task = Task { [weak self] in
            await self?.performLaunch(ws)
            self?.task = nil
            self?.status = nil
        }
    }

    /// Bundle ID first; the saved path only if it is still an .app with the same bundle ID.
    private func resolveURL(_ app: WorkspaceApp) -> URL? {
        if let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: app.bundleID) { return u }
        guard app.appPath.hasSuffix(".app") else { return nil }
        let u = URL(fileURLWithPath: app.appPath)
        guard Bundle(url: u)?.bundleIdentifier == app.bundleID else { return nil }
        return u
    }

    private func liveWindows(pid: pid_t) -> [AXUIElement] {
        WindowAX.windows(pid: pid).windows.filter { w in
            guard WindowAX.role(w) == kAXWindowRole as String else { return false }
            let sub = WindowAX.subrole(w)
            return sub == nil || sub == kAXStandardWindowSubrole as String || sub == kAXDialogSubrole as String
        }
    }

    private func performLaunch(_ ws: Workspace) async {
        var problems: [String] = []
        var launched = 0
        var positioned = 0
        var targets: [(WorkspaceApp, NSRunningApplication)] = []

        for app in ws.apps {
            if Task.isCancelled { return }
            if let running = NSRunningApplication.runningApplications(withBundleIdentifier: app.bundleID).first(where: { !$0.isTerminated }) {
                targets.append((app, running))
                continue
            }
            guard let url = resolveURL(app) else {
                problems.append("\(app.appName): not installed")
                continue
            }
            let cfg = NSWorkspace.OpenConfiguration()
            cfg.activates = false
            do {
                let running = try await NSWorkspace.shared.openApplication(at: url, configuration: cfg)
                targets.append((app, running))
                launched += 1
            } catch {
                problems.append("\(app.appName): couldn't launch (\(error.localizedDescription))")
                Log.error("workspaces: launch failed for \(app.bundleID): \(error.localizedDescription)")
            }
        }

        // Apps launch in parallel, so they share one 10 s window-appearance budget.
        let deadline = Date().addingTimeInterval(WorkspaceRules.maxLaunchWait)
        let screens = NSScreen.screens.map(\.axVisibleFrame.zRect)

        for (app, running) in targets where !app.windows.isEmpty {
            if Task.isCancelled { return }
            let pid = running.processIdentifier
            var windows = liveWindows(pid: pid)
            for delay in WorkspaceRules.pollDelays(total: max(0, deadline.timeIntervalSinceNow)) {
                if windows.count >= app.windows.count || Task.isCancelled { break }
                try? await Task.sleep(nanoseconds: UInt64(delay * 1_000_000_000))
                windows = liveWindows(pid: pid)
            }
            guard !windows.isEmpty else {
                problems.append("\(app.appName): no windows appeared within \(Int(WorkspaceRules.maxLaunchWait)) s")
                continue
            }
            let live = windows.enumerated().map { LiveWindow(title: WindowAX.title($1), index: $0) }
            let matches = WorkspaceRules.match(snapshots: app.windows, live: live)
            for m in matches {
                let w = windows[m.live]
                if WindowAX.isMinimized(w) {
                    guard config.restoreMinimized else { continue }
                    WindowAX.setMinimized(w, false)
                }
                guard let frame = WorkspaceRules.fit(app.windows[m.snapshot].frame, into: screens) else { continue }
                switch WindowAX.setFrame(w, CGRect(frame)) {
                case .ok, .adjusted, .notResizable:
                    positioned += 1
                case .failed(let why):
                    problems.append("\(app.appName): \(why)")
                }
            }
            let missing = app.windows.count - matches.count
            if missing > 0 { problems.append("\(app.appName): \(missing) window\(missing == 1 ? "" : "s") not open") }
        }

        let report = LaunchReport(workspaceName: ws.name, date: Date(), launchedApps: launched,
                                  positionedWindows: positioned, problems: problems)
        lastReport = report
        Log.info("workspaces: launched \(ws.name): \(launched) apps started, \(positioned) windows placed, \(problems.count) problems")
        if !problems.isEmpty { Log.error("workspaces: \(problems.joined(separator: "; "))") }
        if config.showHUD || !problems.isEmpty {
            HUD.show(problems.isEmpty ? "“\(ws.name)” ready: \(positioned) windows placed"
                                      : "“\(ws.name)”: \(positioned) placed, \(problems.count) issue\(problems.count == 1 ? "" : "s")",
                     symbol: problems.isEmpty ? "checkmark.circle.fill" : "exclamationmark.triangle.fill", duration: 2.5)
        }
    }
}

// MARK: - Settings

private struct WorkspacesSettingsView: View {
    @ObservedObject var module: WorkspacesModule
    @State private var newName = ""
    @State private var renaming: Workspace?
    @State private var renameText = ""
    @State private var deleting: Workspace?
    @State private var expanded: Set<UUID> = []

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Capture",
                            footer: "Saves every open app (except PowerMac) and the position and size of its visible windows. Minimized windows are skipped. Window titles (which can include document names) are stored locally in PowerMac's preferences to match windows on restore; delete a workspace to remove them.") {
                HStack {
                    TextField("Workspace name (optional)", text: $newName).textFieldStyle(.roundedBorder)
                    Button {
                        module.capture(name: newName)
                        newName = ""
                    } label: { Label("Capture current layout", systemImage: "camera.viewfinder") }
                        .disabled(module.status != nil)
                }
                if let s = module.status {
                    HStack(spacing: 6) { ProgressView().controlSize(.small); Text(s).foregroundStyle(.secondary) }
                }
                if let e = module.lastError {
                    Label(e, systemImage: "exclamationmark.triangle.fill").font(.callout).foregroundStyle(.orange)
                }
                SettingRow(label: "Capture shortcut", detail: "Optional. Saves a new workspace from anywhere.") {
                    HotkeyRecorder(hotkey: $module.config.captureHotkey)
                }
                SettingRow(label: "Restore minimized windows on launch") {
                    Toggle("", isOn: $module.config.restoreMinimized).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Show notifications") {
                    Toggle("", isOn: $module.config.showHUD).labelsHidden().toggleStyle(.switch)
                }
            }

            if let r = module.lastReport {
                SettingsSection(title: "Last launch") {
                    Text("“\(r.workspaceName)” · \(r.date.formatted(date: .omitted, time: .shortened)) · \(r.launchedApps) apps started · \(r.positionedWindows) windows placed")
                    if r.problems.isEmpty {
                        Label("Everything was restored.", systemImage: "checkmark.circle.fill").foregroundStyle(.green)
                    } else {
                        ForEach(Array(r.problems.enumerated()), id: \.offset) { _, p in
                            Label(p, systemImage: "exclamationmark.triangle").font(.callout).foregroundStyle(.orange)
                        }
                    }
                }
            }

            SettingsSection(title: "Saved workspaces") {
                if module.workspaces.isEmpty {
                    Text("No workspaces yet. Arrange your apps, then click “Capture current layout”.").foregroundStyle(.secondary)
                }
                ForEach(module.workspaces) { ws in
                    row(ws)
                    if ws.id != module.workspaces.last?.id { Divider() }
                }
            }
        }
        .alert("Rename Workspace", isPresented: Binding(get: { renaming != nil }, set: { if !$0 { renaming = nil } })) {
            TextField("Name", text: $renameText)
            Button("Rename") { if let r = renaming { module.rename(r.id, to: renameText) }; renaming = nil }
            Button("Cancel", role: .cancel) { renaming = nil }
        }
        .confirmationDialog("Delete “\(deleting?.name ?? "")”?",
                            isPresented: Binding(get: { deleting != nil }, set: { if !$0 { deleting = nil } })) {
            Button("Delete Workspace", role: .destructive) { if let d = deleting { module.delete(d.id) }; deleting = nil }
            Button("Cancel", role: .cancel) { deleting = nil }
        } message: {
            Text("This removes the saved layout only; your apps are not affected. This cannot be undone.")
        }
    }

    private func row(_ ws: Workspace) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Button {
                    if expanded.contains(ws.id) { expanded.remove(ws.id) } else { expanded.insert(ws.id) }
                } label: {
                    Image(systemName: expanded.contains(ws.id) ? "chevron.down" : "chevron.right").frame(width: 14)
                }
                .buttonStyle(.borderless)
                .accessibilityLabel(expanded.contains(ws.id) ? "Hide apps" : "Show apps")
                VStack(alignment: .leading, spacing: 2) {
                    Text(ws.name).fontWeight(.medium)
                    Text("\(ws.apps.count) apps · \(ws.windowCount) windows · \(ws.createdAt.formatted(date: .abbreviated, time: .shortened))")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Spacer()
                Button { module.launch(ws) } label: { Label("Launch", systemImage: "play.fill") }
                    .disabled(module.status != nil)
                Menu {
                    Button("Update with current layout") { module.capture(name: nil, replacing: ws.id) }
                    Button("Rename…") { renameText = ws.name; renaming = ws }
                    Divider()
                    Button("Delete…", role: .destructive) { deleting = ws }
                } label: { Image(systemName: "ellipsis.circle") }
                    .menuStyle(.borderlessButton).menuIndicator(.hidden).fixedSize()
                    .disabled(module.status != nil)
            }
            if expanded.contains(ws.id) {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(ws.apps.enumerated()), id: \.offset) { _, app in
                        HStack(alignment: .top, spacing: 6) {
                            Image(nsImage: icon(for: app)).resizable().frame(width: 16, height: 16)
                            VStack(alignment: .leading, spacing: 1) {
                                Text(app.appName)
                                if app.windows.isEmpty {
                                    Text("No windows — app is launched only").font(.caption2).foregroundStyle(.secondary)
                                }
                                ForEach(Array(app.windows.enumerated()), id: \.offset) { _, w in
                                    Text("\(w.title.isEmpty ? "Untitled window" : w.title) — \(Int(w.w))×\(Int(w.h)) at \(Int(w.x)), \(Int(w.y))")
                                        .font(.caption2).foregroundStyle(.secondary).lineLimit(1)
                                }
                            }
                        }
                    }
                }
                .padding(.leading, 22)
            }
        }
    }

    private func icon(for app: WorkspaceApp) -> NSImage {
        if let u = NSWorkspace.shared.urlForApplication(withBundleIdentifier: app.bundleID) {
            return NSWorkspace.shared.icon(forFile: u.path)
        }
        return NSImage(systemSymbolName: "app.dashed", accessibilityDescription: nil) ?? NSImage()
    }
}
