import AppKit
import CryptoKit
import PowerMacCore
import SwiftUI

/// Edits /etc/hosts. Reading is unprivileged; saving writes a temp file and asks
/// macOS for administrator rights (the user types their password into the
/// system prompt — PowerMac never sees it) to copy it into place.
@MainActor
final class HostsEditorModule: ObservableObject, PowerModule {
    let id = "hostsEditor"
    let name = "Hosts File Editor"
    let symbol = "network"
    let summary = "View and edit /etc/hosts safely: toggle, add and comment entries, with validation, automatic backups and DNS cache flush."
    let category = ModuleCategory.system

    nonisolated static let hostsPath = "/etc/hosts"
    nonisolated static let maxBackups = 20

    struct Config: Codable, Equatable {
        var unlockSystemEntries = false
    }

    @Published var config: Config { didSet { SettingsStore.save(config, key: "hostsEditor.config") } }
    @Published var file = HostsFile() { didSet { recomputeDirty() } }
    @Published private(set) var loadedText = ""
    @Published private(set) var isDirty = false
    @Published private(set) var loadError: String?
    @Published var status: (text: String, isError: Bool)?
    @Published private(set) var isSaving = false
    @Published private(set) var hasLoaded = false

    init() {
        config = SettingsStore.load(Config.self, key: "hostsEditor.config") ?? Config()
    }

    func start() { if !hasLoaded { reload() } }
    /// Nothing system-wide is held (no hotkeys, monitors or processes).
    func stop() {}

    var quickActions: [QuickAction] {
        [QuickAction(title: "Open Hosts Backups", symbol: "clock.arrow.circlepath") { [weak self] in self?.openBackupsFolder() }]
    }

    func makeSettingsView() -> AnyView { AnyView(HostsEditorView(module: self)) }

    private func recomputeDirty() { isDirty = file.serialized() != loadedText }

    // MARK: Loading

    static func readHostsText() throws -> String {
        let url = URL(fileURLWithPath: hostsPath)
        let attrs = try FileManager.default.attributesOfItem(atPath: hostsPath)
        if let size = attrs[.size] as? Int, size > HostsFile.maxBytes {
            throw HostsEditorError.tooLarge
        }
        let data = try Data(contentsOf: url)
        guard let text = String(data: data, encoding: .utf8) else { throw HostsEditorError.notUTF8 }
        return text
    }

    func reload() {
        do {
            let text = try Self.readHostsText()
            loadedText = text
            file = HostsFile(parsing: text)
            loadError = nil
            hasLoaded = true
        } catch {
            loadError = "Could not read \(Self.hostsPath): \(error.localizedDescription)"
            Log.error("hosts read failed: \(error.localizedDescription)")
        }
    }

    func revert() {
        file = HostsFile(parsing: loadedText)
        status = ("Changes discarded.", false)
    }

    // MARK: Editing

    func canModify(_ e: HostsEntry) -> Bool { !e.isSystem || config.unlockSystemEntries }

    func setActive(_ id: UUID, _ on: Bool) {
        guard var e = file.entry(id: id), canModify(e) else { return }
        e.isActive = on
        file.update(e)
    }

    func upsert(_ e: HostsEntry) {
        if !file.update(e) { file.append(e) }
    }

    func delete(_ ids: Set<UUID>) {
        let allowed = Set(file.entries.filter { ids.contains($0.id) && canModify($0) }.map(\.id))
        file.remove(ids: allowed)
        if allowed.count < ids.count { status = ("System entries are locked and were not deleted.", true) }
    }

    func duplicate(_ ids: Set<UUID>) {
        for e in file.entries where ids.contains(e.id) {
            var copy = e.duplicated()
            if e.isSystem { copy.isActive = false } // never create a second active localhost line by accident
            file.insert(copy, after: e.id)
        }
    }

    // MARK: Saving

