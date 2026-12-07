import AppKit
import Carbon.HIToolbox
import PowerMacCore
import QuartzCore
import SwiftUI

/// Find My Mouse, Mouse Highlighter and Mouse Pointer Crosshairs.
///
/// All three use global + local NSEvent MOUSE monitors (no permission needed)
/// and click-through overlay panels, one per screen, rebuilt when the display
/// configuration changes. Drawing is done with CALayers updated inside a
/// CATransaction with implicit animations disabled, so following the cursor is
/// a cheap layer move rather than a view re-render.
@MainActor
final class MouseUtilitiesModule: ObservableObject, PowerModule {
    let id = "mouseUtilities"
    let name = "Mouse Utilities"
    let symbol = "cursorarrow.motionlines"
    let summary = "Find your pointer with a spotlight, highlight clicks for demos, and draw crosshairs through the cursor."
    let category = ModuleCategory.input

    struct Config: Codable, Equatable {
        // Find My Mouse
        var findEnabled = true
        var findHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_F, [.control, .option])
        var spotlightRadius: Double = 110
        var dimOpacity: Double = 0.6
        var findAutoDismissSeconds: Double = 5
        // Mouse Highlighter
        var highlighterEnabled = true
        var highlighterHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_H, [.control, .option])
        /// nil = branding accent.
        var leftClickHex: String? = nil
        var rightClickHex: String = "#FF9500"
        var highlightRadius: Double = 26
        var highlightOpacity: Double = 0.55
        var fadeDuration: Double = 0.6
        /// Keep the circle visible (and following the pointer) while the button is held.
        var highlightWhileHeld = true
        // Crosshairs
        var crosshairsEnabled = true
        var crosshairsHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_X, [.control, .option])
        /// nil = branding accent.
        var crosshairsHex: String? = nil
        var crosshairsThickness: Double = 2
        var crosshairsOpacity: Double = 0.8
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "mouseUtilities.config")
            guard active else { return }
            if !config.findEnabled { find.dismiss() }
            if !config.highlighterEnabled { highlighter.setOn(false) }
            if !config.crosshairsEnabled { crosshairs.setOn(false) }
            if oldValue.findHotkey != config.findHotkey || oldValue.highlighterHotkey != config.highlighterHotkey
                || oldValue.crosshairsHotkey != config.crosshairsHotkey || oldValue.findEnabled != config.findEnabled
                || oldValue.highlighterEnabled != config.highlighterEnabled || oldValue.crosshairsEnabled != config.crosshairsEnabled {
                registerHotkeys()
            }
            crosshairs.applyStyle()
        }
    }

    @Published private(set) var highlighterOn = false
    @Published private(set) var crosshairsOn = false

    private var active = false
    private lazy var find = FindMyMouse(module: self)
    private lazy var highlighter = MouseHighlighter(module: self)
    private lazy var crosshairs = MouseCrosshairs(module: self)

    private var hotkeyIDs: [String] { ["\(id).find", "\(id).highlighter", "\(id).crosshairs"] }

    init() {
        config = SettingsStore.load(Config.self, key: "mouseUtilities.config") ?? Config()
    }

    func start() { active = true; registerHotkeys() }

    func stop() {
        active = false
        for h in hotkeyIDs { HotkeyManager.shared.unregister(id: h) }
        find.dismiss()
        highlighter.setOn(false)
        crosshairs.setOn(false)
    }

    private func registerHotkeys() {
        guard active else { return }
        let m = HotkeyManager.shared
        m.register(id: hotkeyIDs[0], hotkey: config.findEnabled ? config.findHotkey : nil) { [weak self] in self?.findMouse() }
        m.register(id: hotkeyIDs[1], hotkey: config.highlighterEnabled ? config.highlighterHotkey : nil) { [weak self] in self?.toggleHighlighter() }
        m.register(id: hotkeyIDs[2], hotkey: config.crosshairsEnabled ? config.crosshairsHotkey : nil) { [weak self] in self?.toggleCrosshairs() }
    }

    var quickActions: [QuickAction] {
        var out: [QuickAction] = []
        if config.findEnabled { out.append(QuickAction(title: "Find My Mouse", symbol: "scope") { [weak self] in self?.findMouse() }) }
        if config.highlighterEnabled {
            out.append(QuickAction(title: highlighterOn ? "Stop Highlighting Clicks" : "Highlight Clicks", symbol: "cursorarrow.click.2") { [weak self] in self?.toggleHighlighter() })
        }
        if config.crosshairsEnabled {
            out.append(QuickAction(title: crosshairsOn ? "Hide Crosshairs" : "Show Crosshairs", symbol: "plus.viewfinder") { [weak self] in self?.toggleCrosshairs() })
        }
        return out
    }

    var shortcuts: [ShortcutInfo] {
        [
            ShortcutInfo(title: "Find My Mouse", hotkey: config.findEnabled ? config.findHotkey : nil),
            ShortcutInfo(title: "Toggle Mouse Highlighter", hotkey: config.highlighterEnabled ? config.highlighterHotkey : nil),
            ShortcutInfo(title: "Toggle Mouse Pointer Crosshairs", hotkey: config.crosshairsEnabled ? config.crosshairsHotkey : nil),
        ]
    }

    func findMouse() {
        guard active, config.findEnabled else { return }
        find.toggle()
    }

    func toggleHighlighter() {
        guard active, config.highlighterEnabled else { return }
        highlighter.setOn(!highlighter.isOn)
        HUD.show(highlighter.isOn ? "Mouse Highlighter on" : "Mouse Highlighter off", symbol: "cursorarrow.click.2")
    }

    func toggleCrosshairs() {
        guard active, config.crosshairsEnabled else { return }
        crosshairs.setOn(!crosshairs.isOn)
    }

    fileprivate func stateChanged() {
        highlighterOn = highlighter.isOn
        crosshairsOn = crosshairs.isOn
    }

    /// nil fallback = branding accent.
    static func color(_ hex: String?, fallback: NSColor? = nil) -> NSColor {
        guard let hex, let c = RGBAColor(hex: hex) else { return fallback ?? BrandingStore.shared.accentNSColor }
        return NSColor(srgbRed: c.r, green: c.g, blue: c.b, alpha: 1)
    }

    func makeSettingsView() -> AnyView { AnyView(MouseUtilitiesSettingsView(module: self)) }
}

