import AppKit
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

enum RulerMode: String, Codable, CaseIterable, Identifiable {
    case bounds, horizontal, vertical
    var id: String { rawValue }
    var label: String {
        switch self {
        case .bounds: return "Bounds"
        case .horizontal: return "Horizontal spacing"
        case .vertical: return "Vertical spacing"
        }
    }
    var symbol: String {
        switch self {
        case .bounds: return "rectangle.dashed"
        case .horizontal: return "arrow.left.and.right"
        case .vertical: return "arrow.up.and.down"
        }
    }
}

enum RulerUnit: String, Codable, CaseIterable, Identifiable {
    case points, pixels
    var id: String { rawValue }
    var label: String { self == .points ? "Points" : "Pixels" }
    var short: String { self == .points ? "pt" : "px" }
}

/// On-screen ruler: measure boxes and horizontal/vertical distances on every
/// display. Measurements are made between mouse positions; snapping to edges
/// detected from screen pixels is NOT implemented (it would need Screen Recording).
@MainActor
final class ScreenRulerModule: ObservableObject, PowerModule {
    let id = "screenRuler"
    let name = "Screen Ruler"
    let symbol = "ruler"
    let summary = "Measure anything on screen in points or pixels: drag a box, or measure horizontal and vertical spacing."
    let category = ModuleCategory.input

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_M, [.control, .option])
        var defaultMode: RulerMode = .bounds
        var unit: RulerUnit = .points
        /// nil = follow the branding accent color.
        var colorOverrideHex: String? = nil
        var showHUD = true
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "screenRuler.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
            if oldValue.colorOverrideHex != config.colorOverrideHex { session?.redrawAll() }
        }
    }

    private var active = false
    private var session: RulerSession?

    init() {
        config = SettingsStore.load(Config.self, key: "screenRuler.config") ?? Config()
    }

    func start() { active = true; registerHotkey() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        session?.close()
        session = nil
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.toggle() }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "Open Screen Ruler", symbol: symbol) { [weak self] in self?.open() }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Toggle Screen Ruler", hotkey: config.hotkey)] }

    func toggle() { session == nil ? open() : closeSession() }

    func open() {
        guard session == nil else { return }
        let s = RulerSession(module: self)
        session = s
        s.open()
    }

    func closeSession() {
        session?.close()
        session = nil
    }

    var lineColor: NSColor {
        if let hex = config.colorOverrideHex, let c = RGBAColor(hex: hex) {
            return NSColor(srgbRed: c.r, green: c.g, blue: c.b, alpha: 1)
        }
        return BrandingStore.shared.accentNSColor
    }

    func makeSettingsView() -> AnyView { AnyView(ScreenRulerSettingsView(module: self)) }
}

// MARK: - Session

struct RulerMeasurement {
    let mode: RulerMode
    let start: CGPoint
    var end: CGPoint

    var dx: CGFloat { abs(end.x - start.x) }
    var dy: CGFloat { abs(end.y - start.y) }
    var length: CGFloat { mode == .vertical ? dy : dx }
}

/// One ruler activation: an overlay on every screen plus the shared mode/unit.
@MainActor
final class RulerSession: ObservableObject {
    @Published var mode: RulerMode { didSet { redrawAll() } }
    @Published var unit: RulerUnit {
        didSet {
            module?.config.unit = unit
            redrawAll()
        }
    }

    private weak var module: ScreenRulerModule?
    private var panels: [OverlayPanel] = []
    private var views: [RulerView] = []
    private var keyMonitor: Any?
    private var screenObserver: NSObjectProtocol?
    private var previousApp: NSRunningApplication?
    private var cursorPushed = false
    private var lastCopy: String?

    init(module: ScreenRulerModule) {
        self.module = module
        mode = module.config.defaultMode
        unit = module.config.unit
    }

    var color: NSColor { module?.lineColor ?? BrandingStore.shared.accentNSColor }

