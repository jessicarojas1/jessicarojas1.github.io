import AppKit
import ApplicationServices
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

/// Window layout manager in the style of PowerToys FancyZones: per-screen zone
/// layouts, drag-to-snap with an overlay, multi-zone spans, keyboard snapping
/// and a grid / canvas zone editor.
@MainActor
final class FancyZonesModule: ObservableObject, PowerModule {
    let id = "fancyZones"
    let name = "FancyZones"
    let symbol = "rectangle.split.3x1"
    let summary = "Define zone layouts per display, then hold Shift while dragging a window to snap it into a zone. Span zones, snap with ⌃⌥⌘1–9 and design your own layouts."
    let category = ModuleCategory.windows
    var permissions: [PermissionKind] { [.accessibility] }

    // MARK: Configuration

    enum ActivationModifier: String, Codable, CaseIterable, Identifiable {
        case shift, option, control, command, always
        var id: String { rawValue }
        var label: String {
            switch self {
            case .shift: return "Hold ⇧ Shift"
            case .option: return "Hold ⌥ Option"
            case .control: return "Hold ⌃ Control"
            case .command: return "Hold ⌘ Command"
            case .always: return "Always while dragging"
            }
        }
        var flag: NSEvent.ModifierFlags? {
            switch self {
            case .shift: return .shift
            case .option: return .option
            case .control: return .control
            case .command: return .command
            case .always: return nil
            }
        }
        func isSatisfied(_ flags: NSEvent.ModifierFlags) -> Bool { flag.map { flags.contains($0) } ?? true }
    }

    enum SpanModifier: String, Codable, CaseIterable, Identifiable {
        case none, control, option, command, shift
        var id: String { rawValue }
        var label: String {
            switch self {
            case .none: return "Off"
            case .control: return "⌃ Control"
            case .option: return "⌥ Option"
            case .command: return "⌘ Command"
            case .shift: return "⇧ Shift"
            }
        }
        var flag: NSEvent.ModifierFlags? {
            switch self {
            case .none: return nil
            case .control: return .control
            case .option: return .option
            case .command: return .command
            case .shift: return .shift
            }
        }
    }

    struct Config: Codable, Equatable {
        var activation: ActivationModifier = .shift
        var spanModifier: SpanModifier = .control
        var overlayOpacity: Double = 0.35
        var showZoneNumbers = true
        var restoreSizeOnUnsnap = true
        var showSnapHUD = false
        var zoneHotkeysEnabled = true
        /// ⌃⌥⌘← / → continue onto the neighbouring display past the first/last zone.
        var moveAcrossMonitors = true
        var editorHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_Grave, [.control, .option, .command])
        /// Layout for screens without an explicit choice.
        var defaultLayoutID: UUID = ZoneLayout.priorityGridID
        /// NSScreen.persistentID → layout id.
        var screenLayouts: [String: UUID] = [:]

        init() {}