// MARK: - Shared overlay plumbing

/// One click-through panel per screen hosting a layer-backed view, rebuilt on
/// display changes. `onRebuild` lets the owner re-add its layers.
@MainActor
final class ScreenOverlaySet {
    private(set) var entries: [(screen: NSScreen, panel: OverlayPanel, root: CALayer)] = []
    private var observer: NSObjectProtocol?
    var onRebuild: (() -> Void)?

    var isShown: Bool { !entries.isEmpty }

    func show() {
        guard !isShown else { return }
        build()
        observer = NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                                          object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.isShown else { return }
                self.build()
                self.onRebuild?()
            }
        }
    }

    func hide() {
        if let observer { NotificationCenter.default.removeObserver(observer) }
        observer = nil
        for e in entries { e.panel.orderOut(nil); e.panel.close() }
        entries.removeAll()
    }

    private func build() {
        for e in entries { e.panel.orderOut(nil); e.panel.close() }
        entries.removeAll()
        for screen in NSScreen.screens {
            let panel = OverlayPanel(screen: screen, ignoresMouse: true)
            let view = NSView(frame: NSRect(origin: .zero, size: screen.frame.size))
            view.wantsLayer = true
            let root = CALayer()
            root.frame = view.bounds
            root.contentsScale = screen.backingScaleFactor
            view.layer = root
            view.wantsLayer = true
            panel.contentView = view
            panel.orderFrontRegardless()
            entries.append((screen, panel, root))
        }
    }

    /// Converts a global AppKit point to the entry's layer coordinates.
    static func local(_ p: CGPoint, in screen: NSScreen) -> CGPoint {
        CGPoint(x: p.x - screen.frame.minX, y: p.y - screen.frame.minY)
    }
}

/// Paired global + local NSEvent monitors (local ones see events delivered to
/// PowerMac's own windows, which global monitors don't).
@MainActor
final class MouseMonitors {
    private var tokens: [Any] = []