    func save() {
        guard !isSaving else { return }
        let errors = file.validate()
        guard errors.isEmpty else {
            status = ("Not saved — fix \(errors.count) problem\(errors.count == 1 ? "" : "s"): \(errors[0].message)", true)
            return
        }
        // Someone else (another editor, a VPN client, Docker) may have changed the file since we loaded it.
        if let current = try? Self.readHostsText(), current != loadedText {
            let alert = NSAlert()
            alert.messageText = "The hosts file changed on disk"
            alert.informativeText = "Another program modified \(Self.hostsPath) after PowerMac loaded it. Overwrite those changes with yours, or reload and lose your edits?"
            alert.addButton(withTitle: "Cancel")
            alert.addButton(withTitle: "Overwrite")
            alert.addButton(withTitle: "Reload")
            switch alert.runModal() {
            case .alertSecondButtonReturn: break
            case .alertThirdButtonReturn: reload(); status = ("Reloaded from disk.", false); return
            default: return
            }
        }
        let content = file.serialized()
        install(content, successMessage: "Saved and DNS cache flushed.")
    }

    /// Validates nothing itself — callers do. Backs up, privileged-installs, verifies.
    /// The admin prompt runs in a background task so the UI (and every PowerMac
    /// hotkey, including Keyboard Manager's emergency pause) stays responsive.
    private func install(_ content: String, successMessage: String) {
        isSaving = true
        status = ("Waiting for administrator approval…", false)
        Task.detached(priority: .userInitiated) {
            let result: Result<Void, Error>
            do { try Self.installPrivileged(content); result = .success(()) } catch { result = .failure(error) }
            await MainActor.run { [weak self] in self?.finishInstall(result, content: content, successMessage: successMessage) }
        }
    }

    private func finishInstall(_ result: Result<Void, Error>, content: String, successMessage: String) {
        isSaving = false
        switch result {
        case .success:
            reload()
            if loadedText == content {
                status = (successMessage, false)
                Log.info("hosts file saved")
            } else {
                status = ("Save reported success but the file on disk differs from what was written. Reloaded the current file.", true)
                Log.error("hosts verify mismatch after save")
            }
        case .failure(HostsEditorError.cancelled):
            status = ("Save cancelled — the hosts file was not changed.", false)
        case .failure(let error):
            status = ("Save failed: \(error.localizedDescription)", true)
            Log.error("hosts save failed: \(error.localizedDescription)")
        }
    }

    /// Installs `content` as /etc/hosts with the user's admin approval.
    ///
    /// The unprivileged temp file can be swapped by other same-user code while the
    /// password prompt is up, so root never trusts it: the script copies it into a
    /// root-only (umask 077) staging file inside /private/etc, verifies that copy's
    /// SHA-256 equals the hash PowerMac computed from `content` before prompting,
    /// and only then fixes ownership/mode and renames it over /etc/hosts (atomic on
    /// the same volume). Any mismatch deletes the staging file and fails.
    nonisolated static func installPrivileged(_ content: String) throws {
        let fm = FileManager.default
        let data = Data(content.utf8)
        let expectedHash = SHA256Hex.digest(data)
        let tmp = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("powermac-hosts-\(UUID().uuidString)")
        // The path is embedded in an AppleScript string literal; we generate it,
        // but refuse anything that could break out of the literal regardless.
        let path = tmp.path
        guard !path.contains("\""), !path.contains("\\"), !path.unicodeScalars.contains(where: { $0.value < 0x20 }) else {
            throw HostsEditorError.unsafeTempPath
        }
        try data.write(to: tmp, options: [.atomic])
        defer { try? fm.removeItem(at: tmp) }
        try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: path)

        try backupCurrent()