        // Tolerant decoding so adding a field never resets the user's settings.
        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            let d = Config()
            activation = (try? c.decodeIfPresent(ActivationModifier.self, forKey: .activation)) ?? d.activation
            spanModifier = (try? c.decodeIfPresent(SpanModifier.self, forKey: .spanModifier)) ?? d.spanModifier
            overlayOpacity = (try? c.decodeIfPresent(Double.self, forKey: .overlayOpacity)) ?? d.overlayOpacity
            showZoneNumbers = (try? c.decodeIfPresent(Bool.self, forKey: .showZoneNumbers)) ?? d.showZoneNumbers
            restoreSizeOnUnsnap = (try? c.decodeIfPresent(Bool.self, forKey: .restoreSizeOnUnsnap)) ?? d.restoreSizeOnUnsnap
            showSnapHUD = (try? c.decodeIfPresent(Bool.self, forKey: .showSnapHUD)) ?? d.showSnapHUD
            zoneHotkeysEnabled = (try? c.decodeIfPresent(Bool.self, forKey: .zoneHotkeysEnabled)) ?? d.zoneHotkeysEnabled
            moveAcrossMonitors = (try? c.decodeIfPresent(Bool.self, forKey: .moveAcrossMonitors)) ?? d.moveAcrossMonitors
            editorHotkey = c.contains(.editorHotkey) ? (try? c.decodeIfPresent(Hotkey.self, forKey: .editorHotkey)) ?? nil : d.editorHotkey
            defaultLayoutID = (try? c.decodeIfPresent(UUID.self, forKey: .defaultLayoutID)) ?? d.defaultLayoutID
            screenLayouts = (try? c.decodeIfPresent([String: UUID].self, forKey: .screenLayouts)) ?? [:]
            overlayOpacity = min(max(overlayOpacity.isFinite ? overlayOpacity : d.overlayOpacity, 0.1), 0.9)
        }

        /// Span is disabled when it uses the same key as activation.
        var effectiveSpanFlag: NSEvent.ModifierFlags? {
            guard let f = spanModifier.flag, f != activation.flag else { return nil }
            return f
        }
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "fancyZones.config")
            if oldValue.zoneHotkeysEnabled != config.zoneHotkeysEnabled || oldValue.editorHotkey != config.editorHotkey {
                registerHotkeys()
            }
        }
    }
    @Published private(set) var customLayouts: [ZoneLayout] {
        didSet { SettingsStore.save(customLayouts, key: "fancyZones.layouts") }
    }
    /// Bumped when displays are added, removed or rearranged so views refresh.
    @Published private(set) var screensVersion = 0
    /// Hotkeys macOS refused (owned by another app), shown in settings.
    @Published private(set) var rejectedHotkeys: [String] = []

    private var active = false
    private var engine: SnapEngine?
    private var editor: ZoneEditorWindowController?
    private var observers: [(NotificationCenter, NSObjectProtocol)] = []
    private weak var lastExternalApp: NSRunningApplication?

    /// Pre-snap sizes so a window can be restored when dragged out of its zone.
    private struct SnapRecord { let window: AXUIElement; let originalSize: CGSize }
    private var snapRecords: [SnapRecord] = []
    private static let maxSnapRecords = 64

    init() {
        config = SettingsStore.load(Config.self, key: "fancyZones.config") ?? Config()
        let stored = SettingsStore.load([ZoneLayout].self, key: "fancyZones.layouts") ?? []
        customLayouts = stored.filter { !$0.isBuiltIn }.prefix(ZoneLayout.maxCustomLayouts).map { $0.sanitized() }
    }

    // MARK: Lifecycle

    func start() {
        guard !active else { return }
        active = true
        registerHotkeys()
        let e = SnapEngine(module: self)
        e.start()
        engine = e

        let nc = NotificationCenter.default
        observers.append((nc, nc.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                self?.screensVersion += 1
                self?.engine?.cancel()
            }
        }))
        let wnc = NSWorkspace.shared.notificationCenter
        observers.append((wnc, wnc.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            MainActor.assumeIsolated {
                if let app, app.processIdentifier != ProcessInfo.processInfo.processIdentifier { self?.lastExternalApp = app }
            }
        }))
        if let front = NSWorkspace.shared.frontmostApplication, front.processIdentifier != ProcessInfo.processInfo.processIdentifier {
            lastExternalApp = front
        }
    }

    func stop() {
        active = false
        unregisterHotkeys()
        engine?.stop()
        engine = nil
        editor?.close()
        editor = nil
        for (nc, o) in observers { nc.removeObserver(o) }
        observers.removeAll()
        snapRecords.removeAll()
    }

    // MARK: Hotkeys

    private static let digitKeys = [kVK_ANSI_1, kVK_ANSI_2, kVK_ANSI_3, kVK_ANSI_4, kVK_ANSI_5,
                                    kVK_ANSI_6, kVK_ANSI_7, kVK_ANSI_8, kVK_ANSI_9]
    private static let zoneMods: NSEvent.ModifierFlags = [.control, .option, .command]
    static func zoneHotkey(_ n: Int) -> Hotkey { Hotkey(keyCode: digitKeys[n], zoneMods) }
    static let previousHotkey = Hotkey(keyCode: kVK_LeftArrow, zoneMods)
    static let nextHotkey = Hotkey(keyCode: kVK_RightArrow, zoneMods)

    private var hotkeyIDs: [String] {
        (1...9).map { "fancyZones.zone\($0)" } + ["fancyZones.prev", "fancyZones.next", "fancyZones.editor"]
    }

    private func unregisterHotkeys() { for h in hotkeyIDs { HotkeyManager.shared.unregister(id: h) } }

    private func registerHotkeys() {
        unregisterHotkeys()
        guard active else { return }
        var rejected: [String] = []
        func reg(_ id: String, _ hk: Hotkey?, _ action: @escaping @MainActor () -> Void) {
            let ok = HotkeyManager.shared.register(id: id, hotkey: hk) { MainActor.assumeIsolated { action() } }
            if !ok, let hk { rejected.append(hk.display) }
        }
        if config.zoneHotkeysEnabled {
            for n in 0..<9 {
                reg("fancyZones.zone\(n + 1)", Self.zoneHotkey(n)) { [weak self] in self?.snapFocusedWindow(toZone: n) }
            }
            reg("fancyZones.prev", Self.previousHotkey) { [weak self] in self?.moveFocusedWindow(forward: false) }
            reg("fancyZones.next", Self.nextHotkey) { [weak self] in self?.moveFocusedWindow(forward: true) }
        }
        reg("fancyZones.editor", config.editorHotkey) { [weak self] in self?.openEditorForScreenUnderMouse() }
        rejectedHotkeys = rejected
    }

    var quickActions: [QuickAction] {
        [
            QuickAction(title: "Edit Zones…", symbol: "square.grid.3x3") { [weak self] in self?.openEditorForScreenUnderMouse() },
            QuickAction(title: "Snap Window to Zone 1", symbol: "rectangle.lefthalf.inset.filled") { [weak self] in self?.snapFocusedWindow(toZone: 0) },
        ]
    }

    var shortcuts: [ShortcutInfo] {
        var s = [ShortcutInfo(title: "Open zone editor", hotkey: config.editorHotkey)]
        if config.zoneHotkeysEnabled {
            s += (0..<9).map { ShortcutInfo(title: "Snap window to zone \($0 + 1)", hotkey: Self.zoneHotkey($0)) }
            s.append(ShortcutInfo(title: "Move window to previous zone", hotkey: Self.previousHotkey))
            s.append(ShortcutInfo(title: "Move window to next zone", hotkey: Self.nextHotkey))
        }
        return s
    }

    // MARK: Layout library

    var allLayouts: [ZoneLayout] { ZoneLayout.builtIns + customLayouts }

    func layout(id: UUID) -> ZoneLayout? { allLayouts.first { $0.id == id } }

    /// The active layout for a screen: explicit choice → default → Priority Grid.
    func layout(for screen: NSScreen) -> ZoneLayout {
        if let id = config.screenLayouts[screen.persistentID], let l = layout(id: id) { return l }
        return layout(id: config.defaultLayoutID) ?? ZoneLayout.builtIn(id: ZoneLayout.priorityGridID) ?? ZoneLayout.builtIns[0]
    }

    func setLayout(_ layoutID: UUID, forScreen screenID: String) {
        guard layout(id: layoutID) != nil else { return }
        config.screenLayouts[screenID] = layoutID
        if let screen = NSScreen.screens.first(where: { $0.persistentID == screenID }) { engine?.flash(screen: screen) }
    }

    /// Inserts or replaces a custom layout. Built-ins are never overwritten:
    /// a draft carrying a built-in id is saved as a new copy.
    @discardableResult
    func saveCustom(_ draft: ZoneLayout) -> ZoneLayout? {
        var l = draft.sanitized()
        if l.isBuiltIn || ZoneLayout.builtIn(id: l.id) != nil { l = l.duplicated(name: l.name) }
        if let i = customLayouts.firstIndex(where: { $0.id == l.id }) {
            customLayouts[i] = l
        } else {
            guard customLayouts.count < ZoneLayout.maxCustomLayouts else {
                HUD.show("Layout limit reached (\(ZoneLayout.maxCustomLayouts)). Delete one first.", symbol: "exclamationmark.triangle.fill", duration: 2.5)
                Log.error("fancyZones: custom layout limit reached")
                return nil
            }
            customLayouts.append(l)
        }
        return l
    }

    func duplicate(_ l: ZoneLayout) {
        let names = allLayouts.map(\.name)
        let copy = l.duplicated(name: WorkspaceRules.uniqueName("\(l.name) Copy", existing: names))
        saveCustom(copy)
    }

    func rename(_ layoutID: UUID, to newName: String) {
        guard let i = customLayouts.firstIndex(where: { $0.id == layoutID }) else { return }
        customLayouts[i].name = ZoneLayout.sanitizeName(newName, fallback: customLayouts[i].name)
    }

    func delete(_ layoutID: UUID) {
        guard customLayouts.contains(where: { $0.id == layoutID }) else { return }
        customLayouts.removeAll { $0.id == layoutID }
        var c = config
        c.screenLayouts = c.screenLayouts.filter { $0.value != layoutID }
        if c.defaultLayoutID == layoutID { c.defaultLayoutID = ZoneLayout.priorityGridID }
        config = c
    }

    func screens(using layoutID: UUID) -> [String] {
        NSScreen.screens.filter { layout(for: $0).id == layoutID }.map(\.localizedName)
    }

    // MARK: Editor

    func openEditorForScreenUnderMouse() {
        let screen = WindowAX.screen(containing: WindowAX.mouseLocation) ?? NSScreen.main ?? NSScreen.screens.first
        guard let screen else { HUD.show("No display found", symbol: "exclamationmark.triangle.fill"); return }
        openEditor(layout: layout(for: screen), screen: screen)
    }

    func openEditor(layout: ZoneLayout, screen: NSScreen) {
        editor?.close()
        let screenID = screen.persistentID
        let c = ZoneEditorWindowController(layout: layout, screen: screen,
            onSave: { [weak self] draft in
                guard let self, let saved = self.saveCustom(draft) else { return false }
                self.setLayout(saved.id, forScreen: screenID)
                HUD.show("Saved “\(saved.name)”", symbol: "square.grid.3x3.fill")
                return true
            },
            onClose: { [weak self] in self?.editor = nil })
        editor = c
        c.show()
    }

    func newLayout(kind: ZoneLayoutKind, screen: NSScreen) {
        let names = allLayouts.map(\.name)
        let base: ZoneLayout = kind == .grid
            ? .grid(rows: 2, cols: 2, name: WorkspaceRules.uniqueName("Custom Grid", existing: names))
            : ZoneLayout(name: WorkspaceRules.uniqueName("Custom Canvas", existing: names), kind: .canvas,
                         zones: [Zone(x: 0, y: 0, w: 0.5, h: 1), Zone(x: 0.5, y: 0, w: 0.5, h: 1)])
        openEditor(layout: base, screen: screen)
    }

    // MARK: Snapping operations (shared by drag engine and hotkeys)

    /// The window a hotkey / quick action should act on. When PowerMac itself is
    /// frontmost (menu or settings click), the previously active app is used.
    private func targetWindow() -> (AXUIElement, String)? {
        guard WindowAX.isTrusted else {
            HUD.show("FancyZones needs Accessibility permission", symbol: "lock.shield", duration: 2.5)
            Log.error("fancyZones: accessibility not granted")
            return nil
        }
        let own = ProcessInfo.processInfo.processIdentifier
        var app = NSWorkspace.shared.frontmostApplication
        if app?.processIdentifier == own { app = lastExternalApp }
        guard let app, !app.isTerminated else {
            HUD.show("No window to snap", symbol: "macwindow.badge.plus")
            return nil
        }
        let appName = app.localizedName ?? "App"
        guard let window = WindowAX.focusedWindow(pid: app.processIdentifier) else {
            HUD.show("\(appName) has no window FancyZones can move", symbol: "exclamationmark.triangle.fill", duration: 2.2)
            Log.info("fancyZones: no focused AX window for \(appName)")
            return nil
        }
        if WindowAX.isFullScreen(window) {
            HUD.show("Exit full screen to snap this window", symbol: "arrow.down.right.and.arrow.up.left")
            return nil
        }
        return (window, appName)
    }

    func snapFocusedWindow(toZone index: Int) {
        guard let (window, appName) = targetWindow() else { return }
        guard let frame = WindowAX.frame(window), let screen = WindowAX.screen(for: frame) else {
            HUD.show("Couldn't read the \(appName) window position", symbol: "exclamationmark.triangle.fill")
            Log.error("fancyZones: frame unreadable for \(appName)")
            return
        }
        let l = layout(for: screen)
        guard let target = l.zoneFrame(at: index, in: screen.axVisibleFrame.zRect) else {
            HUD.show("“\(l.name)” has only \(l.zones.count) zone\(l.zones.count == 1 ? "" : "s")", symbol: "square.grid.3x3")
            return
        }
        apply(CGRect(target), to: window, appName: appName, zoneLabel: "zone \(index + 1)")
    }

    func moveFocusedWindow(forward: Bool) {
        guard let (window, appName) = targetWindow() else { return }
        guard let frame = WindowAX.frame(window), let screen = WindowAX.screen(for: frame) else {
            HUD.show("Couldn't read the \(appName) window position", symbol: "exclamationmark.triangle.fill")
            return
        }
        // Screens left-to-right (then top-to-bottom) so ← / → match the physical arrangement.
        let screens = NSScreen.screens.sorted { ($0.axFrame.minX, $0.axFrame.minY) < ($1.axFrame.minX, $1.axFrame.minY) }
        guard let screenIndex = screens.firstIndex(of: screen) else { return }
        let layouts = screens.map { layout(for: $0) }
        let l = layouts[screenIndex]
        let current = l.bestZone(matching: frame.zRect, in: screen.axVisibleFrame.zRect)
        guard let step = ZoneLayout.step(screen: screenIndex, zone: current, forward: forward,
                                         zoneCounts: layouts.map(\.zones.count), acrossScreens: config.moveAcrossMonitors),
              let target = layouts[step.screen].zoneFrame(at: step.zone, in: screens[step.screen].axVisibleFrame.zRect) else {
            HUD.show("“\(l.name)” has no zones", symbol: "square.grid.3x3")
            return
        }
        let label = step.screen == screenIndex ? "zone \(step.zone + 1)" : "zone \(step.zone + 1) on \(screens[step.screen].localizedName)"
        apply(CGRect(target), to: window, appName: appName, zoneLabel: label)
    }

    /// Moves + resizes a window and reports anything the app refused.
    func apply(_ target: CGRect, to window: AXUIElement, appName: String, zoneLabel: String, originalSize: CGSize? = nil) {
        let before = WindowAX.size(window)
        let result = WindowAX.setFrame(window, target)
        switch result {
        case .ok:
            if config.showSnapHUD { HUD.show("\(appName) → \(zoneLabel)", symbol: "rectangle.split.3x1.fill") }
        case .adjusted(let actual):
            HUD.show("\(appName) limited the window size", symbol: "exclamationmark.triangle.fill", duration: 2)
            Log.info("fancyZones: \(appName) adjusted frame to \(Int(actual.width))×\(Int(actual.height)) (wanted \(Int(target.width))×\(Int(target.height)))")
        case .notResizable:
            HUD.show("\(appName)'s window can't be resized — moved only", symbol: "exclamationmark.triangle.fill", duration: 2.2)
            Log.info("fancyZones: \(appName) window is not resizable")
        case .failed(let why):
            HUD.show("Couldn't snap \(appName): \(why)", symbol: "xmark.octagon.fill", duration: 2.5)
            Log.error("fancyZones: snap failed for \(appName): \(why)")
            return
        }
        if let orig = originalSize ?? snapRecord(for: window)?.originalSize ?? before {
            remember(window, originalSize: orig)
        }
    }

    // MARK: Snap records

    func snapRecordOriginal(for window: AXUIElement) -> CGSize? { snapRecord(for: window)?.originalSize }

    private func snapRecord(for window: AXUIElement) -> SnapRecord? {
        snapRecords.first { CFEqual($0.window, window) }
    }

    private func remember(_ window: AXUIElement, originalSize: CGSize) {
        snapRecords.removeAll { CFEqual($0.window, window) }
        snapRecords.append(SnapRecord(window: window, originalSize: originalSize))
        if snapRecords.count > Self.maxSnapRecords { snapRecords.removeFirst(snapRecords.count - Self.maxSnapRecords) }
    }

    func forgetSnap(_ window: AXUIElement) { snapRecords.removeAll { CFEqual($0.window, window) } }

    func makeSettingsView() -> AnyView { AnyView(FancyZonesSettingsView(module: self)) }
}