    func install(_ mask: NSEvent.EventTypeMask, handler: @escaping @MainActor (NSEvent) -> Void) {
        if let g = NSEvent.addGlobalMonitorForEvents(matching: mask, handler: { e in
            MainActor.assumeIsolated { handler(e) }
        }) { tokens.append(g) }
        if let l = NSEvent.addLocalMonitorForEvents(matching: mask, handler: { e in
            MainActor.assumeIsolated { handler(e) }
            return e
        }) { tokens.append(l) }
    }

    func removeAll() {
        for t in tokens { NSEvent.removeMonitor(t) }
        tokens.removeAll()
    }
}

private func withoutAnimation(_ body: () -> Void) {
    CATransaction.begin()
    CATransaction.setDisableActions(true)
    body()
    CATransaction.commit()
}

// MARK: - Find My Mouse

@MainActor
final class FindMyMouse {
    private unowned let module: MouseUtilitiesModule
    private let overlays = ScreenOverlaySet()
    private let monitors = MouseMonitors()
    private var shapes: [CAShapeLayer] = []
    private var rings: [CAShapeLayer] = []
    private var timer: Timer?
    private static let escID = "mouseUtilities.find.escape"

    init(module: MouseUtilitiesModule) {
        self.module = module
        overlays.onRebuild = { [weak self] in self?.addLayers() }
    }

    func toggle() { overlays.isShown ? dismiss() : show() }

    private func show() {
        overlays.show()
        addLayers()
        monitors.install([.mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]) { [weak self] _ in self?.update() }
        monitors.install([.leftMouseDown, .rightMouseDown, .otherMouseDown]) { [weak self] _ in self?.dismiss() }
        // Esc without Accessibility: a temporary Carbon hotkey, released on dismiss.
        HotkeyManager.shared.register(id: Self.escID, hotkey: Hotkey(keyCode: UInt32(kVK_Escape), modifiers: 0)) { [weak self] in self?.dismiss() }
        let secs = module.config.findAutoDismissSeconds
        if secs > 0 {
            timer = Timer.scheduledTimer(withTimeInterval: secs, repeats: false) { [weak self] _ in
                MainActor.assumeIsolated { self?.dismiss() }
            }
        }
    }

    func dismiss() {
        timer?.invalidate()
        timer = nil
        monitors.removeAll()
        HotkeyManager.shared.unregister(id: Self.escID)
        overlays.hide()
        shapes.removeAll()
        rings.removeAll()
    }

    private func addLayers() {
        shapes.removeAll()
        rings.removeAll()
        let cfg = module.config
        for e in overlays.entries {
            let dim = CAShapeLayer()
            dim.frame = e.root.bounds
            dim.fillRule = .evenOdd
            dim.fillColor = NSColor.black.withAlphaComponent(min(max(cfg.dimOpacity, 0.1), 0.95)).cgColor
            let ring = CAShapeLayer()
            ring.frame = e.root.bounds
            ring.fillColor = nil
            ring.strokeColor = BrandingStore.shared.accentNSColor.cgColor
            ring.lineWidth = 3
            e.root.addSublayer(dim)
            e.root.addSublayer(ring)
            let fade = CABasicAnimation(keyPath: "opacity")
            fade.fromValue = 0
            fade.toValue = 1
            fade.duration = 0.18
            dim.add(fade, forKey: "fadeIn")
            shapes.append(dim)
            rings.append(ring)
        }
        update()
    }

    private func update() {
        let mouse = NSEvent.mouseLocation
        let r = CGFloat(min(max(module.config.spotlightRadius, 30), 400))
        withoutAnimation {
            for (i, e) in overlays.entries.enumerated() where i < shapes.count {
                let p = ScreenOverlaySet.local(mouse, in: e.screen)
                let circle = CGRect(x: p.x - r, y: p.y - r, width: r * 2, height: r * 2)
                let path = CGMutablePath()
                path.addRect(e.root.bounds)
                path.addEllipse(in: circle) // even-odd → a hole (off-screen circles leave the dim intact)
                shapes[i].path = path
                rings[i].path = CGPath(ellipseIn: circle, transform: nil)
            }
        }
    }
}

