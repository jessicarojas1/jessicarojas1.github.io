import AppKit
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

/// PowerMac Run — a keyboard launcher in the spirit of PowerToys Run.
///
/// Query syntax:
///   plain text   applications (fuzzy), system commands, optional files, web fallback
///   2+2*3        calculator (digits/operators only)    =sqrt(16)  calculator with functions
///   ?query       web search with the configured engine
///   /query       file search (Spotlight, home folder)
///   https://…    open the URL in the default browser (http/https only)
@MainActor
final class RunModule: ObservableObject, PowerModule {
    let id = "run"
    let name = "PowerMac Run"
    let symbol = "magnifyingglass.circle.fill"
    let summary = "A quick launcher: open apps and files, calculate, search the web and run system commands from one search box."
    let category = ModuleCategory.productivity

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = Hotkey(keyCode: kVK_Space, [.option])
        var searchEngine: WebSearchEngine = .duckDuckGo
        /// Also search files (after apps) for plain queries of 3+ characters.
        var includeFiles = false
        var maxResults = 8
        var showSystemCommands = true
        /// Offer "Search the web for …" as the last result of plain queries.
        var webFallback = true
    }

    struct UsageEntry: Codable, Equatable {
        var key: String
        var count: Int
        var lastUsed: Date
    }

    static let usageLimit = 50
    static let fileResultLimit = 20

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "run.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
        }
    }
    /// Launch counts for apps and system commands only (file paths are not recorded).
    @Published private(set) var usage: [UsageEntry] { didSet { SettingsStore.save(usage, key: "run.usage") } }

    let apps = AppIndex()
    private var panel: RunPanelController?
    private var active = false
    private var processes: [ObjectIdentifier: Process] = [:]

    init() {
        config = SettingsStore.load(Config.self, key: "run.config") ?? Config()
        usage = SettingsStore.load([UsageEntry].self, key: "run.usage") ?? []
    }

    func start() {
        guard !active else { return }
        active = true
        registerHotkey()
        apps.refresh(force: true)
    }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        panel?.tearDown()
        panel = nil
        for p in processes.values where p.isRunning { p.terminate() }
        processes.removeAll()
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.toggle() }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "Open PowerMac Run", symbol: symbol) { [weak self] in self?.show() }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Open PowerMac Run", hotkey: config.hotkey)] }

    func toggle() {
        if let panel, panel.isVisible { panel.dismiss(restoreFocus: true) } else { show() }
    }

    func show() {
        if panel == nil { panel = RunPanelController(module: self) }
        apps.refresh(force: false)
        panel?.show()
    }

    func makeSettingsView() -> AnyView { AnyView(RunSettingsView(module: self)) }

    // MARK: - Usage boost

    func usageCount(_ key: String) -> Int { usage.first { $0.key == key }?.count ?? 0 }

    /// Added to the fuzzy score so frequently launched items float up without
    /// overtaking a much better textual match.
    func usageBoost(_ key: String) -> Int { min(usageCount(key) * 15, 150) }

    func recordUse(_ key: String) {
        guard key.hasPrefix("app:") || key.hasPrefix("sys:") else { return }
        var list = usage
        if let i = list.firstIndex(where: { $0.key == key }) {
            list[i].count += 1
            list[i].lastUsed = Date()
        } else {
            list.append(UsageEntry(key: key, count: 1, lastUsed: Date()))
        }
        list.sort { $0.lastUsed > $1.lastUsed }
        usage = Array(list.prefix(Self.usageLimit))
    }

    func clearUsage() { usage = [] }

    // MARK: - Actions

    /// Executes a result. Returns true when the launcher should close.
    func perform(_ r: RunResult, reveal: Bool) -> Bool {
        switch r.action {
        case .none:
            return false
        case .open(let url):
            if reveal {
                NSWorkspace.shared.activateFileViewerSelecting([url])
                return true
            }
            if r.kind == .app {
                recordUse(r.id)
                NSWorkspace.shared.openApplication(at: url, configuration: NSWorkspace.OpenConfiguration()) { _, error in
                    guard let error else { return }
                    let msg = error.localizedDescription
                    DispatchQueue.main.async {
                        MainActor.assumeIsolated {
                            Log.error("run: launching app failed: \(msg)")
                            HUD.show("Couldn’t open \(r.title)", symbol: "exclamationmark.triangle.fill")
                        }
                    }
                }
            } else if !NSWorkspace.shared.open(url) {
                Log.error("run: opening a file failed")
                HUD.show("Couldn’t open \(r.title)", symbol: "exclamationmark.triangle.fill")
            }
            return true
        case .copy(let text):
            Clipboard.copy(text)
            HUD.show("Copied \(text)", symbol: "equal.circle.fill")
            return true
        case .openWeb(let url):
            guard let scheme = url.scheme?.lowercased(), scheme == "http" || scheme == "https" else {
                Log.error("run: refused non-http URL")
                HUD.show("Only http and https links can be opened", symbol: "exclamationmark.triangle.fill")
                return false
            }
            if !NSWorkspace.shared.open(url) {
                Log.error("run: opening URL failed")
                HUD.show("Couldn’t open the browser", symbol: "exclamationmark.triangle.fill")
            }
            return true
        case .system(let cmd):
            recordUse(r.id)
            // Run after the panel has closed so a confirmation alert is not fighting it for focus.
            DispatchQueue.main.async { MainActor.assumeIsolated { self.runSystemCommand(cmd) } }
            return true
        }
    }

    private func runSystemCommand(_ cmd: SystemCommand) {
        switch cmd {
        case .lockScreen:
            lockScreen()
        case .sleepDisplays:
            runProcess("/usr/bin/pmset", ["displaysleepnow"], label: "Sleep Displays")
        case .emptyTrash:
            NSApp.activate()
            let alert = NSAlert()
            alert.messageText = "Empty the Trash?"
            alert.informativeText = "All items in the Trash will be permanently erased. This can’t be undone."
            alert.alertStyle = .warning
            alert.addButton(withTitle: "Empty Trash")
            alert.addButton(withTitle: "Cancel")
            alert.buttons.first?.hasDestructiveAction = true
            guard alert.runModal() == .alertFirstButtonReturn else { return }
            // Finder performs the emptying (it handles every volume's trash). The script is a
            // fixed constant passed as one argv element — no user input, no shell.
            runProcess("/usr/bin/osascript", ["-e", "tell application \"Finder\" to empty trash"], label: "Empty Trash")
        }
    }

    /// Locks the session with the same private call the Lock Screen menu item uses.
    /// There is no public API for this that works without Accessibility.
    private func lockScreen() {
        typealias LockFn = @convention(c) () -> Int32
        let path = "/System/Library/PrivateFrameworks/login.framework/Versions/Current/login"
        guard let handle = dlopen(path, RTLD_LAZY), let sym = dlsym(handle, "SACLockScreenImmediate") else {
            Log.error("run: SACLockScreenImmediate unavailable")
            HUD.show("Lock Screen isn’t available on this macOS version — use ⌃⌘Q", symbol: "exclamationmark.triangle.fill", duration: 2.5)
            return
        }
        let fn = unsafeBitCast(sym, to: LockFn.self)
        let status = fn()
        if status != 0 { Log.error("run: lock screen returned \(status)") }
    }

    private func runProcess(_ path: String, _ args: [String], label: String) {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: path)
        p.arguments = args
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        let key = ObjectIdentifier(p)
        p.terminationHandler = { [weak self] proc in
            let status = proc.terminationStatus
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    self?.processes.removeValue(forKey: key)
                    if status != 0 {
                        Log.error("run: \(label) exited with status \(status)")
                        HUD.show("\(label) failed", symbol: "exclamationmark.triangle.fill")
                    }
                }
            }
        }
        do {
            try p.run()
            processes[key] = p
        } catch {
            Log.error("run: \(label) could not start: \(error.localizedDescription)")
            HUD.show("\(label) failed", symbol: "exclamationmark.triangle.fill")
        }
    }
}

