import AppKit
import Darwin
import PowerMacCore
import SwiftUI

/// "What's using this file?" — lists processes holding a file or folder open
/// (via /usr/sbin/lsof) and lets the user quit them (PowerToys File Locksmith).
@MainActor
final class FileLocksmithModule: ObservableObject, PowerModule {
    let id = "fileLocksmith"
    let name = "File Locksmith"
    let symbol = "lock.doc"
    let summary = "See which apps and processes are using a file or folder, and quit them so you can eject, move or delete it."
    let category = ModuleCategory.files

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = nil
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "fileLocksmith.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
        }
    }
    @Published private(set) var active = false
    let session = FileLocksmithSession()
    private let toolWindow = ToolWindow()

    init() {
        config = SettingsStore.load(Config.self, key: "fileLocksmith.config") ?? Config()
        // Closing the window stops any running scan (and its lsof process).
        toolWindow.onUserClose = { [weak self] in self?.session.cancel() }
    }

    func start() { active = true; registerHotkey() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        session.cancel()
        toolWindow.close()
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.open(with: []) }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "What's Using This File?…", symbol: symbol) { [weak self] in self?.open(with: []) }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Open File Locksmith", hotkey: config.hotkey)] }

    /// Opens the window; non-empty `urls` replace the current targets and start a scan.
    func open(with urls: [URL]) {
        guard active else {
            HUD.show("Turn on File Locksmith in PowerMac settings first", symbol: "exclamationmark.triangle.fill", duration: 2.4)
            Log.error("fileLocksmith: open requested while module is off")
            return
        }
        toolWindow.show(title: "File Locksmith", size: NSSize(width: 780, height: 560), autosaveName: "PowerMacFileLocksmith") {
            FileLocksmithWindowView(module: self, session: self.session)
        }
        if !urls.isEmpty { session.setTargets(urls) }
    }

    var window: NSWindow? { toolWindow.window }

    func makeSettingsView() -> AnyView { AnyView(FileLocksmithSettingsView(module: self)) }
}

struct LockingProcessRow: Identifiable {
    let process: LockingProcess
    let appName: String?
    let icon: NSImage?
    /// Process start time captured at scan time; used to detect PID reuse before signalling.
    var startTime: ProcessIdentity.StartTime? = nil
    var id: Int32 { process.pid }
    var displayName: String { appName ?? process.command }
}

@MainActor
final class FileLocksmithSession: ObservableObject {
    @Published private(set) var targets: [URL] = []
    @Published private(set) var rows: [LockingProcessRow] = []
    @Published private(set) var scanning = false
    @Published private(set) var scannedOnce = false
    @Published var selection: Int32?
    @Published var message: String?
    @Published var error: String?

    private var runner: LsofRunner?
    private var generation = 0

    var containsFolder: Bool { targets.contains(where: FileToolSupport.isDirectory) }

    func setTargets(_ urls: [URL]) {
        var seen = Set<String>()
        targets = urls.map(\.standardizedFileURL).filter { FileManager.default.fileExists(atPath: $0.path) && seen.insert($0.path).inserted }
        rows = []
        selection = nil
        scannedOnce = false
        if targets.isEmpty { error = "None of those items exist."; return }
        refresh()
    }