// MARK: - Mouse Highlighter

@MainActor
final class MouseHighlighter {
    private unowned let module: MouseUtilitiesModule
    private let overlays = ScreenOverlaySet()
    private let monitors = MouseMonitors()
    /// Circles currently held down, keyed by button (0 left, 1 right, 2+ other).
    private var held: [Int: CAShapeLayer] = [:]

    init(module: MouseUtilitiesModule) { self.module = module }

    var isOn: Bool { overlays.isShown }

    func setOn(_ on: Bool) {
        if on == isOn { return }
        if on {
            overlays.onRebuild = { [weak self] in self?.held.removeAll() }
            overlays.show()
            monitors.install([.leftMouseDown, .rightMouseDown]) { [weak self] e in self?.down(e) }
            monitors.install([.leftMouseUp, .rightMouseUp]) { [weak self] e in self?.up(e) }
            monitors.install([.leftMouseDragged, .rightMouseDragged]) { [weak self] e in self?.dragged(e) }
        } else {
            monitors.removeAll()
            held.removeAll()
            overlays.hide()
        }
        module.stateChangedFromTool()
    }

    private func button(_ e: NSEvent) -> Int {
        switch e.type {
        case .leftMouseDown, .leftMouseUp, .leftMouseDragged: return 0
        default: return 1
        }
    }

    private func entry(for p: CGPoint) -> (screen: NSScreen, panel: OverlayPanel, root: CALayer)? {
        overlays.entries.first { NSMouseInRect(p, $0.screen.frame, false) }
    }

    private func down(_ e: NSEvent) {
        let p = NSEvent.mouseLocation
        guard let target = entry(for: p) else { return }
        let cfg = module.config
        let b = button(e)
        let color = b == 0 ? MouseUtilitiesModule.color(cfg.leftClickHex) : MouseUtilitiesModule.color(cfg.rightClickHex, fallback: .systemOrange)
        let r = CGFloat(min(max(cfg.highlightRadius, 8), 120))
        let layer = CAShapeLayer()
        layer.path = CGPath(ellipseIn: CGRect(x: -r, y: -r, width: r * 2, height: r * 2), transform: nil)
        layer.fillColor = color.withAlphaComponent(min(max(cfg.highlightOpacity, 0.1), 1)).cgColor
        layer.strokeColor = color.cgColor
        layer.lineWidth = 2
        withoutAnimation {
            layer.position = ScreenOverlaySet.local(p, in: target.screen)
            target.root.addSublayer(layer)
        }
        if cfg.highlightWhileHeld {
            if let old = held[b] { fadeOut(old) }
            held[b] = layer
        } else {
            fadeOut(layer)
        }
    }

    private func dragged(_ e: NSEvent) {
        guard let layer = held[button(e)] else { return }
        let p = NSEvent.mouseLocation
        guard let target = entry(for: p) else { return }
        withoutAnimation {
            if layer.superlayer !== target.root { target.root.addSublayer(layer) }
            layer.position = ScreenOverlaySet.local(p, in: target.screen)
        }
    }

    private func up(_ e: NSEvent) {
        guard let layer = held.removeValue(forKey: button(e)) else { return }
        fadeOut(layer)
    }

    private func fadeOut(_ layer: CAShapeLayer) {
        let d = min(max(module.config.fadeDuration, 0.1), 3)
        CATransaction.begin()
        CATransaction.setAnimationDuration(d)
        CATransaction.setCompletionBlock { layer.removeFromSuperlayer() }
        let anim = CABasicAnimation(keyPath: "opacity")
        anim.fromValue = layer.opacity
        anim.toValue = 0
        anim.duration = d
        layer.opacity = 0
        layer.add(anim, forKey: "fade")
        CATransaction.commit()
    }
}

// MARK: - Crosshairs

@MainActor
final class MouseCrosshairs {
    private unowned let module: MouseUtilitiesModule
    private let overlays = ScreenOverlaySet()
    private let monitors = MouseMonitors()
    private var lines: [(h: CALayer, v: CALayer)] = []