// MARK: - Results

enum RunAction {
    case none
    case open(URL)
    case copy(String)
    case openWeb(URL)
    case system(SystemCommand)
}

struct RunResult: Identifiable {
    enum Kind { case app, file, calculator, info, web, url, system }
    /// Stable identity, also the usage key for apps (`app:<path>`) and commands (`sys:<raw>`).
    let id: String
    let title: String
    let subtitle: String
    let kind: Kind
    var symbol: String? = nil
    var fileURL: URL? = nil
    var score: Int = 0
    let action: RunAction

    var canReveal: Bool { kind == .app || kind == .file }

    var actionHint: String {
        switch kind {
        case .app, .file: return "Open"
        case .calculator: return "Copy"
        case .web: return "Search"
        case .url: return "Open"
        case .system: return "Run"
        case .info: return ""
        }
    }
}

enum SystemCommand: String, CaseIterable {
    case lockScreen, sleepDisplays, emptyTrash

    var title: String {
        switch self {
        case .lockScreen: return "Lock Screen"
        case .sleepDisplays: return "Sleep Displays"
        case .emptyTrash: return "Empty Trash"
        }
    }
    var detail: String {
        switch self {
        case .lockScreen: return "Lock this Mac"
        case .sleepDisplays: return "Turn the displays off now"
        case .emptyTrash: return "Permanently erase items in the Trash (asks first)"
        }
    }
    var symbol: String {
        switch self {
        case .lockScreen: return "lock.fill"
        case .sleepDisplays: return "display"
        case .emptyTrash: return "trash.fill"
        }
    }
    var keywords: [String] {
        switch self {
        case .lockScreen: return ["Lock Screen", "lock"]
        case .sleepDisplays: return ["Sleep Displays", "screen off", "monitor"]
        case .emptyTrash: return ["Empty Trash", "trash", "bin"]
        }
    }
}