    func choose() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.message = "Choose a file or folder to check"
        if panel.runModal() == .OK { setTargets(panel.urls) }
    }

    func cancel() {
        runner?.cancel()
        runner = nil
        generation += 1
        scanning = false
    }

    func refresh() {
        guard !targets.isEmpty else { return }
        cancel()
        let gen = generation
        let runner = LsofRunner()
        self.runner = runner
        scanning = true
        error = nil
        message = containsFolder ? "Scanning folders can take a while (up to \(LsofRunner.timeoutSeconds) s)…" : nil
        let jobs = targets.map { ($0.path, FileToolSupport.isDirectory($0)) }
        Task.detached(priority: .userInitiated) { [weak self] in
            var merged: [Int32: LockingProcess] = [:]
            var order: [Int32] = []
            var failure: String?
            for (path, isDir) in jobs {
                do {
                    switch try runner.run(path: path, isDirectory: isDir) {
                    case .found(let procs):
                        for p in procs {
                            if var existing = merged[p.pid] {
                                for path in p.paths where !existing.paths.contains(path) { existing.paths.append(path) }
                                merged[p.pid] = existing
                            } else {
                                merged[p.pid] = p
                                order.append(p.pid)
                            }
                        }
                    case .nothingOpen: break
                    case .failed(let m): failure = m
                    }
                } catch let e as LsofRunner.RunError {
                    if case .cancelled = e { return }
                    failure = e.description
                    break
                } catch {
                    failure = error.localizedDescription
                    break
                }
            }
            let result = order.compactMap { merged[$0] }
            await self?.finish(gen: gen, processes: result, failure: failure)
        }
    }

    private func finish(gen: Int, processes: [LockingProcess], failure: String?) {
        guard gen == generation else { return }  // superseded or cancelled
        runner = nil
        scanning = false
        scannedOnce = true
        rows = processes.map { p in
            let app = NSRunningApplication(processIdentifier: p.pid)
            return LockingProcessRow(process: p, appName: app?.localizedName, icon: app?.icon,
                                     startTime: ProcessIdentity.startTime(pid: p.pid))
        }
        if let sel = selection, !rows.contains(where: { $0.id == sel }) { selection = nil }
        if let failure {
            error = failure
            Log.error("fileLocksmith: lsof failed: \(failure)")
        }
        message = rows.isEmpty ? (failure == nil ? "Nothing visible to you has this open." : nil)
                               : "\(rows.count) process\(rows.count == 1 ? "" : "es") found."
    }

    enum QuitMode { case quit, forceQuit }

    func quit(_ row: LockingProcessRow, mode: QuitMode, window: NSWindow?) {
        let pid = row.process.pid
        guard pid > 1 else { error = "System processes (PID \(pid)) can't be quit."; return }
        guard pid != ProcessInfo.processInfo.processIdentifier else { error = "That is PowerMac itself."; return }
        let verb = mode == .quit ? "Quit" : "Force Quit"
        let detail = mode == .quit
            ? "The process is asked to quit; apps may prompt to save changes."
            : "The process is stopped immediately. Unsaved work in it will be lost."
        guard FileToolSupport.confirm(title: "\(verb) “\(row.displayName)” (PID \(pid))?", message: detail,
                                      confirm: verb, destructive: mode == .forceQuit, in: window) else { return }
        // The scan may be minutes old: if the PID now belongs to a different process
        // (exited and reused), refuse rather than signal an unrelated process.
        guard let scanned = row.startTime, ProcessIdentity.startTime(pid: pid) == scanned else {
            error = "\(row.displayName) is no longer running (or its PID was reused). Refresh and try again."
            refresh()
            return
        }
        var ok: Bool
        var reason = ""
        if let app = NSRunningApplication(processIdentifier: pid) {
            ok = mode == .quit ? app.terminate() : app.forceTerminate()
            if !ok { reason = "the app refused" }
        } else {
            let rc = kill(pid, mode == .quit ? SIGTERM : SIGKILL)
            ok = rc == 0
            if !ok { reason = String(cString: strerror(errno)) }
        }
        if ok {
            Log.info("fileLocksmith: \(verb) sent to pid \(pid)")
            message = "\(verb) sent to \(row.displayName)."
            let gen = generation
            DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) { [weak self] in
                MainActor.assumeIsolated { if self?.generation == gen { self?.refresh() } }
            }
        } else {
            error = "Could not \(verb.lowercased()) \(row.displayName): \(reason)."
            Log.error("fileLocksmith: \(verb) pid \(pid) failed: \(reason)")
        }
    }
}

// MARK: - Window

private struct FileLocksmithWindowView: View {
    @ObservedObject var module: FileLocksmithModule
    @ObservedObject var session: FileLocksmithSession
    @State private var dropTargeted = false