        // expectedHash is 64 hex chars (no quoting needed); $s comes from mktemp (no spaces).
        let shell = "umask 077; s=$(/usr/bin/mktemp /private/etc/hosts.powermac.XXXXXX) || exit 1; " +
            "/bin/cat \" & quoted form of \"\(path)\" & \" > $s && " +
            "[ $(/usr/bin/shasum -a 256 $s | /usr/bin/cut -d ' ' -f 1) = \(expectedHash) ] && " +
            "/usr/sbin/chown root:wheel $s && /bin/chmod 644 $s && /bin/mv -f $s /private/etc/hosts && " +
            "/usr/bin/dscacheutil -flushcache && /usr/bin/killall -HUP mDNSResponder || { /bin/rm -f $s; exit 1; }"
        let source = "do shell script \"" + shell + "\" with administrator privileges"

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: "/usr/bin/osascript")
        proc.arguments = ["-e", source]
        let errPipe = Pipe()
        proc.standardError = errPipe
        proc.standardOutput = FileHandle.nullDevice
        do { try proc.run() } catch { throw HostsEditorError.scriptFailed("could not start osascript: \(error.localizedDescription)") }
        let errData = errPipe.fileHandleForReading.readDataToEndOfFile()
        proc.waitUntilExit()
        guard proc.terminationStatus == 0 else {
            let msg = String(data: errData, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            if msg.contains("(-128)") { throw HostsEditorError.cancelled }
            throw HostsEditorError.scriptFailed(msg.isEmpty ? "administrator script failed (exit \(proc.terminationStatus))" : msg)
        }
    }

    // MARK: Backups

    nonisolated static var backupsDirectory: URL {
        let base = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first
            ?? URL(fileURLWithPath: NSHomeDirectory()).appendingPathComponent("Library/Application Support")
        return base.appendingPathComponent("PowerMac/hosts-backups", isDirectory: true)
    }

    /// ISO 8601 basic format (no colons, which Finder shows as "/"), UTC, so names sort chronologically.
    nonisolated private static func backupName(_ date: Date) -> String {
        let f = ISO8601DateFormatter()
        f.timeZone = TimeZone(identifier: "UTC")
        f.formatOptions = [.withYear, .withMonth, .withDay, .withTime, .withTimeZone]
        return "hosts-\(f.string(from: date))"
    }

    nonisolated static func backupCurrent() throws {
        let fm = FileManager.default
        let dir = backupsDirectory
        try fm.createDirectory(at: dir, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let data = try Data(contentsOf: URL(fileURLWithPath: hostsPath))
        let base = backupName(Date())
        var url = dir.appendingPathComponent(base + ".bak")
        var n = 2
        while fm.fileExists(atPath: url.path) { url = dir.appendingPathComponent("\(base)-\(n).bak"); n += 1 }
        try data.write(to: url, options: [.atomic])
        pruneBackups()
    }

    nonisolated static func listBackups() -> [URL] {
        let fm = FileManager.default
        let items = (try? fm.contentsOfDirectory(at: backupsDirectory, includingPropertiesForKeys: nil)) ?? []
        return items.filter { $0.lastPathComponent.hasPrefix("hosts-") && $0.pathExtension == "bak" }
            .sorted { $0.lastPathComponent > $1.lastPathComponent }
    }

    nonisolated private static func pruneBackups() {
        for old in listBackups().dropFirst(maxBackups) {
            do { try FileManager.default.removeItem(at: old) } catch { Log.error("hosts backup prune failed: \(error.localizedDescription)") }
        }
    }

    func openBackupsFolder() {
        do {
            try FileManager.default.createDirectory(at: Self.backupsDirectory, withIntermediateDirectories: true)
            NSWorkspace.shared.open(Self.backupsDirectory)
        } catch {
            HUD.show("Could not open backups folder", symbol: "exclamationmark.triangle.fill")
            Log.error("open backups failed: \(error.localizedDescription)")
        }
    }

    func restoreBackup() {
        let panel = NSOpenPanel()
        panel.directoryURL = Self.backupsDirectory
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.message = "Choose a hosts backup to restore"
        guard panel.runModal() == .OK, let picked = panel.url else { return }
        // Only our own backups: no symlinks, must live directly in the backups folder.
        let dir = Self.backupsDirectory.resolvingSymlinksInPath().standardizedFileURL
        let resolved = picked.resolvingSymlinksInPath().standardizedFileURL
        guard resolved.deletingLastPathComponent().path == dir.path, resolved.pathExtension == "bak",
              (try? picked.resourceValues(forKeys: [.isSymbolicLinkKey]).isSymbolicLink) != true else {
            status = ("Choose a .bak file from the PowerMac hosts-backups folder.", true)
            return
        }
        let text: String
        do {
            let data = try Data(contentsOf: resolved)
            guard data.count <= HostsFile.maxBytes, let s = String(data: data, encoding: .utf8), !s.contains("\0") else {
                status = ("That backup is not a readable text hosts file.", true)
                return
            }
            text = s
        } catch {
            status = ("Could not read backup: \(error.localizedDescription)", true)
            return
        }
        let parsed = HostsFile(parsing: text)
        let hasLocalhost = parsed.entries.contains { $0.isActive && $0.hostnames.contains("localhost") }
        let alert = NSAlert()
        alert.messageText = "Restore \(resolved.lastPathComponent)?"
        alert.informativeText = "It has \(parsed.entries.count) entries. The current hosts file is backed up first."
            + (hasLocalhost ? "" : "\n\nWarning: this backup has no active localhost entry.")
            + (isDirty ? "\n\nYour unsaved edits will be discarded." : "")
        alert.addButton(withTitle: "Restore")
        alert.addButton(withTitle: "Cancel")
        guard alert.runModal() == .alertFirstButtonReturn else { return }
        install(text, successMessage: "Backup restored and DNS cache flushed.")
    }
}