    func open() {
        let front = NSWorkspace.shared.frontmostApplication
        if front?.processIdentifier != ProcessInfo.processInfo.processIdentifier { previousApp = front }
        buildOverlays()
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard let self else { return e }
            return self.handleKey(e) ? nil : e
        }
        screenObserver = NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                                                object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.buildOverlays() }
        }
        NSCursor.crosshair.push()
        cursorPushed = true
        NSApp.activate()
        let mouse = NSEvent.mouseLocation
        (panels.first { NSMouseInRect(mouse, $0.frame, false) } ?? panels.first)?.makeKeyAndOrderFront(nil)
    }

    private func buildOverlays() {
        tearDownOverlays()
        for screen in NSScreen.screens {
            let panel = OverlayPanel(screen: screen, ignoresMouse: false, allowsKey: true)
            let view = RulerView(session: self, scale: screen.backingScaleFactor)
            view.frame = NSRect(origin: .zero, size: screen.frame.size)
            view.autoresizingMask = [.width, .height]
            let toolbar = FirstMouseHostingView(rootView: RulerToolbar(session: self))
            let size = toolbar.fittingSize
            // Top centre, just below the menu bar / notch area.
            let topInset = screen.frame.maxY - screen.visibleFrame.maxY + 12
            toolbar.frame = NSRect(x: (screen.frame.width - size.width) / 2, y: screen.frame.height - topInset - size.height,
                                   width: size.width, height: size.height)
            toolbar.autoresizingMask = [.minXMargin, .maxXMargin, .minYMargin]
            view.addSubview(toolbar)
            panel.contentView = view
            panel.orderFrontRegardless()
            panels.append(panel)
            views.append(view)
        }
    }

    private func tearDownOverlays() {
        for p in panels { p.orderOut(nil); p.close() }
        panels.removeAll()
        views.removeAll()
    }

    func close() {
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
        if let screenObserver { NotificationCenter.default.removeObserver(screenObserver) }
        screenObserver = nil
        tearDownOverlays()
        if cursorPushed { NSCursor.pop(); cursorPushed = false }
        if let previousApp, !previousApp.isTerminated { previousApp.activate() }
        previousApp = nil
    }

    /// Called by the toolbar's Close button.
    func requestClose() { module?.closeSession() }

    func clearAll() { for v in views { v.clear() } ; lastCopy = nil }

    func redrawAll() { for v in views { v.needsDisplay = true } }

    private func handleKey(_ e: NSEvent) -> Bool {
        switch Int(e.keyCode) {
        case kVK_Escape: requestClose(); return true
        case kVK_Return, kVK_ANSI_KeypadEnter: copyLast(); return true
        case kVK_ANSI_B: mode = .bounds; return true
        case kVK_ANSI_H: mode = .horizontal; return true
        case kVK_ANSI_V: mode = .vertical; return true
        case kVK_ANSI_U: unit = unit == .points ? .pixels : .points; return true
        default: return false
        }
    }

    // MARK: Formatting / copying

    func value(_ v: CGFloat, scale: CGFloat) -> String {
        switch unit {
        case .pixels: return String(Int((v * scale).rounded()))
        case .points:
            let r = (v * 2).rounded() / 2 // mouse positions are at most half-point precise
            return r == r.rounded() ? String(Int(r)) : String(format: "%.1f", r)
        }
    }

    /// Text shown on the label and copied to the clipboard.
    func text(for m: RulerMeasurement, scale: CGFloat) -> String {
        switch m.mode {
        case .bounds: return "\(value(m.dx, scale: scale)) × \(value(m.dy, scale: scale))"
        case .horizontal: return value(m.dx, scale: scale)
        case .vertical: return value(m.dy, scale: scale)
        }
    }

    func didMeasure(_ m: RulerMeasurement, scale: CGFloat) {
        let t = text(for: m, scale: scale)
        lastCopy = t
        copy(t)
    }

    func copyLast() {
        guard let lastCopy else {
            HUD.show("Drag to measure first", symbol: "ruler")
            return
        }
        copy(lastCopy)
    }

    private func copy(_ t: String) {
        Clipboard.copy(t)
        if module?.config.showHUD ?? true { HUD.show("Copied \(t) \(unit.short)", symbol: "ruler") }
    }
}