enum WebSearchEngine: String, Codable, CaseIterable, Identifiable {
    case duckDuckGo, google, bing
    var id: String { rawValue }

    var label: String {
        switch self {
        case .duckDuckGo: return "DuckDuckGo"
        case .google: return "Google"
        case .bing: return "Bing"
        }
    }

    private var base: String {
        switch self {
        case .duckDuckGo: return "https://duckduckgo.com/?q="
        case .google: return "https://www.google.com/search?q="
        case .bing: return "https://www.bing.com/search?q="
        }
    }

    /// RFC 3986 unreserved characters only, so `&`, `+`, `#`, `=` and non-ASCII
    /// text are always percent-encoded and can't alter the query string.
    private static let unreserved = CharacterSet(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")

    func url(for query: String) -> URL? {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !q.isEmpty, q.count <= 2000, let enc = q.addingPercentEncoding(withAllowedCharacters: Self.unreserved) else { return nil }
        return URL(string: base + enc)
    }
}

// MARK: - Application index

struct AppEntry: Sendable {
    let name: String
    let url: URL
}

/// Cached list of installed applications, rescanned in the background.
@MainActor
final class AppIndex: ObservableObject {
    @Published private(set) var entries: [AppEntry] = []
    private var scanning = false
    private var lastScan: Date?

    /// Rescans unless a scan is running or (when not forced) one finished in the last 10 s.
    func refresh(force: Bool) {
        guard !scanning else { return }
        if !force, let lastScan, Date().timeIntervalSince(lastScan) < 10 { return }
        scanning = true
        Task.detached(priority: .utility) {
            let found = AppIndex.scan()
            await MainActor.run {
                self.entries = found
                self.scanning = false
                self.lastScan = Date()
            }
        }
    }

    nonisolated static func scan() -> [AppEntry] {
        let fm = FileManager.default
        let roots = [
            URL(fileURLWithPath: "/Applications"),
            URL(fileURLWithPath: "/System/Applications"),
            URL(fileURLWithPath: "/System/Applications/Utilities"),
            fm.homeDirectoryForCurrentUser.appendingPathComponent("Applications"),
        ]
        var seen = Set<String>()
        var out: [AppEntry] = []
        func add(_ url: URL) {
            let path = url.resolvingSymlinksInPath().standardizedFileURL.path
            guard seen.insert(path).inserted else { return }
            var name = fm.displayName(atPath: url.path)
            if name.hasSuffix(".app") { name = String(name.dropLast(4)) }
            out.append(AppEntry(name: name, url: url))
        }
        func walk(_ dir: URL, depth: Int) {
            guard let items = try? fm.contentsOfDirectory(at: dir, includingPropertiesForKeys: [.isDirectoryKey],
                                                          options: [.skipsHiddenFiles, .skipsPackageDescendants]) else { return }
            for item in items {
                if item.pathExtension.lowercased() == "app" {
                    add(item)
                } else if depth < 2, (try? item.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) == true {
                    walk(item, depth: depth + 1)
                }
            }
        }
        for root in roots { walk(root, depth: 1) }
        // Finder lives outside the application folders but is a common launch target.
        let finder = URL(fileURLWithPath: "/System/Library/CoreServices/Finder.app")
        if fm.fileExists(atPath: finder.path) { add(finder) }
        return out
    }
}

// MARK: - File search (Spotlight)

/// Wraps NSMetadataQuery. Only one query is live at a time; results of a
/// superseded query are discarded.
@MainActor
final class FileSearcher {
    private var query: NSMetadataQuery?
    private var observer: NSObjectProtocol?
    private var debounce: DispatchWorkItem?
    private var generation = 0

    func search(_ text: String, limit: Int, completion: @escaping @MainActor ([URL]) -> Void) {
        cancel()
        // Strip LIKE wildcards/escapes so user text is matched literally.
        let term = text.filter { $0 != "*" && $0 != "?" && $0 != "\\" }.trimmingCharacters(in: .whitespaces)
        guard term.count >= 2 else { completion([]); return }
        generation += 1
        let gen = generation
        let work = DispatchWorkItem { [weak self] in
            MainActor.assumeIsolated { self?.begin(term, limit: limit, gen: gen, completion: completion) }
        }
        debounce = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: work)
    }

