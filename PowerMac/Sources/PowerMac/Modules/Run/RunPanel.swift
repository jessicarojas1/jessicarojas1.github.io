import AppKit
import Carbon.HIToolbox
import Combine
import PowerMacCore
import SwiftUI

/// Builds and ranks results for the current query.
@MainActor
final class RunViewModel: ObservableObject {
    @Published var query = "" { didSet { if query != oldValue { search() } } }
    @Published private(set) var results: [RunResult] = []
    @Published var selection = 0
    /// Bumped each time the panel is shown so the view re-focuses the search field.
    @Published private(set) var focusToken = 0

    private unowned let module: RunModule
    private let files = FileSearcher()
    private var fileResults: [RunResult] = []
    private var fileQuery = ""
    private var fileSearchPending = false
    private var iconCache: [String: NSImage] = [:]
    private var appsObserver: AnyCancellable?

    init(module: RunModule) {
        self.module = module
        // Re-rank when a background rescan finishes while the panel is open.
        appsObserver = module.apps.$entries.dropFirst().sink { [weak self] _ in
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.search() } }
        }
    }

    func prepareForShow() {
        query = ""
        fileResults = []
        fileQuery = ""
        search()
        focusToken += 1
    }

    func tearDown() {
        files.cancel()
        appsObserver = nil
        iconCache.removeAll()
    }

    var hint: String? {
        results.isEmpty ? (query.isEmpty ? "Type to search apps · =calc · ?web · /files" : "No results") : nil
    }

    func move(_ delta: Int) {
        guard !results.isEmpty else { return }
        selection = (selection + delta + results.count) % results.count
    }

    var selected: RunResult? { results.indices.contains(selection) ? results[selection] : nil }

    func icon(for r: RunResult) -> NSImage? {
        guard let url = r.fileURL else { return nil }
        if let cached = iconCache[url.path] { return cached }
        let img = NSWorkspace.shared.icon(forFile: url.path)
        img.size = NSSize(width: 32, height: 32)
        if iconCache.count > 300 { iconCache.removeAll() }
        iconCache[url.path] = img
        return img
    }

    // MARK: - Search

    func search() {
        let cfg = module.config
        let raw = query
        let q = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        var ranked: [RunResult] = []
        var trailing: [RunResult] = []

        if q.isEmpty {
            files.cancel()
            fileResults = []
            fileQuery = ""
            ranked = recentItems(limit: cfg.maxResults)
        } else if q.hasPrefix("?") {
            files.cancel()
            let term = String(q.dropFirst()).trimmingCharacters(in: .whitespaces)
            if let r = webResult(term, engine: cfg.searchEngine) { ranked = [r] }
            else { ranked = [info("Type a search after ?", "Searches with \(cfg.searchEngine.label)", symbol: "globe")] }
        } else if q.hasPrefix("/") {
            let term = String(q.dropFirst()).trimmingCharacters(in: .whitespaces)
            requestFiles(term)
            ranked = fileResults
            if term.count < 2 { ranked = [info("Type at least 2 characters after /", "Searches file names in your home folder", symbol: "doc.text.magnifyingglass")] }
            else if fileResults.isEmpty {
                ranked = [fileSearchPending
                    ? info("Searching files…", "Spotlight, home folder", symbol: "doc.text.magnifyingglass")
                    : info("No files found", "Spotlight, home folder", symbol: "doc.text.magnifyingglass")]
            }
        } else {
            if let expr = SafeCalculator.calculatorExpression(from: q) {
                switch SafeCalculator.evaluate(expr) {
                case .success(let v):
                    let s = SafeCalculator.format(v)
                    ranked.append(RunResult(id: "calc", title: s, subtitle: "= \(expr) · Return copies the result", kind: .calculator,
                                            symbol: "equal.circle.fill", score: 100_000, action: .copy(s)))
                case .failure(let e):
                    ranked.append(info(e.description, expr, symbol: "exclamationmark.triangle", score: 100_000))
                }
            }
            if let url = httpURL(q) {
                ranked.append(RunResult(id: "url", title: "Open \(url.absoluteString)", subtitle: "Default browser", kind: .url,
                                        symbol: "link", score: 90_000, action: .openWeb(url)))
            }
            for app in module.apps.entries {
                guard let s = FuzzyMatch.score(query: q, candidate: app.name) else { continue }
                let key = "app:\(app.url.path)"
                ranked.append(RunResult(id: key, title: app.name, subtitle: app.url.deletingLastPathComponent().path, kind: .app,
                                        fileURL: app.url, score: s + module.usageBoost(key), action: .open(app.url)))
            }
            if cfg.showSystemCommands {
                for cmd in SystemCommand.allCases {
                    guard let s = cmd.keywords.compactMap({ FuzzyMatch.score(query: q, candidate: $0) }).max() else { continue }
                    let key = "sys:\(cmd.rawValue)"
                    ranked.append(RunResult(id: key, title: cmd.title, subtitle: cmd.detail, kind: .system, symbol: cmd.symbol,
                                            score: s + module.usageBoost(key), action: .system(cmd)))
                }
            }
            ranked.sort { $0.score > $1.score }
            if cfg.includeFiles && q.count >= 3 {
                requestFiles(q)
                trailing.append(contentsOf: fileResults)
            } else {
                files.cancel()
                fileResults = []
                fileQuery = ""
            }
            if cfg.webFallback, !ranked.contains(where: { $0.kind == .calculator || $0.kind == .url }),
               let w = webResult(q, engine: cfg.searchEngine) {
                trailing.append(w)
            }
        }

        let head = Array(ranked.prefix(cfg.maxResults))
        let tailRoom = max(0, cfg.maxResults + 2 - head.count)
        results = head + trailing.prefix(tailRoom)
        if selection >= results.count || raw != lastRanked { selection = 0 }
        lastRanked = raw
    }
    private var lastRanked = ""

    private func requestFiles(_ term: String) {
        guard term != fileQuery else { return }
        fileQuery = term
        fileResults = []
        fileSearchPending = true
        files.search(term, limit: RunModule.fileResultLimit) { [weak self] urls in
            guard let self, self.fileQuery == term else { return }
            self.fileSearchPending = false
            self.fileResults = urls.map { u in
                RunResult(id: "file:\(u.path)", title: u.lastPathComponent, subtitle: (u.deletingLastPathComponent().path as NSString).abbreviatingWithTildeInPath,
                          kind: .file, fileURL: u, action: .open(u))
            }
            self.search()
        }
    }

    private func recentItems(limit: Int) -> [RunResult] {
        var out: [RunResult] = []
        let byPath = Dictionary(module.apps.entries.map { ("app:\($0.url.path)", $0) }, uniquingKeysWith: { a, _ in a })
        for u in module.usage.sorted(by: { $0.count > $1.count }) {
            if let app = byPath[u.key] {
                out.append(RunResult(id: u.key, title: app.name, subtitle: "Recently used", kind: .app, fileURL: app.url, action: .open(app.url)))
            } else if u.key.hasPrefix("sys:"), let cmd = SystemCommand(rawValue: String(u.key.dropFirst(4))), module.config.showSystemCommands {
                out.append(RunResult(id: u.key, title: cmd.title, subtitle: "Recently used", kind: .system, symbol: cmd.symbol, action: .system(cmd)))
            }
            if out.count >= limit { break }
        }
        return out
    }

    private func webResult(_ term: String, engine: WebSearchEngine) -> RunResult? {
        guard let url = engine.url(for: term) else { return nil }
        return RunResult(id: "web", title: "Search \(engine.label) for “\(term)”", subtitle: "Opens your default browser",
                         kind: .web, symbol: "globe", score: 0, action: .openWeb(url))
    }

    private func info(_ title: String, _ subtitle: String, symbol: String, score: Int = 0) -> RunResult {
        RunResult(id: "info:\(title)", title: title, subtitle: subtitle, kind: .info, symbol: symbol, score: score, action: .none)
    }

    /// Accepts only absolute http/https URLs with a host, typed without spaces.
    private func httpURL(_ s: String) -> URL? {
        guard s.count <= 2048, !s.contains(where: { $0.isWhitespace }),
              let comps = URLComponents(string: s),
              let scheme = comps.scheme?.lowercased(), scheme == "http" || scheme == "https",
              let host = comps.host, !host.isEmpty, let url = comps.url else { return nil }
        return url
    }

    /// Returns true if the launcher should close.
    func runSelected(reveal: Bool) -> Bool {
        guard let r = selected else { return false }
        if reveal && !r.canReveal { return false }
        return module.perform(r, reveal: reveal)
    }
}