    init(module: MouseUtilitiesModule) {
        self.module = module
        overlays.onRebuild = { [weak self] in self?.addLayers() }
    }

    var isOn: Bool { overlays.isShown }

    func setOn(_ on: Bool) {
        if on == isOn { return }
        if on {
            overlays.show()
            addLayers()
            monitors.install([.mouseMoved, .leftMouseDragged, .rightMouseDragged, .otherMouseDragged]) { [weak self] _ in self?.update() }
        } else {
            monitors.removeAll()
            lines.removeAll()
            overlays.hide()
        }
        module.stateChangedFromTool()
    }

    private func addLayers() {
        lines.removeAll()
        for e in overlays.entries {
            let h = CALayer(), v = CALayer()
            e.root.addSublayer(h)
            e.root.addSublayer(v)
            lines.append((h, v))
        }
        applyStyle()
    }

    func applyStyle() {
        guard isOn else { return }
        let cfg = module.config
        let color = MouseUtilitiesModule.color(cfg.crosshairsHex).withAlphaComponent(min(max(cfg.crosshairsOpacity, 0.1), 1)).cgColor
        withoutAnimation {
            for l in lines { l.h.backgroundColor = color; l.v.backgroundColor = color }
        }
        update()
    }

    private func update() {
        let mouse = NSEvent.mouseLocation
        let t = CGFloat(min(max(module.config.crosshairsThickness, 1), 20))
        withoutAnimation {
            for (i, e) in overlays.entries.enumerated() where i < lines.count {
                let onScreen = NSMouseInRect(mouse, e.screen.frame, false)
                lines[i].h.isHidden = !onScreen
                lines[i].v.isHidden = !onScreen
                guard onScreen else { continue }
                let p = ScreenOverlaySet.local(mouse, in: e.screen)
                let b = e.root.bounds
                lines[i].h.frame = CGRect(x: 0, y: p.y - t / 2, width: b.width, height: t)
                lines[i].v.frame = CGRect(x: p.x - t / 2, y: 0, width: t, height: b.height)
            }
        }
    }
}

extension MouseUtilitiesModule {
    fileprivate func stateChangedFromTool() { stateChanged() }
}

// MARK: - Settings

