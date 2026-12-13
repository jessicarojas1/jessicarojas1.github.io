import AppKit
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

/// Hotkey → floating panel of clipboard transforms. The chosen result replaces
/// the clipboard (plain text) and is optionally pasted into the previous app.
@MainActor
final class AdvancedPasteModule: ObservableObject, PowerModule {
    let id = "advancedPaste"
    let name = "Advanced Paste"
    let symbol = "doc.on.clipboard"
    let summary = "Paste clipboard text as plain text, Markdown, JSON, changed case, encoded or decoded — or transform it with a local Ollama model."
    let category = ModuleCategory.productivity
    /// Accessibility is only needed for "Paste automatically" (synthesizing ⌘V),
    /// so the settings page shows that banner next to the toggle instead of
    /// declaring it module-wide (which showed it twice, or when not needed).
    let permissions: [PermissionKind] = []

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_V, [.control, .option])
        var autoPaste = false
        var aiEnabled = false
        var aiEndpoint = OllamaRules.defaultEndpoint
        var aiModel = OllamaRules.defaultModel
        var aiTimeout = OllamaRules.defaultTimeout
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "advancedPaste.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
        }
    }

    private var active = false
    private var panel: AdvancedPastePanel?
    private var panelModel: AdvancedPastePanelModel?
    private var keyMonitor: Any?
    private var resignObserver: NSObjectProtocol?
    private var previousApp: NSRunningApplication?
    private var aiTask: Task<Void, Never>?
    private var pasteWork: DispatchWorkItem?

    init() {
        config = SettingsStore.load(Config.self, key: "advancedPaste.config") ?? Config()
    }

    func start() { active = true; registerHotkey() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        pasteWork?.cancel()
        pasteWork = nil
        dismiss(restoreFocus: false)
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.toggle() }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "Advanced Paste", symbol: symbol) { [weak self] in self?.show() }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Open Advanced Paste", hotkey: config.hotkey)] }

    func makeSettingsView() -> AnyView { AnyView(AdvancedPasteSettingsView(module: self)) }

    // MARK: Panel lifecycle

    func toggle() { panel == nil ? show() : dismiss(restoreFocus: true) }

    func show() {
        guard panel == nil else { panel?.makeKeyAndOrderFront(nil); return }
        let pb = NSPasteboard.general
        let text = pb.string(forType: .string) ?? ""
        let html = pb.data(forType: .html).flatMap { String(data: $0, encoding: .utf8) ?? String(data: $0, encoding: .utf16) }
        guard !text.isEmpty || !(html ?? "").isEmpty else {
            HUD.show("Clipboard has no text", symbol: "doc.on.clipboard")
            return
        }
        let front = NSWorkspace.shared.frontmostApplication
        previousApp = front?.processIdentifier == ProcessInfo.processInfo.processIdentifier ? nil : front

        let model = AdvancedPastePanelModel(text: text, html: html, aiEnabled: config.aiEnabled,
                                            aiIsRemote: config.aiEnabled && !OllamaRules.isLoopback(endpoint: config.aiEndpoint))
        model.onChoose = { [weak self] row in self?.choose(row) }
        model.onRunAI = { [weak self] in self?.runAI() }
        model.onCancelAI = { [weak self] in self?.cancelAI() }
        model.onUseAI = { [weak self] in self?.useAIResult() }
        model.onClose = { [weak self] in self?.dismiss(restoreFocus: true) }
        panelModel = model

        let size = NSSize(width: 440, height: 540)
        let p = AdvancedPastePanel(contentRect: NSRect(origin: .zero, size: size))
        let host = NSHostingView(rootView: AdvancedPastePanelView(model: model))
        host.frame = NSRect(origin: .zero, size: size)
        host.autoresizingMask = [.width, .height]
        p.contentView = host
        p.setFrameOrigin(Self.origin(for: size))
        panel = p

        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self, let panel = self.panel, event.window === panel else { return event }
            return self.handleKey(event) ? nil : event
        }
        resignObserver = NotificationCenter.default.addObserver(forName: NSWindow.didResignKeyNotification, object: p, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                // Clicking elsewhere closes the panel; focus already moved, so don't steal it back.
                guard let self, self.panel != nil, NSApp.modalWindow == nil else { return }
                self.dismiss(restoreFocus: false)
            }
        }
        NSApp.activate(ignoringOtherApps: true)
        p.makeKeyAndOrderFront(nil)
    }

    /// Near the mouse, clamped to the visible frame of the screen under it.
    private static func origin(for size: NSSize) -> NSPoint {
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main
        let vf = screen?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        var x = mouse.x + 12
        var y = mouse.y - size.height - 12
        x = min(max(vf.minX + 8, x), vf.maxX - size.width - 8)
        y = min(max(vf.minY + 8, y), vf.maxY - size.height - 8)
        return NSPoint(x: x, y: y)
    }

    func dismiss(restoreFocus: Bool) {
        cancelAI()
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
        if let resignObserver { NotificationCenter.default.removeObserver(resignObserver) }
        resignObserver = nil
        panel?.orderOut(nil)
        panel?.contentView = nil
        panel = nil
        panelModel = nil
        if restoreFocus { previousApp?.activate() }
    }

    /// Returns true when the key was consumed.
    private func handleKey(_ event: NSEvent) -> Bool {
        guard let model = panelModel else { return false }
        let code = Int(event.keyCode)
        if model.aiEditing {
            // The instruction field owns typing; Return is handled by its onSubmit.
            if code == kVK_Escape {
                if model.aiRunning { cancelAI() } else { model.aiEditing = false; model.aiError = nil }
                return true
            }
            return false
        }
        switch code {
        case kVK_Escape: dismiss(restoreFocus: true); return true
        case kVK_UpArrow: model.move(-1); return true
        case kVK_DownArrow: model.move(1); return true
        case kVK_Return, kVK_ANSI_KeypadEnter: choose(model.selected); return true
        default: break
        }
        let mods = event.modifierFlags.intersection([.command, .option, .control])
        if mods.isEmpty, let ch = event.charactersIgnoringModifiers, let n = Int(ch), (1...9).contains(n), n <= model.rows.count {
            model.selected = n - 1
            choose(n - 1)
            return true
        }
        return false
    }

    private func choose(_ index: Int) {
        guard let model = panelModel, model.rows.indices.contains(index) else { return }
        switch model.rows[index] {
        case .ai:
            model.selected = index
            model.aiEditing = true
        case .transform(let kind):
            switch model.result(for: kind) {
            case .success(let s): deliver(s)
            case .failure(let e): model.selected = index; model.flashError = e.message
            }
        }
    }

    private func deliver(_ result: String) {
        Clipboard.copy(result)
        let target = previousApp
        let wantsPaste = config.autoPaste
        dismiss(restoreFocus: false)
        target?.activate()
        guard wantsPaste else { HUD.show("Copied — press ⌘V", symbol: "doc.on.clipboard"); return }
        guard PermissionKind.accessibility.isGranted else {
            HUD.show("Copied — press ⌘V (grant Accessibility for auto-paste)", symbol: "lock.shield")
            return
        }
        guard target != nil else { HUD.show("Copied — press ⌘V", symbol: "doc.on.clipboard"); return }
        // Give the target app a moment to become active before the keystroke lands.
        pasteWork?.cancel()
        let work = DispatchWorkItem { Self.postCommandV() }
        pasteWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.2, execute: work)
    }

    private static func postCommandV() {
        let src = CGEventSource(stateID: .combinedSessionState)
        guard let down = CGEvent(keyboardEventSource: src, virtualKey: CGKeyCode(kVK_ANSI_V), keyDown: true),
              let up = CGEvent(keyboardEventSource: src, virtualKey: CGKeyCode(kVK_ANSI_V), keyDown: false) else {
            Log.error("advancedPaste: could not create ⌘V events")
            HUD.show("Copied — press ⌘V", symbol: "doc.on.clipboard")
            return
        }
        down.flags = .maskCommand
        up.flags = .maskCommand
        down.post(tap: .cghidEventTap)
        up.post(tap: .cghidEventTap)
    }

    // MARK: AI (local Ollama)

    private func runAI() {
        guard let model = panelModel, !model.aiRunning else { return }
        model.aiError = nil
        model.aiResult = nil
        let url: URL
        let body: Data
        do {
            url = try OllamaRules.generateURL(endpoint: config.aiEndpoint)
            body = try OllamaRules.requestBody(model: config.aiModel, instruction: model.aiInstruction, text: model.sourceText)
        } catch {
            model.aiError = String(describing: error)
            return
        }
        var req = URLRequest(url: url)
        req.httpMethod = "POST"
        req.setValue("application/json", forHTTPHeaderField: "Content-Type")
        req.httpBody = body
        let timeout = min(max(config.aiTimeout, OllamaRules.timeoutRange.lowerBound), OllamaRules.timeoutRange.upperBound)
        req.timeoutInterval = timeout
        let session = SafeHTTP.makeSession(timeout: timeout)
        model.aiRunning = true
        model.aiRanInstruction = model.aiInstruction
        aiTask = Task { [weak self, weak model] in
            defer { session.invalidateAndCancel() }
            do {
                let (data, resp) = try await SafeHTTP.data(req, session: session, maxBytes: 1_048_576)
                try Task.checkCancellation()
                let status = resp?.statusCode ?? 0
                guard (200..<300).contains(status) else {
                    // Prefer Ollama's own {"error": "..."} message when present.
                    if case .server(let m)? = (Result { try OllamaRules.parseResponse(data) }.failure as? OllamaRules.ResponseError) {
                        throw OllamaRules.ResponseError.server(m)
                    }
                    throw AdvancedPasteAIError.http(status)
                }
                let text = try OllamaRules.parseResponse(data)
                model?.aiResult = text
            } catch is CancellationError {
                // User cancelled.
            } catch let e as URLError where e.code == .cancelled {
                // User cancelled.
            } catch let e as URLError {
                Log.error("advancedPaste: AI request failed (URLError \(e.code.rawValue))")
                model?.aiError = e.code == .timedOut ? "Timed out after \(Int(timeout)) s."
                    : e.code == .cannotConnectToHost ? "Could not connect. Is Ollama running (ollama serve)?"
                    : e.code == .appTransportSecurityRequiresSecureConnection ? "macOS blocked plain http to this host. Use https or a localhost endpoint."
                    : e.localizedDescription
            } catch {
                Log.error("advancedPaste: AI request failed (\(type(of: error)))")
                model?.aiError = String(describing: error)
            }
            model?.aiRunning = false
            self?.aiTask = nil
        }
    }

    private func cancelAI() {
        aiTask?.cancel()
        aiTask = nil
        panelModel?.aiRunning = false
    }

    private func useAIResult() {
        guard let r = panelModel?.aiResult else { return }
        deliver(r)
    }
}