// MARK: - Panel

private final class RunPanel: NSPanel {
    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }
}

@MainActor
final class RunPanelController: NSObject, NSWindowDelegate {
    static let width: CGFloat = 640
    static let headerHeight: CGFloat = 58
    static let rowHeight: CGFloat = 46

    private let panel: RunPanel
    let model: RunViewModel
    private var keyMonitor: Any?
    private var resultsObserver: AnyCancellable?
    private var previousApp: NSRunningApplication?
    private var topY: CGFloat = 0

    var isVisible: Bool { panel.isVisible }

    init(module: RunModule) {
        model = RunViewModel(module: module)
        panel = RunPanel(contentRect: NSRect(x: 0, y: 0, width: Self.width, height: Self.headerHeight),
                         styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: true)
        super.init()
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = true
        panel.level = .floating
        panel.isReleasedWhenClosed = false
        panel.hidesOnDeactivate = false
        panel.isMovableByWindowBackground = false
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .transient, .ignoresCycle]
        panel.delegate = self
        panel.setAccessibilityLabel("PowerMac Run")

        let effect = NSVisualEffectView()
        effect.material = .popover
        effect.blendingMode = .behindWindow
        effect.state = .active
        effect.wantsLayer = true
        effect.layer?.cornerRadius = 14
        effect.layer?.masksToBounds = true
        let host = NSHostingView(rootView: RunView(model: model, onRun: { [weak self] reveal in self?.runSelected(reveal: reveal) }))
        host.autoresizingMask = [.width, .height]
        effect.addSubview(host)
        panel.contentView = effect
        host.frame = effect.bounds