/// NSHostingView that reacts to the first click even when its window isn't key
/// (otherwise toolbar buttons on secondary screens need two clicks).
final class FirstMouseHostingView<Content: View>: NSHostingView<Content> {
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
}

// MARK: - Drawing view

final class RulerView: NSView {
    private unowned let session: RulerSession
    private let scale: CGFloat
    private var measurements: [RulerMeasurement] = []
    private var current: RulerMeasurement?

    init(session: RulerSession, scale: CGFloat) {
        self.session = session
        self.scale = scale
        super.init(frame: .zero)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.activeAlways, .inVisibleRect, .cursorUpdate, .mouseMoved], owner: self))
    }

    override func cursorUpdate(with event: NSEvent) { NSCursor.crosshair.set() }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .crosshair) }

    func clear() { measurements.removeAll(); current = nil; needsDisplay = true }

    override func mouseDown(with event: NSEvent) {
        window?.makeKey()
        let p = convert(event.locationInWindow, from: nil)
        current = RulerMeasurement(mode: MainActor.assumeIsolated { session.mode }, start: p, end: p)
        needsDisplay = true
    }

    override func mouseDragged(with event: NSEvent) {
        guard var m = current else { return }
        let p = convert(event.locationInWindow, from: nil)
        let clamped = CGPoint(x: min(max(p.x, 0), bounds.width), y: min(max(p.y, 0), bounds.height))
        switch m.mode {
        case .bounds: m.end = clamped
        case .horizontal: m.end = CGPoint(x: clamped.x, y: m.start.y)
        case .vertical: m.end = CGPoint(x: m.start.x, y: clamped.y)
        }
        current = m
        needsDisplay = true
    }

    override func mouseUp(with event: NSEvent) {
        guard let m = current else { return }
        current = nil
        let moved = m.mode == .bounds ? (m.dx >= 1 || m.dy >= 1) : m.length >= 1
        MainActor.assumeIsolated {
            if moved {
                measurements.append(m)
                session.didMeasure(m, scale: scale)
            } else {
                session.copyLast()
            }
        }
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        // A near-invisible wash so the overlay reliably receives clicks over
        // transparent areas and the user can tell the ruler is active.
        NSColor.black.withAlphaComponent(0.04).setFill()
        bounds.fill()
        let (color, mode) = MainActor.assumeIsolated { (session.color, session.mode) }
        for m in measurements { draw(m, color: color, live: false) }
        if let current { draw(current, color: color, live: true) }
        if current == nil && measurements.isEmpty {
            let hint = "\(mode.label): drag to measure · Return copies · B/H/V modes · U units · Esc closes"
            drawLabel(hint, at: CGPoint(x: bounds.midX, y: bounds.midY), color: color, prominent: false)
        }
    }

    private func draw(_ m: RulerMeasurement, color: NSColor, live: Bool) {
        color.setStroke()
        let label = MainActor.assumeIsolated { session.text(for: m, scale: scale) + " " + session.unit.short }
        switch m.mode {
        case .bounds:
            let r = NSRect(x: min(m.start.x, m.end.x), y: min(m.start.y, m.end.y), width: m.dx, height: m.dy)
            color.withAlphaComponent(0.12).setFill()
            r.fill()
            let path = NSBezierPath(rect: r.insetBy(dx: 0.5, dy: 0.5))
            path.lineWidth = 1
            path.stroke()
            let anchor = live ? CGPoint(x: m.end.x, y: m.end.y) : CGPoint(x: r.midX, y: r.midY)
            drawLabel(label, at: anchor, color: color, prominent: true, offset: live)
        case .horizontal, .vertical:
            drawSpacing(m, color: color)
            let anchor = live ? m.end : CGPoint(x: (m.start.x + m.end.x) / 2, y: (m.start.y + m.end.y) / 2)
            drawLabel(label, at: anchor, color: color, prominent: true, offset: true)
        }
    }

    /// A line between the two points with end caps and tick marks every 10 pt
    /// (taller every 50 pt).
    private func drawSpacing(_ m: RulerMeasurement, color: NSColor) {
        let horizontal = m.mode == .horizontal
        let path = NSBezierPath()
        path.lineWidth = 1
        path.move(to: m.start)
        path.line(to: m.end)
        let cap: CGFloat = 8
        for p in [m.start, m.end] {
            if horizontal { path.move(to: CGPoint(x: p.x, y: p.y - cap)); path.line(to: CGPoint(x: p.x, y: p.y + cap)) }
            else { path.move(to: CGPoint(x: p.x - cap, y: p.y)); path.line(to: CGPoint(x: p.x + cap, y: p.y)) }
        }
        let length = m.length
        let dir: CGFloat = horizontal ? (m.end.x >= m.start.x ? 1 : -1) : (m.end.y >= m.start.y ? 1 : -1)
        var d: CGFloat = 10
        while d < length && d <= 10_000 {
            let tick: CGFloat = d.truncatingRemainder(dividingBy: 50) == 0 ? 6 : 3
            if horizontal {
                let x = m.start.x + d * dir
                path.move(to: CGPoint(x: x, y: m.start.y)); path.line(to: CGPoint(x: x, y: m.start.y + tick))
            } else {
                let y = m.start.y + d * dir
                path.move(to: CGPoint(x: m.start.x, y: y)); path.line(to: CGPoint(x: m.start.x + tick, y: y))
            }
            d += 10
        }
        color.setStroke()
        path.stroke()
    }

    private func drawLabel(_ text: String, at point: CGPoint, color: NSColor, prominent: Bool, offset: Bool = false) {
        let srgb = color.usingColorSpace(.sRGB) ?? color
        let lum = RGBAColor(r: Double(srgb.redComponent), g: Double(srgb.greenComponent), b: Double(srgb.blueComponent)).luminance
        let textColor: NSColor = prominent ? (lum > 0.45 ? .black : .white) : .white
        let bg: NSColor = prominent ? color : NSColor.black.withAlphaComponent(0.7)
        let attrs: [NSAttributedString.Key: Any] = [
            .font: NSFont.monospacedDigitSystemFont(ofSize: prominent ? 13 : 12, weight: .semibold),
            .foregroundColor: textColor,
        ]
        let s = NSAttributedString(string: text, attributes: attrs)
        let size = s.size()
        let pad = CGSize(width: 8, height: 4)
        var box = NSRect(x: point.x - (size.width + pad.width * 2) / 2,
                         y: point.y - (size.height + pad.height * 2) / 2,
                         width: size.width + pad.width * 2, height: size.height + pad.height * 2)
        if offset { box.origin = CGPoint(x: point.x + 14, y: point.y - box.height - 14) }
        // Keep the label on screen.
        box.origin.x = min(max(box.origin.x, 4), bounds.width - box.width - 4)
        box.origin.y = min(max(box.origin.y, 4), bounds.height - box.height - 4)
        bg.setFill()
        NSBezierPath(roundedRect: box, xRadius: 6, yRadius: 6).fill()
        s.draw(at: CGPoint(x: box.minX + pad.width, y: box.minY + pad.height))
    }
}