private enum AdvancedPasteAIError: Error, CustomStringConvertible {
    case http(Int)
    var description: String {
        switch self {
        case .http(404): return "Server returned 404 — is the model pulled (ollama pull <model>)?"
        case .http(let c): return "Server returned HTTP \(c)."
        }
    }
}

/// Borderless panel that can take keyboard focus.
private final class AdvancedPastePanel: NSPanel {
    init(contentRect: NSRect) {
        super.init(contentRect: contentRect, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = true
        level = .floating
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient]
    }
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

// MARK: - Panel model & view

private struct TransformFailure: Error { let message: String }

private extension Result {
    var failure: Failure? { if case .failure(let e) = self { return e } else { return nil } }
}

private enum PasteRow: Hashable {
    case transform(TextTransformKind)
    case ai
}

@MainActor
private final class AdvancedPastePanelModel: ObservableObject {
    let sourceText: String
    let html: String?
    let rows: [PasteRow]
    let aiIsRemote: Bool
    @Published var selected = 0 { didSet { flashError = nil } }
    @Published var flashError: String?
    @Published var aiEditing = false
    @Published var aiInstruction = ""
    @Published var aiRanInstruction = ""
    @Published var aiRunning = false
    @Published var aiResult: String?
    @Published var aiError: String?
    private var cache: [TextTransformKind: Result<String, TransformFailure>] = [:]