enum HostsEditorError: LocalizedError {
    case tooLarge, notUTF8, cancelled, unsafeTempPath, scriptFailed(String)
    var errorDescription: String? {
        switch self {
        case .tooLarge: return "The hosts file is larger than 16 MB."
        case .notUTF8: return "The hosts file is not UTF-8 text; editing it could corrupt it."
        case .cancelled: return "Cancelled."
        case .unsafeTempPath: return "The temporary file path contains unsafe characters."
        case .scriptFailed(let m): return m
        }
    }
}

// MARK: - Views

private struct EditingEntry: Identifiable {
    let id = UUID()
    var entry: HostsEntry
    let isNew: Bool
}

private struct HostsEditorView: View {
    @ObservedObject var module: HostsEditorModule
    @State private var filter = ""
    @State private var selection = Set<UUID>()
    @State private var editing: EditingEntry?

    private var rows: [HostsEntry] {
        let q = filter.trimmingCharacters(in: .whitespaces).lowercased()
        let all = module.file.entries
        guard !q.isEmpty else { return all }
        return all.filter {
            $0.address.lowercased().contains(q) || $0.comment.lowercased().contains(q)
                || $0.hostnames.contains { $0.lowercased().contains(q) }
        }
    }

    private var selectedEntries: [HostsEntry] { module.file.entries.filter { selection.contains($0.id) } }

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if let err = module.loadError {
                Label(err, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.red)
                Button("Try again") { module.reload() }
            }
            SettingsSection(title: "Entries", footer: "Inactive entries are written as comments. Locked entries (localhost, broadcasthost) keep macOS working; unlock them below only if you know why.") {
                toolbar
                table
                actionBar
                problems
            }
            SettingsSection(title: "Save") {
                HStack(spacing: 10) {
                    if module.isDirty {
                        Label("Unsaved changes", systemImage: "circle.fill").foregroundStyle(.orange).font(.callout)
                    } else {
                        Label("No changes", systemImage: "checkmark.circle").foregroundStyle(.secondary).font(.callout)
                    }
                    Spacer()
                    Button("Reload from disk") { module.reload(); selection = [] }
                        .disabled(module.isDirty)
                        .help(module.isDirty ? "Revert first to discard your edits." : "Re-read /etc/hosts.")
                    Button("Revert") { module.revert(); selection = [] }.disabled(!module.isDirty)
                    Button("Save…") { module.save() }
                        .keyboardShortcut("s", modifiers: .command)
                        .buttonStyle(.borderedProminent)
                        .disabled(!module.isDirty || module.isSaving || !module.file.validate().isEmpty)
                }
                if let s = module.status {
                    Text(s.text).font(.callout).foregroundStyle(s.isError ? Color.red : Color.secondary)
                }
                Text("Saving asks macOS for an administrator password in the system dialog (PowerMac never sees it), backs up the current file, then flushes the DNS cache.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            SettingsSection(title: "Backups", footer: "The last \(HostsEditorModule.maxBackups) versions are kept in ~/Library/Application Support/PowerMac/hosts-backups.") {
                HStack {
                    Button("Open backups folder") { module.openBackupsFolder() }
                    Button("Restore backup…") { module.restoreBackup() }.disabled(module.isSaving)
                    Spacer()
                }
                SettingRow(label: "Unlock system entries", detail: "Allows editing, disabling and deleting localhost / broadcasthost.") {
                    Toggle("", isOn: $module.config.unlockSystemEntries).labelsHidden().toggleStyle(.switch)
                }
            }
        }
        .sheet(item: $editing) { item in
            HostsEntryEditor(item: item) { saved in
                module.upsert(saved)
                selection = [saved.id]
                editing = nil
            } onCancel: { editing = nil }
        }
    }

    private var toolbar: some View {
        HStack {
            Image(systemName: "magnifyingglass").foregroundStyle(.secondary)
            TextField("Filter by address, hostname or comment", text: $filter).textFieldStyle(.roundedBorder)
            Text("\(rows.count) of \(module.file.entries.count)").font(.caption).foregroundStyle(.secondary).monospacedDigit()
        }
    }

    private var table: some View {
        Table(rows, selection: $selection) {
            TableColumn("On") { e in
                Toggle("", isOn: Binding(get: { e.isActive }, set: { module.setActive(e.id, $0) }))
                    .labelsHidden()
                    .disabled(!module.canModify(e))
                    .help(e.isActive ? "Active" : "Inactive (commented out)")
            }.width(34)
            TableColumn("") { e in
                if e.isSystem {
                    Image(systemName: module.config.unlockSystemEntries ? "lock.open" : "lock.fill")
                        .foregroundStyle(.secondary).help("System entry")
                }
            }.width(18)
            TableColumn("Address") { e in
                Text(e.address).font(.system(.body, design: .monospaced)).foregroundStyle(e.isActive ? .primary : .secondary)
            }.width(min: 110, ideal: 150)
            TableColumn("Hosts") { e in
                Text(e.hostnames.joined(separator: " ")).foregroundStyle(e.isActive ? .primary : .secondary).lineLimit(1)
            }.width(min: 140, ideal: 240)
            TableColumn("Comment") { e in
                Text(e.comment).foregroundStyle(.secondary).lineLimit(1)
            }
        }
        .contextMenu(forSelectionType: UUID.self) { ids in
            Button("Edit…") { edit(ids) }.disabled(ids.count != 1)
            Button("Duplicate") { module.duplicate(ids) }
            Button("Delete", role: .destructive) { module.delete(ids); selection.subtract(ids) }
        } primaryAction: { ids in edit(ids) }
        .frame(minHeight: 260, idealHeight: 340)
    }

    private var actionBar: some View {
        HStack {
            Button { editing = EditingEntry(entry: HostsEntry(address: "127.0.0.1", hostnames: []), isNew: true) } label: {
                Label("Add", systemImage: "plus")
            }
            Button("Edit…") { edit(selection) }
                .disabled(selection.count != 1 || !(selectedEntries.first.map(module.canModify) ?? false))
            Button("Duplicate") { module.duplicate(selection) }.disabled(selection.isEmpty)
            Button("Delete", role: .destructive) { module.delete(selection); selection = [] }
                .disabled(selectedEntries.isEmpty || !selectedEntries.contains(where: module.canModify))
            Spacer()
        }
    }

    @ViewBuilder private var problems: some View {
        let errors = module.file.validate()
        if !errors.isEmpty {
            ForEach(Array(errors.prefix(5).enumerated()), id: \.offset) { _, e in
                Label(e.message, systemImage: "xmark.octagon.fill").foregroundStyle(.red).font(.caption)
            }
        }
        let dups = module.file.duplicateActiveHostnames()
        if !dups.isEmpty {
            Label("Mapped more than once: \(dups.prefix(6).joined(separator: ", "))\(dups.count > 6 ? "…" : ""). The first matching line wins.",
                  systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange).font(.caption)
        }
        let unparsed = module.file.unparsedMappingLines.count
        if unparsed > 0 {
            Label("\(unparsed) line\(unparsed == 1 ? "" : "s") could not be parsed (invalid address or hostname) and will be kept exactly as-is.",
                  systemImage: "info.circle").foregroundStyle(.secondary).font(.caption)
        }
    }

    private func edit(_ ids: Set<UUID>) {
        guard ids.count == 1, let id = ids.first, let e = module.file.entry(id: id) else { return }
        guard module.canModify(e) else { module.status = ("System entries are locked. Turn on “Unlock system entries” to edit them.", true); return }
        editing = EditingEntry(entry: e, isNew: false)
    }
}