    private var selectedRow: LockingProcessRow? { session.rows.first { $0.id == session.selection } }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            Label("Only processes running as you are listed. Processes owned by root or other users are not visible without administrator rights.",
                  systemImage: "info.circle")
                .font(.caption).foregroundStyle(.secondary)
            table
            if let row = selectedRow {
                VStack(alignment: .leading, spacing: 4) {
                    Text("Open paths for \(row.displayName)").font(.caption.bold())
                    ScrollView {
                        VStack(alignment: .leading, spacing: 1) {
                            ForEach(row.process.paths.prefix(500), id: \.self) { Text($0).font(.caption.monospaced()).textSelection(.enabled) }
                            if row.process.paths.count > 500 { Text("… and \(row.process.paths.count - 500) more").font(.caption) }
                        }.frame(maxWidth: .infinity, alignment: .leading)
                    }.frame(maxHeight: 90)
                }
            }
            footer
        }
        .padding(16)
        .frame(minWidth: 640, minHeight: 440)
        .dropDestination(for: URL.self) { urls, _ in
            session.setTargets(urls)
            return true
        } isTargeted: { dropTargeted = $0 }
    }

    private var header: some View {
        HStack(alignment: .center, spacing: 10) {
            if let first = session.targets.first {
                Image(nsImage: NSWorkspace.shared.icon(forFile: first.path)).resizable().frame(width: 32, height: 32)
                VStack(alignment: .leading, spacing: 2) {
                    Text(session.targets.count == 1 ? first.lastPathComponent : "\(session.targets.count) items").font(.headline)
                    Text(session.targets.count == 1 ? first.deletingLastPathComponent().path : session.targets.map(\.lastPathComponent).joined(separator: ", "))
                        .font(.caption).foregroundStyle(.secondary).lineLimit(1).truncationMode(.middle)
                }
            } else {
                Text("Choose or drop a file or folder").font(.headline).foregroundStyle(.secondary)
            }
            Spacer()
            Button("Choose…") { session.choose() }
            Button { session.refresh() } label: { Label("Refresh", systemImage: "arrow.clockwise") }
                .disabled(session.targets.isEmpty || session.scanning)
                .keyboardShortcut("r", modifiers: .command)
        }
    }

    private var table: some View {
        ZStack {
            Table(session.rows, selection: $session.selection) {
                TableColumn("Process") { row in
                    HStack(spacing: 6) {
                        if let icon = row.icon { Image(nsImage: icon).resizable().frame(width: 16, height: 16) }
                        else { Image(systemName: "gearshape").frame(width: 16, height: 16).foregroundStyle(.secondary) }
                        Text(row.displayName).lineLimit(1)
                    }
                }
                TableColumn("PID") { row in Text(String(row.process.pid)).monospacedDigit() }.width(70)
                TableColumn("User") { row in Text(row.process.user) }.width(110)
                TableColumn("Open paths") { row in Text("\(row.process.paths.count)").monospacedDigit() }.width(80)
            }
            .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(dropTargeted ? BrandingStore.shared.accentColor : .clear, lineWidth: 2))
            if session.scanning {
                ProgressView("Checking…").padding(16).background(.regularMaterial, in: RoundedRectangle(cornerRadius: 10))
            } else if session.rows.isEmpty {
                Text(session.targets.isEmpty ? "Drop a file or folder here" : (session.scannedOnce ? "Not in use by any of your processes" : ""))
                    .foregroundStyle(.secondary)
            }
        }
        .frame(minHeight: 200)
    }

    private var footer: some View {
        HStack {
            VStack(alignment: .leading, spacing: 2) {
                if let e = session.error { Text(e).font(.callout).foregroundStyle(.red).textSelection(.enabled) }
                if let m = session.message { Text(m).font(.callout).foregroundStyle(.secondary) }
            }
            Spacer()
            if session.scanning { Button("Stop") { session.cancel() } }
            Button("Quit") { if let r = selectedRow { session.quit(r, mode: .quit, window: module.window) } }
                .disabled(selectedRow == nil || session.scanning)
            Button("Force Quit") { if let r = selectedRow { session.quit(r, mode: .forceQuit, window: module.window) } }
                .disabled(selectedRow == nil || session.scanning)
        }
    }
}

// MARK: - Settings page

private struct FileLocksmithSettingsView: View {
    @ObservedObject var module: FileLocksmithModule

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "File Locksmith", footer: "Also available in Finder: select a file or folder, then right-click › Services › What's Using This? (PowerMac).") {
                HStack {
                    Button("Open File Locksmith") { module.open(with: []) }.disabled(!module.active)
                    if !module.active { Text("Turn the module on to use it.").font(.caption).foregroundStyle(.secondary) }
                }
                SettingRow(label: "Shortcut", detail: "Opens the File Locksmith window.") { HotkeyRecorder(hotkey: $module.config.hotkey) }
            }
            SettingsSection(title: "Limits") {
                Text("Uses the built-in /usr/sbin/lsof. Only your own processes are visible (no administrator rights are requested). Folder scans include everything inside the folder and stop after \(LsofRunner.timeoutSeconds) seconds. PowerMac never quits PID 0/1 or itself, and always asks before quitting anything.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}

/// Identifies a specific process instance (PID + start time), via libproc.
enum ProcessIdentity {
    struct StartTime: Equatable { let sec: UInt64; let usec: UInt64 }

    static func startTime(pid: Int32) -> StartTime? {
        var info = proc_bsdinfo()
        let size = Int32(MemoryLayout<proc_bsdinfo>.size)
        guard proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size else { return nil }
        return StartTime(sec: info.pbi_start_tvsec, usec: info.pbi_start_tvusec)
    }
}