// MARK: - Toolbar pill

private struct RulerToolbar: View {
    @ObservedObject var session: RulerSession

    var body: some View {
        HStack(spacing: 4) {
            ForEach(RulerMode.allCases) { m in
                Button { session.mode = m } label: {
                    Image(systemName: m.symbol).frame(width: 30, height: 26)
                        .background(RoundedRectangle(cornerRadius: 6).fill(session.mode == m ? Color(nsColor: session.color).opacity(0.3) : .clear))
                }
                .buttonStyle(.plain)
                .help(m.label)
                .accessibilityLabel(m.label)
            }
            Divider().frame(height: 18)
            Button { session.unit = session.unit == .points ? .pixels : .points } label: {
                Text(session.unit.short).font(.system(size: 12, weight: .semibold, design: .monospaced)).frame(width: 30, height: 26)
            }
            .buttonStyle(.plain)
            .help("Units: \(session.unit.label) (U)")
            Button { session.clearAll() } label: { Image(systemName: "eraser").frame(width: 30, height: 26) }
                .buttonStyle(.plain).help("Clear measurements")
            Button { session.requestClose() } label: { Image(systemName: "xmark").frame(width: 30, height: 26) }
                .buttonStyle(.plain).help("Close (Esc)").accessibilityLabel("Close")
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background(.regularMaterial, in: Capsule())
        .overlay(Capsule().stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
        .fixedSize()
    }
}

// MARK: - Settings

private struct ScreenRulerSettingsView: View {
    @ObservedObject var module: ScreenRulerModule
    @ObservedObject private var branding = BrandingStore.shared

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Activation") {
                SettingRow(label: "Shortcut", detail: "Opens the ruler on every display. Esc closes it.") {
                    HotkeyRecorder(hotkey: $module.config.hotkey)
                }
                SettingRow(label: "Start in mode") {
                    Picker("", selection: $module.config.defaultMode) {
                        ForEach(RulerMode.allCases) { Text($0.label).tag($0) }
                    }.labelsHidden().frame(width: 180)
                }
                SettingRow(label: "Units", detail: "Pixels multiply by the display’s scale factor (2× on Retina).") {
                    Picker("", selection: $module.config.unit) {
                        ForEach(RulerUnit.allCases) { Text($0.label).tag($0) }
                    }.labelsHidden().pickerStyle(.segmented).frame(width: 180)
                }
                SettingRow(label: "Show confirmation") {
                    Toggle("", isOn: $module.config.showHUD).labelsHidden().toggleStyle(.switch)
                }
                Button { module.open() } label: { Label("Open Screen Ruler", systemImage: "ruler") }
            }
            SettingsSection(title: "Appearance") {
                SettingRow(label: "Use accent color", detail: "Off lets you pick a custom line color.") {
                    Toggle("", isOn: Binding(
                        get: { module.config.colorOverrideHex == nil },
                        set: { module.config.colorOverrideHex = $0 ? nil : RGBAColor(hex: branding.accentHex)?.hex ?? "#FF3B30" }))
                    .labelsHidden().toggleStyle(.switch)
                }
                if module.config.colorOverrideHex != nil {
                    SettingRow(label: "Line color") {
                        ColorPicker("", selection: Binding(
                            get: { Color(nsColor: module.lineColor) },
                            set: { c in
                                if let s = NSColor(c).usingColorSpace(.sRGB) {
                                    module.config.colorOverrideHex = RGBAColor(r: Double(s.redComponent), g: Double(s.greenComponent), b: Double(s.blueComponent)).hex
                                }
                            }), supportsOpacity: false).labelsHidden()
                    }
                }
            }
            SettingsSection(title: "How to use", footer: "Edge detection (snapping to on-screen edges) is not implemented: measurements use the mouse positions you drag between.") {
                VStack(alignment: .leading, spacing: 4) {
                    Text("• Bounds: drag a box to see width × height.")
                    Text("• Horizontal / Vertical: drag to measure distance along one axis, with ticks every 10 pt.")
                    Text("• Releasing the mouse copies the value; Return copies the last one again.")
                    Text("• Measurements stay until Esc or Clear. Keys: B, H, V switch modes; U toggles units.")
                }.foregroundStyle(.secondary)
            }
        }
    }
}