        resultsObserver = model.$results.sink { [weak self] results in
            let count = results.count
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.resize(rows: count) } }
        }
    }

    func show() {
        let front = NSWorkspace.shared.frontmostApplication
        if front?.processIdentifier != ProcessInfo.processInfo.processIdentifier { previousApp = front }
        let mouse = NSEvent.mouseLocation
        let screen = NSScreen.screens.first { NSMouseInRect(mouse, $0.frame, false) } ?? NSScreen.main ?? NSScreen.screens.first
        guard let vf = screen?.visibleFrame else { return }
        topY = vf.maxY - vf.height * 0.22
        model.prepareForShow()
        resize(rows: model.results.count, x: vf.midX - Self.width / 2)
        installKeyMonitor()
        NSApp.activate()
        panel.makeKeyAndOrderFront(nil)
    }

    private func resize(rows: Int, x: CGFloat? = nil) {
        let visibleRows = CGFloat(min(rows, 10))
        let hintHeight: CGFloat = rows == 0 ? 30 : 0
        let height = Self.headerHeight + (rows > 0 ? visibleRows * Self.rowHeight + 14 : hintHeight)
        let originX = x ?? panel.frame.minX
        panel.setFrame(NSRect(x: originX, y: topY - height, width: Self.width, height: height), display: true)
        panel.invalidateShadow()
    }

    private func runSelected(reveal: Bool) {
        if model.runSelected(reveal: reveal) { dismiss(restoreFocus: false) }
    }

    func dismiss(restoreFocus: Bool) {
        removeKeyMonitor()
        guard panel.isVisible else { return }
        panel.orderOut(nil)
        if restoreFocus, let previousApp, !previousApp.isTerminated { previousApp.activate() }
        previousApp = nil
    }

    func tearDown() {
        dismiss(restoreFocus: false)
        model.tearDown()
        resultsObserver = nil
        panel.delegate = nil
        panel.close()
    }

    func windowDidResignKey(_ notification: Notification) {
        // Click-away closes. Don't steal focus back from whatever the user clicked.
        dismiss(restoreFocus: false)
    }

    private func installKeyMonitor() {
        removeKeyMonitor()
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] event in
            guard let self, event.window === self.panel else { return event }
            // Let input methods (e.g. Japanese) finish composition with Return/arrows.
            if let editor = self.panel.firstResponder as? NSTextView, editor.hasMarkedText() { return event }
            switch Int(event.keyCode) {
            case kVK_DownArrow: self.model.move(1); return nil
            case kVK_UpArrow: self.model.move(-1); return nil
            case kVK_Return, kVK_ANSI_KeypadEnter:
                self.runSelected(reveal: event.modifierFlags.contains(.command))
                return nil
            case kVK_Escape:
                self.dismiss(restoreFocus: true)
                return nil
            default:
                return event
            }
        }
    }

    private func removeKeyMonitor() {
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
    }
}

