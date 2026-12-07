import AppKit
import PowerMacCore
import SwiftUI

/// Bulk rename with search/replace, regular expressions, case formatting and
/// enumeration, with a live preview (PowerToys PowerRename).
@MainActor
final class PowerRenameModule: ObservableObject, PowerModule {
    let id = "powerRename"
    let name = "PowerRename"
    let symbol = "character.cursor.ibeam"
    let summary = "Rename many files and folders at once with search & replace, regular expressions, case changes and numbering — with a live preview and undo."
    let category = ModuleCategory.files

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = nil
        var options = RenameOptions()
        /// When a folder is added, also add the items directly inside it (not recursive).
        var includeFolderContents = false
        /// Remember the search/replace text between sessions.
        var rememberText = true
    }

    @Published var config: Config {
        didSet {
            var toSave = config
            if !toSave.rememberText { toSave.options.search = ""; toSave.options.replace = "" }
            SettingsStore.save(toSave, key: "powerRename.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
            if oldValue.options != config.options { session.refreshPreview() }
        }
    }
    @Published private(set) var active = false
    let session = PowerRenameSession()
    private let toolWindow = ToolWindow()

    init() {
        config = SettingsStore.load(Config.self, key: "powerRename.config") ?? Config()
        session.module = self
    }

    func start() { active = true; registerHotkey() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        toolWindow.close()
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.open(with: []) }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "PowerRename…", symbol: symbol) { [weak self] in self?.open(with: []) }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Open PowerRename", hotkey: config.hotkey)] }

    func open(with urls: [URL]) {
        guard active else {
            HUD.show("Turn on PowerRename in PowerMac settings first", symbol: "exclamationmark.triangle.fill", duration: 2.4)
            Log.error("powerRename: open requested while module is off")
            return
        }
        session.add(urls)
        toolWindow.show(title: "PowerRename", size: NSSize(width: 900, height: 680), autosaveName: "PowerMacPowerRename") {
            PowerRenameWindowView(module: self, session: self.session)
        }
    }

    var window: NSWindow? { toolWindow.window }

    func makeSettingsView() -> AnyView { AnyView(PowerRenameSettingsView(module: self)) }
}

struct RenameEntry: Equatable {
    var url: URL
    var isDirectory: Bool
}

struct RenamePreviewRow: Identifiable {
    let id: Int
    let entry: RenameEntry
    let result: RenameResult
}

@MainActor
final class PowerRenameSession: ObservableObject {
    weak var module: PowerRenameModule?
    @Published private(set) var entries: [RenameEntry] = []
    @Published private(set) var rows: [RenamePreviewRow] = []
    @Published private(set) var regexError: String?
    @Published var notice: String?
    @Published var lastError: String?
    @Published private(set) var undoBatch: [RenameExecutor.Move] = []

    static let maxItems = 10_000
    private var listings: [String: Set<String>] = [:]

    var willRenameCount: Int { rows.filter { $0.result.status == .willRename }.count }