    var onChoose: (Int) -> Void = { _ in }
    var onRunAI: () -> Void = {}
    var onCancelAI: () -> Void = {}
    var onUseAI: () -> Void = {}
    var onClose: () -> Void = {}

    init(text: String, html: String?, aiEnabled: Bool, aiIsRemote: Bool) {
        self.sourceText = text.isEmpty ? TextTransforms.htmlToPlainText(html ?? "") : text
        self.html = html
        self.aiIsRemote = aiIsRemote
        var r: [PasteRow] = TextTransformKind.allCases.map { .transform($0) }
        if html == nil || html?.isEmpty == true { r.removeAll { $0 == .transform(.markdown) } }
        if aiEnabled { r.append(.ai) }
        rows = r
    }

    func move(_ d: Int) { selected = (selected + d + rows.count) % rows.count }

    func result(for kind: TextTransformKind) -> Result<String, TransformFailure> {
        if let c = cache[kind] { return c }
        let r: Result<String, TransformFailure>
        do { r = .success(try TextTransforms.apply(kind, text: sourceText, html: html)) }
        catch { r = .failure(TransformFailure(message: String(describing: error))) }
        cache[kind] = r
        return r
    }

    var preview: (text: String, isError: Bool) {
        guard rows.indices.contains(selected) else { return ("", false) }
        switch rows[selected] {
        case .ai: return ("Type an instruction (e.g. “fix grammar”, “translate to Spanish”) and press Return.", false)
        case .transform(let k):
            switch result(for: k) {
            case .success(let s): return (Self.clip(s), false)
            case .failure(let e): return (e.message, true)
            }
        }
    }