// MARK: - View

private struct RunView: View {
    @ObservedObject var model: RunViewModel
    let onRun: (Bool) -> Void
    @FocusState private var focused: Bool
    @ObservedObject private var branding = BrandingStore.shared

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 10) {
                Image(systemName: "magnifyingglass").font(.system(size: 20, weight: .medium)).foregroundStyle(.secondary)
                TextField("Search apps, =calc, ?web, /files", text: $model.query)
                    .textFieldStyle(.plain)
                    .font(.system(size: 22))
                    .focused($focused)
                    .accessibilityLabel("Search")
            }
            .padding(.horizontal, 16)
            .frame(height: RunPanelController.headerHeight)

            if !model.results.isEmpty {
                Divider()
                ScrollViewReader { proxy in
                    ScrollView {
                        LazyVStack(spacing: 0) {
                            ForEach(Array(model.results.enumerated()), id: \.element.id) { i, r in
                                RunRow(result: r, icon: model.icon(for: r), selected: i == model.selection,
                                       accent: branding.accentColor, onAccentText: onAccentText)
                                    .contentShape(Rectangle())
                                    .onTapGesture {
                                        model.selection = i
                                        onRun(false)
                                    }
                            }
                        }
                        .padding(.horizontal, 6)
                        .padding(.vertical, 6)
                    }
                    .onChange(of: model.selection) { _, new in
                        // Scroll by the row's own identity: an index-based .id()
                        // overrode the ForEach identity and could leave a stale row
                        // on screen when the result list changed shape.
                        if model.results.indices.contains(new) { proxy.scrollTo(model.results[new].id) }
                    }
                }
            } else if let hint = model.hint {
                Text(hint).font(.callout).foregroundStyle(.secondary)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 18).padding(.bottom, 8)
            }
            Spacer(minLength: 0)
        }
        .onAppear { focused = true }
        .onChange(of: model.focusToken) { _, _ in focused = true }
    }

    /// Black or white, whichever is legible on the accent color.
    private var onAccentText: Color {
        let lum = RGBAColor(hex: branding.accentHex)?.luminance ?? 0
        return lum > 0.45 ? .black : .white
    }
}

private struct RunRow: View {
    let result: RunResult
    let icon: NSImage?
    let selected: Bool
    let accent: Color
    let onAccentText: Color

    var body: some View {
        HStack(spacing: 12) {
            Group {
                if let icon {
                    Image(nsImage: icon).resizable().interpolation(.high)
                } else {
                    Image(systemName: result.symbol ?? "circle").font(.system(size: 18, weight: .medium))
                        .foregroundStyle(selected ? onAccentText : accent)
                }
            }
            .frame(width: 28, height: 28)
            VStack(alignment: .leading, spacing: 1) {
                Text(result.title).font(.system(size: 14, weight: .semibold)).lineLimit(1).truncationMode(.middle)
                Text(result.subtitle).font(.system(size: 11)).lineLimit(1).truncationMode(.middle)
                    .foregroundStyle(selected ? onAccentText.opacity(0.85) : .secondary)
            }
            Spacer(minLength: 8)
            if selected && !result.actionHint.isEmpty {
                Text(result.canReveal ? "↩ \(result.actionHint)   ⌘↩ Reveal" : "↩ \(result.actionHint)")
                    .font(.system(size: 11, weight: .medium))
                    .foregroundStyle(onAccentText.opacity(0.85))
            }
        }
        .foregroundStyle(selected ? onAccentText : .primary)
        .padding(.horizontal, 10)
        .frame(height: RunPanelController.rowHeight)
        .background(RoundedRectangle(cornerRadius: 8).fill(selected ? accent : Color.clear))
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(selected ? [.isSelected, .isButton] : .isButton)
    }
}