    func add(_ urls: [URL]) {
        guard let module else { return }
        var known = Set(entries.map(\.url.path))
        var added = 0
        func append(_ url: URL, isDir: Bool) -> Bool {
            guard entries.count < Self.maxItems else { return false }
            guard url.path != "/", known.insert(url.path).inserted else { return true }
            entries.append(RenameEntry(url: url, isDirectory: isDir))
            added += 1
            return true
        }
        outer: for raw in urls {
            let url = raw.standardizedFileURL
            guard FileManager.default.fileExists(atPath: url.path) else { continue }
            let isDir = FileToolSupport.isDirectory(url)
            if !append(url, isDir: isDir) { break }
            if isDir, module.config.includeFolderContents {
                let children = (try? FileManager.default.contentsOfDirectory(
                    at: url, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles])) ?? []
                for c in children.sorted(by: { $0.lastPathComponent.localizedStandardCompare($1.lastPathComponent) == .orderedAscending }) {
                    if !append(c.standardizedFileURL, isDir: FileToolSupport.isDirectory(c)) { break outer }
                }
            }
        }
        if entries.count >= Self.maxItems { notice = "Only the first \(Self.maxItems) items are kept." }
        if added > 0 { reloadListings(); refreshPreview() }
    }

    func choose() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = true
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        panel.message = "Choose files and folders to rename"
        if panel.runModal() == .OK { add(panel.urls) }
    }

    func clear() { entries = []; rows = []; listings = [:]; notice = nil; lastError = nil }

    func remove(rowID: Int) {
        guard rows.indices.contains(rowID) else { return }
        let url = rows[rowID].entry.url
        entries.removeAll { $0.url == url }
        refreshPreview()
    }

    private func reloadListings() {
        var l: [String: Set<String>] = [:]
        for dir in Set(entries.map { $0.url.deletingLastPathComponent().path }) {
            l[dir] = Set((try? FileManager.default.contentsOfDirectory(atPath: dir)) ?? [])
        }
        listings = l
    }

    func refreshPreview() {
        guard let module else { return }
        let items = entries.map {
            RenameItem(name: $0.url.lastPathComponent, isDirectory: $0.isDirectory, directory: $0.url.deletingLastPathComponent().path)
        }
        do {
            let results = try RenameEngine.preview(items, options: module.config.options, existingNames: listings)
            regexError = nil
            rows = zip(entries, results).enumerated().map { RenamePreviewRow(id: $0.offset, entry: $0.element.0, result: $0.element.1) }
        } catch let e as RenameEngineError {
            regexError = e.description
            rows = entries.enumerated().map {
                RenamePreviewRow(id: $0.offset, entry: $0.element,
                                 result: RenameResult(original: $0.element.url.lastPathComponent, renamed: $0.element.url.lastPathComponent, status: .unchanged))
            }
        } catch {
            regexError = error.localizedDescription
        }
    }

    func apply(window: NSWindow?) {
        // Re-read the directories so a file created since the preview is detected.
        reloadListings()
        refreshPreview()
        guard regexError == nil else { return }
        let targets = rows.filter { $0.result.status == .willRename }
        guard !targets.isEmpty else { notice = "Nothing to rename."; return }
        let moves = targets.map {
            RenameExecutor.Move(from: $0.entry.url, to: $0.entry.url.deletingLastPathComponent().appendingPathComponent($0.result.renamed))
        }
        let skipped = rows.filter {
            if case .invalid = $0.result.status { return true }
            if case .conflict = $0.result.status { return true }
            return false
        }.count
        do {
            try RenameExecutor().perform(moves, deepestFirst: true)
        } catch {
            lastError = (error as? RenameExecutor.Failure)?.description ?? error.localizedDescription
            Log.error("powerRename: batch of \(moves.count) failed: \(lastError ?? "")")
            reloadListings(); refreshPreview()
            return
        }
        undoBatch = moves
        lastError = nil
        entries = Self.remap(entries, by: moves, deepestFirst: true)
        reloadListings()
        refreshPreview()
        notice = "Renamed \(moves.count) item\(moves.count == 1 ? "" : "s")" + (skipped > 0 ? "; \(skipped) skipped (invalid or conflicting)." : ".")
        Log.info("powerRename: renamed \(moves.count) items")
        HUD.show("Renamed \(moves.count) item\(moves.count == 1 ? "" : "s")", symbol: "character.cursor.ibeam")
    }

    func undo() {
        guard !undoBatch.isEmpty else { return }
        let inverse = undoBatch.map { RenameExecutor.Move(from: $0.to, to: $0.from) }
        do {
            try RenameExecutor().perform(inverse, deepestFirst: false)
        } catch {
            lastError = "Undo failed: " + ((error as? RenameExecutor.Failure)?.description ?? error.localizedDescription)
            Log.error("powerRename: undo failed")
            return
        }
        entries = Self.remap(entries, by: inverse, deepestFirst: false)
        undoBatch = []
        lastError = nil
        reloadListings()
        refreshPreview()
        notice = "Restored \(inverse.count) name\(inverse.count == 1 ? "" : "s")."
    }

    /// Updates entry URLs after renames, including items inside renamed folders.
    static func remap(_ entries: [RenameEntry], by moves: [RenameExecutor.Move], deepestFirst: Bool) -> [RenameEntry] {
        let ordered = moves.sorted {
            let a = $0.from.pathComponents.count, b = $1.from.pathComponents.count
            return deepestFirst ? a > b : a < b
        }
        var paths = entries.map(\.url.path)
        for m in ordered {
            let from = m.from.path, to = m.to.path
            for i in paths.indices {
                if paths[i] == from { paths[i] = to }
                else if paths[i].hasPrefix(from + "/") { paths[i] = to + paths[i].dropFirst(from.count) }
            }
        }
        return zip(entries, paths).map { RenameEntry(url: URL(fileURLWithPath: $0.1, isDirectory: $0.0.isDirectory), isDirectory: $0.0.isDirectory) }
    }
}