private struct MouseUtilitiesSettingsView: View {
    @ObservedObject var module: MouseUtilitiesModule

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Find My Mouse", footer: "Dims every display except a spotlight around the pointer. Click, press Esc or wait to dismiss.") {
                SettingRow(label: "Enabled") { toggle(\.findEnabled) }
                if module.config.findEnabled {
                    SettingRow(label: "Shortcut") { HotkeyRecorder(hotkey: $module.config.findHotkey) }
                    slider("Spotlight radius", \.spotlightRadius, 40...300, step: 10, format: "%.0f pt")
                    slider("Dim opacity", \.dimOpacity, 0.2...0.9, step: 0.05, format: "%.0f%%", scale: 100)
                    slider("Dismiss after", \.findAutoDismissSeconds, 0...30, step: 1, format: "%.0f s", detail: "0 keeps it until you click or press Esc.")
                    Button { module.findMouse() } label: { Label("Find My Mouse", systemImage: "scope") }
                }
            }
            SettingsSection(title: "Mouse Highlighter", footer: "Shows a fading circle wherever you click — useful for screen recordings and demos.") {
                SettingRow(label: "Enabled") { toggle(\.highlighterEnabled) }
                if module.config.highlighterEnabled {
                    SettingRow(label: "Shortcut", detail: "Turns highlighting on and off.") { HotkeyRecorder(hotkey: $module.config.highlighterHotkey) }
                    SettingRow(label: "Left click color", detail: "Off uses the accent color.") {
                        HStack {
                            if module.config.leftClickHex != nil { colorPicker(optional: \.leftClickHex) }
                            Toggle("", isOn: Binding(
                                get: { module.config.leftClickHex != nil },
                                set: { module.config.leftClickHex = $0 ? BrandingStore.shared.accentHex : nil }))
                            .labelsHidden().toggleStyle(.switch)
                        }
                    }
                    SettingRow(label: "Right click color") { colorPicker(required: \.rightClickHex) }
                    slider("Radius", \.highlightRadius, 10...80, step: 2, format: "%.0f pt")
                    slider("Opacity", \.highlightOpacity, 0.2...1, step: 0.05, format: "%.0f%%", scale: 100)
                    slider("Fade duration", \.fadeDuration, 0.2...2, step: 0.1, format: "%.1f s")
                    SettingRow(label: "Keep visible while the button is held") { toggle(\.highlightWhileHeld) }
                    Button { module.toggleHighlighter() } label: {
                        Label(module.highlighterOn ? "Stop Highlighting" : "Start Highlighting", systemImage: "cursorarrow.click.2")
                    }
                }
            }
            SettingsSection(title: "Mouse Pointer Crosshairs", footer: "Draws lines through the pointer across the display it is on.") {
                SettingRow(label: "Enabled") { toggle(\.crosshairsEnabled) }
                if module.config.crosshairsEnabled {
                    SettingRow(label: "Shortcut") { HotkeyRecorder(hotkey: $module.config.crosshairsHotkey) }
                    SettingRow(label: "Custom color", detail: "Off uses the accent color.") {
                        HStack {
                            if module.config.crosshairsHex != nil { colorPicker(optional: \.crosshairsHex) }
                            Toggle("", isOn: Binding(
                                get: { module.config.crosshairsHex != nil },
                                set: { module.config.crosshairsHex = $0 ? BrandingStore.shared.accentHex : nil }))
                            .labelsHidden().toggleStyle(.switch)
                        }
                    }
                    slider("Thickness", \.crosshairsThickness, 1...10, step: 1, format: "%.0f pt")
                    slider("Opacity", \.crosshairsOpacity, 0.2...1, step: 0.05, format: "%.0f%%", scale: 100)
                    Button { module.toggleCrosshairs() } label: {
                        Label(module.crosshairsOn ? "Hide Crosshairs" : "Show Crosshairs", systemImage: "plus.viewfinder")
                    }
                }
            }
        }
    }

    private func toggle(_ kp: WritableKeyPath<MouseUtilitiesModule.Config, Bool>) -> some View {
        Toggle("", isOn: Binding(get: { module.config[keyPath: kp] }, set: { module.config[keyPath: kp] = $0 }))
            .labelsHidden().toggleStyle(.switch)
    }

    private func slider(_ label: String, _ kp: WritableKeyPath<MouseUtilitiesModule.Config, Double>, _ range: ClosedRange<Double>,
                        step: Double, format: String, scale: Double = 1, detail: String? = nil) -> some View {
        SettingRow(label: label, detail: detail) {
            HStack {
                Slider(value: Binding(get: { module.config[keyPath: kp] }, set: { module.config[keyPath: kp] = $0 }), in: range, step: step)
                    .frame(width: 180)
                Text(String(format: format, module.config[keyPath: kp] * scale)).monospacedDigit().frame(width: 56, alignment: .trailing)
            }
        }
    }

    private static func hex(from c: Color) -> String? {
        guard let s = NSColor(c).usingColorSpace(.sRGB) else { return nil }
        return RGBAColor(r: Double(s.redComponent), g: Double(s.greenComponent), b: Double(s.blueComponent)).hex
    }

    private func colorPicker(optional kp: WritableKeyPath<MouseUtilitiesModule.Config, String?>) -> some View {
        ColorPicker("", selection: Binding(
            get: { Color(nsColor: MouseUtilitiesModule.color(module.config[keyPath: kp])) },
            set: { if let h = Self.hex(from: $0) { module.config[keyPath: kp] = h } }), supportsOpacity: false).labelsHidden()
    }

    private func colorPicker(required kp: WritableKeyPath<MouseUtilitiesModule.Config, String>) -> some View {
        ColorPicker("", selection: Binding(
            get: { Color(nsColor: MouseUtilitiesModule.color(module.config[keyPath: kp], fallback: .systemOrange)) },
            set: { if let h = Self.hex(from: $0) { module.config[keyPath: kp] = h } }), supportsOpacity: false).labelsHidden()
    }
}