private struct HostsEntryEditor: View {
    let item: EditingEntry
    let onSave: (HostsEntry) -> Void
    let onCancel: () -> Void
    @State private var address = ""
    @State private var hosts = ""
    @State private var comment = ""
    @State private var active = true
    @State private var loaded = false

    private var candidate: HostsEntry {
        var e = item.entry
        e.address = address.trimmingCharacters(in: .whitespaces)
        e.hostnames = HostsFile.splitHostnames(hosts).map(HostsFile.normalizeHostname)
        e.comment = comment.trimmingCharacters(in: .whitespaces)
        e.isActive = active
        return e
    }

    var body: some View {
        let errors = HostsFile.validate(candidate)
        VStack(alignment: .leading, spacing: 12) {
            Text(item.isNew ? "Add Entry" : "Edit Entry").font(.headline)
            Grid(alignment: .leading, horizontalSpacing: 10, verticalSpacing: 10) {
                GridRow {
                    Text("Address")
                    TextField("127.0.0.1 or ::1", text: $address).textFieldStyle(.roundedBorder).font(.system(.body, design: .monospaced))
                }
                GridRow {
                    Text("Hosts")
                    TextField("example.test www.example.test", text: $hosts).textFieldStyle(.roundedBorder)
                }
                GridRow {
                    Text("Comment")
                    TextField("Optional", text: $comment).textFieldStyle(.roundedBorder)
                }
                GridRow {
                    Text("")
                    Toggle("Active", isOn: $active)
                }
            }
            if !errors.isEmpty && (!address.isEmpty || !hosts.isEmpty) {
                ForEach(Array(errors.enumerated()), id: \.offset) { _, e in
                    Label(e.message, systemImage: "xmark.octagon.fill").foregroundStyle(.red).font(.caption)
                }
            }
            HStack {
                Spacer()
                Button("Cancel", action: onCancel).keyboardShortcut(.cancelAction)
                Button(item.isNew ? "Add" : "Done") { onSave(candidate) }
                    .keyboardShortcut(.defaultAction)
                    .disabled(!errors.isEmpty)
            }
        }
        .padding(20)
        .frame(width: 460)
        .onAppear {
            guard !loaded else { return }
            loaded = true
            address = item.entry.address
            hosts = item.entry.hostnames.joined(separator: " ")
            comment = item.entry.comment
            active = item.entry.isActive
        }
    }
}

/// Lowercase hex SHA-256, matching `shasum -a 256` output.
enum SHA256Hex {
    static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }
}