// MARK: - Window

private struct PowerRenameWindowView: View {
    @ObservedObject var module: PowerRenameModule
    @ObservedObject var session: PowerRenameSession
    @State private var dropTargeted = false

    private var o: Binding<RenameOptions> { $module.config.options }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(alignment: .top, spacing: 16) {
                VStack(alignment: .leading, spacing: 8) {
                    TextField("Search for", text: o.search).textFieldStyle(.roundedBorder)
                    TextField(module.config.options.enumerate ? "Replace with (use ${n} for the counter)" : "Replace with", text: o.replace)
                        .textFieldStyle(.roundedBorder)
                    if let err = session.regexError {
                        Label(err, systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.red)
                    }
                    HStack(spacing: 14) {
                        Toggle("Regular expressions", isOn: o.useRegex)
                        Toggle("Case sensitive", isOn: o.caseSensitive)
                        Toggle("Match all occurrences", isOn: o.matchAll)
                    }
                    HStack(spacing: 14) {
                        Toggle("Files", isOn: o.includeFiles)
                        Toggle("Folders", isOn: o.includeFolders)
                        Toggle("Add folder contents", isOn: $module.config.includeFolderContents)
                            .help("When adding a folder, also add the items directly inside it (not recursive).")
                    }
                }
                VStack(alignment: .leading, spacing: 8) {
                    Picker("Apply to", selection: o.scope) { ForEach(RenameScope.allCases) { Text($0.label).tag($0) } }
                        .frame(width: 260)
                    Picker("Text format", selection: o.format) { ForEach(RenameTextFormat.allCases) { Text($0.label).tag($0) } }
                        .frame(width: 260)
                    Toggle("Enumerate items (${n})", isOn: o.enumerate)
                    if module.config.options.enumerate {
                        HStack(spacing: 8) {
                            Text("Start"); TextField("", value: o.counterStart, format: .number.grouping(.never)).frame(width: 60)
                            Text("Step"); TextField("", value: o.counterStep, format: .number.grouping(.never)).frame(width: 50)
                            Text("Digits"); Stepper("\(module.config.options.counterPadding)", value: o.counterPadding, in: 0...RenameOptions.maxPadding)
                        }
                        .textFieldStyle(.roundedBorder)
                    }
                }
            }

            previewTable