    private func begin(_ term: String, limit: Int, gen: Int, completion: @escaping @MainActor ([URL]) -> Void) {
        guard gen == generation else { return }
        let q = NSMetadataQuery()
        q.predicate = NSPredicate(format: "%K LIKE[cd] %@", NSMetadataItemFSNameKey, "*\(term)*")
        q.searchScopes = [NSMetadataQueryUserHomeScope]
        q.sortDescriptors = [NSSortDescriptor(key: NSMetadataItemFSContentChangeDateKey, ascending: false)]
        observer = NotificationCenter.default.addObserver(forName: .NSMetadataQueryDidFinishGathering, object: q, queue: .main) { [weak self] note in
            MainActor.assumeIsolated {
                guard let self, gen == self.generation, let q = note.object as? NSMetadataQuery else { return }
                q.disableUpdates()
                var urls: [URL] = []
                for i in 0..<min(q.resultCount, limit) {
                    if let item = q.result(at: i) as? NSMetadataItem,
                       let path = item.value(forAttribute: NSMetadataItemPathKey) as? String {
                        urls.append(URL(fileURLWithPath: path))
                    }
                }
                self.cancel()
                completion(urls)
            }
        }
        query = q
        if !q.start() {
            Log.error("run: Spotlight query failed to start")
            cancel()
            completion([])
        }
    }

    func cancel() {
        debounce?.cancel()
        debounce = nil
        query?.stop()
        query = nil
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
    }
}

// MARK: - Settings

private struct RunSettingsView: View {
    @ObservedObject var module: RunModule
    @ObservedObject var apps: AppIndex

    init(module: RunModule) {
        self.module = module
        self.apps = module.apps
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Activation") {
                SettingRow(label: "Shortcut", detail: "Opens the launcher. Esc or clicking elsewhere closes it.") {
                    HotkeyRecorder(hotkey: $module.config.hotkey)
                }
                SettingRow(label: "Maximum results") {
                    Stepper("\(module.config.maxResults)", value: $module.config.maxResults, in: 3...15)
                }
            }
            SettingsSection(title: "Sources") {
                SettingRow(label: "Web search engine", detail: "Used by ?query and the web fallback.") {
                    Picker("", selection: $module.config.searchEngine) {
                        ForEach(WebSearchEngine.allCases) { Text($0.label).tag($0) }
                    }.labelsHidden().frame(width: 160)
                }
                SettingRow(label: "Offer web search as the last result") {
                    Toggle("", isOn: $module.config.webFallback).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Include files in normal searches",
                           detail: "Searches your home folder with Spotlight after apps (3+ characters). Type /name to search files only.") {
                    Toggle("", isOn: $module.config.includeFiles).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "System commands", detail: "Lock Screen, Sleep Displays, Empty Trash (always confirms).") {
                    Toggle("", isOn: $module.config.showSystemCommands).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Indexed applications") {
                    HStack {
                        Text("\(apps.entries.count)").monospacedDigit().foregroundStyle(.secondary)
                        Button("Rescan") { apps.refresh(force: true) }
                    }
                }
            }
            SettingsSection(title: "Ranking", footer: "Launch counts are kept for the 50 most recent apps and commands, on this Mac only. File paths are never recorded.") {
                SettingRow(label: "Remembered items", detail: "Frequently launched items rank higher.") {
                    HStack {
                        Text("\(module.usage.count)").monospacedDigit().foregroundStyle(.secondary)
                        Button("Clear", role: .destructive) { module.clearUsage() }.disabled(module.usage.isEmpty)
                    }
                }
            }
            SettingsSection(title: "Query syntax") {
                VStack(alignment: .leading, spacing: 6) {
                    syntaxRow("safari", "Fuzzy-match applications and commands")
                    syntaxRow("2+2*3", "Calculate — Return copies the result")
                    syntaxRow("=sqrt(16)", "Calculator with sqrt sin cos tan log ln abs round floor ceil, pi, e")
                    syntaxRow("?swift actors", "Search the web with \(module.config.searchEngine.label)")
                    syntaxRow("/invoice", "Search files in your home folder")
                    syntaxRow("https://…", "Open a web address (http and https only)")
                    syntaxRow("⌘↩", "Reveal the selected app or file in Finder")
                }
            }
        }
    }

    private func syntaxRow(_ code: String, _ text: String) -> some View {
        HStack(alignment: .firstTextBaseline) {
            Text(code).font(.system(.body, design: .monospaced)).frame(width: 130, alignment: .leading)
            Text(text).foregroundStyle(.secondary)
        }
    }
}