    static func clip(_ s: String) -> String {
        let limit = 600
        return s.count > limit ? String(s.prefix(limit)) + "…" : s
    }
}

private struct AdvancedPastePanelView: View {
    @ObservedObject var model: AdvancedPastePanelModel
    @ObservedObject var branding = BrandingStore.shared
    @FocusState private var instructionFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Image(systemName: "doc.on.clipboard").foregroundStyle(branding.accentColor)
                Text("Advanced Paste").font(.headline)
                Spacer()
                Text("\(model.sourceText.count) chars").font(.caption).foregroundStyle(.secondary).monospacedDigit()
                Button { model.onClose() } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.borderless).help("Close (Esc)")
            }
            if model.aiEditing { aiSection } else { list }
            Divider()
            if !model.aiEditing {
                let p = model.preview
                Text("Preview").font(.caption).foregroundStyle(.secondary)
                ScrollView {
                    Text(p.text.isEmpty ? " " : p.text)
                        .font(.system(.caption, design: .monospaced))
                        .foregroundStyle(p.isError ? Color.red : Color.primary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .textSelection(.enabled)
                }.frame(height: 110)
                if let e = model.flashError { Text(e).font(.caption).foregroundStyle(.red) }
                Text("1–9 or ↑↓ + Return to choose · Esc to close").font(.caption2).foregroundStyle(.secondary)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top)
        .background(.regularMaterial, in: RoundedRectangle(cornerRadius: 12))
        .overlay(RoundedRectangle(cornerRadius: 12).stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
    }

    private var list: some View {
        ScrollViewReader { proxy in
            ScrollView {
                VStack(spacing: 2) {
                    ForEach(Array(model.rows.enumerated()), id: \.offset) { i, row in
                        rowView(i, row)
                            .id(i)
                            .contentShape(Rectangle())
                            .onTapGesture { model.selected = i; model.onChoose(i) }
                    }
                }
            }
            .onChange(of: model.selected) { _, new in proxy.scrollTo(new) }
        }
    }

    private func rowView(_ i: Int, _ row: PasteRow) -> some View {
        let selected = i == model.selected
        let label: String
        let symbol: String
        switch row {
        case .transform(let k): label = k.label; symbol = k.symbol
        case .ai: label = model.aiIsRemote ? "AI: custom instruction… (remote server)" : "AI: custom instruction…"; symbol = "sparkles"
        }
        return HStack(spacing: 10) {
            Text(i < 9 ? "\(i + 1)" : "").font(.caption.monospacedDigit()).frame(width: 16)
                .foregroundStyle(selected ? Color.white : Color.secondary)
            Image(systemName: symbol).frame(width: 18)
            Text(label)
            Spacer()
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .foregroundStyle(selected ? Color.white : Color.primary)
        .background(RoundedRectangle(cornerRadius: 6).fill(selected ? branding.accentColor : Color.clear))
    }

    private var aiSection: some View {
        VStack(alignment: .leading, spacing: 8) {
            if model.aiIsRemote {
                Label("The endpoint is not on this Mac — clipboard text will leave this machine.", systemImage: "exclamationmark.triangle.fill")
                    .font(.caption).foregroundStyle(.orange)
            }
            TextField("Instruction, e.g. “summarize in one sentence”", text: $model.aiInstruction)
                .textFieldStyle(.roundedBorder)
                .focused($instructionFocused)
                .disabled(model.aiRunning)
                .onSubmit {
                    if model.aiResult != nil && model.aiInstruction == model.aiRanInstruction { useResult() } else { model.onRunAI() }
                }
            HStack {
                if model.aiRunning {
                    ProgressView().controlSize(.small)
                    Text("Asking the model…").font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    Button("Cancel") { model.onCancelAI() }
                } else {
                    Button("Back") { model.aiEditing = false; model.aiError = nil }
                    Spacer()
                    Button("Run") { model.onRunAI() }.disabled(model.aiInstruction.trimmingCharacters(in: .whitespaces).isEmpty)
                    if model.aiResult != nil { Button("Use result") { useResult() }.buttonStyle(.borderedProminent) }
                }
            }
            if let e = model.aiError { Text(e).font(.caption).foregroundStyle(.red) }
            if let r = model.aiResult {
                Text("Result — Return to use").font(.caption).foregroundStyle(.secondary)
                ScrollView {
                    Text(AdvancedPastePanelModel.clip(r)).font(.system(.caption, design: .monospaced))
                        .frame(maxWidth: .infinity, alignment: .leading).textSelection(.enabled)
                }.frame(maxHeight: 220)
            }
            Spacer(minLength: 0)
        }
        .onAppear { instructionFocused = true }
    }

    private func useResult() { model.onUseAI() }
}

// MARK: - Settings

private struct AdvancedPasteSettingsView: View {
    @ObservedObject var module: AdvancedPasteModule
    @State private var endpointDraft = ""
    @State private var endpointError: String?
    @State private var modelDraft = ""
    @State private var modelError: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Activation") {
                SettingRow(label: "Shortcut", detail: "Opens the transform panel near the pointer.") {
                    HotkeyRecorder(hotkey: $module.config.hotkey)
                }
                SettingRow(label: "Paste automatically", detail: "After choosing, switch back to the previous app and press ⌘V for you. Needs Accessibility; otherwise the result is just copied.") {
                    Toggle("", isOn: $module.config.autoPaste).labelsHidden().toggleStyle(.switch)
                }
                if module.config.autoPaste { PermissionBanner(kind: .accessibility) }
            }
            SettingsSection(title: "Transforms",
                            footer: "Results are placed on the clipboard as plain text, replacing what was there. Markdown appears when the clipboard holds HTML (e.g. copied from a browser).") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 180), alignment: .leading)], alignment: .leading, spacing: 4) {
                    ForEach(TextTransformKind.allCases) { k in
                        Label(k.label, systemImage: k.symbol).font(.callout)
                    }
                }
            }
            SettingsSection(title: "AI transform (local Ollama)",
                            footer: "Off by default. Sends the clipboard text (max \(OllamaRules.maxInputCharacters.formatted()) characters) and your instruction to the endpoint below. Nothing is logged.") {
                SettingRow(label: "Enable AI transform", detail: "Adds “AI: custom instruction…” to the panel.") {
                    Toggle("", isOn: $module.config.aiEnabled).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Endpoint", detail: "Ollama server address, e.g. \(OllamaRules.defaultEndpoint)") {
                    TextField("", text: $endpointDraft).textFieldStyle(.roundedBorder).frame(width: 240)
                        .onSubmit(commitEndpoint)
                }
                if let endpointError { Text(endpointError).font(.caption).foregroundStyle(.red) }
                if !OllamaRules.isLoopback(endpoint: module.config.aiEndpoint) {
                    Label("This host is not localhost / 127.0.0.1 / ::1. Clipboard text you transform will be sent over the network to another machine.",
                          systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange)
                }
                SettingRow(label: "Model", detail: "Must already be pulled: ollama pull \(module.config.aiModel)") {
                    TextField("", text: $modelDraft).textFieldStyle(.roundedBorder).frame(width: 240)
                        .onSubmit(commitModel)
                }
                if let modelError { Text(modelError).font(.caption).foregroundStyle(.red) }
                SettingRow(label: "Timeout") {
                    Stepper("\(Int(module.config.aiTimeout)) s", value: $module.config.aiTimeout,
                            in: OllamaRules.timeoutRange, step: 5)
                }
                HStack {
                    Spacer()
                    Button("Apply") { commitEndpoint(); commitModel() }
                    Button("Reset AI settings") {
                        module.config.aiEndpoint = OllamaRules.defaultEndpoint
                        module.config.aiModel = OllamaRules.defaultModel
                        module.config.aiTimeout = OllamaRules.defaultTimeout
                        syncDrafts()
                    }
                }
            }
        }
        .onAppear(perform: syncDrafts)
    }

    private func syncDrafts() {
        endpointDraft = module.config.aiEndpoint
        modelDraft = module.config.aiModel
        endpointError = nil
        modelError = nil
    }

    private func commitEndpoint() {
        let s = endpointDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        do {
            _ = try OllamaRules.generateURL(endpoint: s)
            module.config.aiEndpoint = s
            endpointError = nil
        } catch {
            endpointError = String(describing: error)
        }
    }

    private func commitModel() {
        let s = modelDraft.trimmingCharacters(in: .whitespacesAndNewlines)
        if OllamaRules.isValidModelName(s) { module.config.aiModel = s; modelError = nil }
        else { modelError = OllamaRules.RequestError.invalidModel.description }
    }
}