            HStack {
                Button("Add Files or Folders…") { session.choose() }
                Button("Clear") { session.clear() }.disabled(session.entries.isEmpty)
                Button("Undo Last Rename") { session.undo() }.disabled(session.undoBatch.isEmpty)
                Spacer()
                if let notice = session.notice { Text(notice).font(.callout).foregroundStyle(.secondary).lineLimit(2) }
                Button("Rename \(session.willRenameCount) Item\(session.willRenameCount == 1 ? "" : "s")") { session.apply(window: module.window) }
                    .keyboardShortcut(.defaultAction)
                    .disabled(session.willRenameCount == 0 || session.regexError != nil)
            }
            if let err = session.lastError {
                Text(err).font(.callout).foregroundStyle(.red).textSelection(.enabled)
            }
        }
        .padding(16)
        .frame(minWidth: 760, minHeight: 520)
    }

    private var previewTable: some View {
        ZStack {
            if session.rows.isEmpty {
                VStack(spacing: 6) {
                    Image(systemName: "doc.on.doc").font(.largeTitle).foregroundStyle(.secondary)
                    Text("Drop files or folders here").foregroundStyle(.secondary)
                }
                .frame(maxWidth: .infinity, maxHeight: .infinity)
                .overlay(RoundedRectangle(cornerRadius: 8).strokeBorder(
                    dropTargeted ? BrandingStore.shared.accentColor : Color(nsColor: .separatorColor),
                    style: StrokeStyle(lineWidth: dropTargeted ? 2 : 1, dash: [5])))
            } else {
                Table(session.rows) {
                    TableColumn("Original") { row in
                        HStack(spacing: 6) {
                            Image(nsImage: NSWorkspace.shared.icon(forFile: row.entry.url.path)).resizable().frame(width: 16, height: 16)
                            Text(row.result.original).lineLimit(1).truncationMode(.middle)
                        }
                        .help(row.entry.url.path)
                        .contextMenu { Button("Remove from List") { session.remove(rowID: row.id) } }
                    }
                    TableColumn("Renamed") { row in
                        Text(row.result.renamed).lineLimit(1).truncationMode(.middle)
                            .foregroundStyle(row.result.status == .willRename ? Color.primary : Color.secondary)
                    }
                    TableColumn("Status") { row in
                        StatusLabel(status: row.result.status)
                    }.width(min: 120, ideal: 190)
                }
                .overlay(RoundedRectangle(cornerRadius: 4).strokeBorder(dropTargeted ? BrandingStore.shared.accentColor : .clear, lineWidth: 2))
            }
        }
        .frame(minHeight: 260)
        .dropDestination(for: URL.self) { urls, _ in
            session.add(urls)
            return true
        } isTargeted: { dropTargeted = $0 }
    }
}

private struct StatusLabel: View {
    let status: RenameStatus
    var body: some View {
        switch status {
        case .unchanged: Text("Unchanged").foregroundStyle(.secondary)
        case .excluded: Text("Excluded").foregroundStyle(.secondary)
        case .willRename: Label("Will rename", systemImage: "arrow.right.circle.fill").foregroundStyle(.green)
        case .invalid(let r): Label("Invalid: \(r)", systemImage: "xmark.octagon.fill").foregroundStyle(.red).help(r)
        case .conflict(let r): Label("Conflict: \(r)", systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).help(r)
        }
    }
}

// MARK: - Settings page

private struct PowerRenameSettingsView: View {
    @ObservedObject var module: PowerRenameModule

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "PowerRename", footer: "Also available in Finder: select files, then right-click › Services › Rename with PowerMac.") {
                HStack {
                    Button("Open PowerRename") { module.open(with: []) }.disabled(!module.active)
                    if !module.active { Text("Turn the module on to use it.").font(.caption).foregroundStyle(.secondary) }
                }
                SettingRow(label: "Shortcut", detail: "Opens the PowerRename window.") { HotkeyRecorder(hotkey: $module.config.hotkey) }
                SettingRow(label: "Remember search & replace text", detail: "Off: the text fields start empty each launch.") {
                    Toggle("", isOn: $module.config.rememberText).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Add folder contents", detail: "When a folder is added, also add the items directly inside it (not recursive, hidden files skipped).") {
                    Toggle("", isOn: $module.config.includeFolderContents).labelsHidden().toggleStyle(.switch)
                }
            }
            SettingsSection(title: "How it works") {
                Text("Renames happen in two steps through temporary names in the same folder, so swapping names works and nothing is ever overwritten. If any rename fails, the whole batch is put back. Names are compared case-insensitively, like the default APFS volume format. Invalid names (empty, “.”, “..”, containing “/”, “:” or longer than 255 bytes) and conflicts are skipped.")
                    .font(.callout).foregroundStyle(.secondary).fixedSize(horizontal: false, vertical: true)
            }
        }
    }
}
