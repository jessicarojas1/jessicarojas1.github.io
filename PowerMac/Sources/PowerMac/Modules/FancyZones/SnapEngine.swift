import AppKit
import ApplicationServices
import PowerMacCore
import SwiftUI

/// Drag-to-snap. Watches global mouse events; when the user drags a window
/// (its window-server frame moves, as opposed to selecting text) with the activation
/// modifier held, shows the zone overlay on the screen under the cursor and
/// snaps the window into the highlighted zone(s) on release.
///
/// Global mouse monitors need no permission; the AX calls and the global
/// flagsChanged / keyDown monitors (modifier release, Escape) need Accessibility.
@MainActor
final class SnapEngine {
    private weak var module: FancyZonesModule?
    private var monitors: [Any] = []
    private var drag: DragState?
    private var panel: OverlayPanel?
    private var panelScreenID: String?
    private let model = ZoneOverlayModel()
    private var flashWork: DispatchWorkItem?

    private struct DragState {
        let mouseDownPoint: CGPoint
        var resolved = false
        var ignore = false
        var window: AXUIElement?
        var appName = ""
        var startOrigin = CGPoint.zero
        var startSize = CGSize.zero
        /// Window-server ID + starting frame: used to detect the move because the
        /// app's AX position can lag behind a title-bar drag until release.
        var serverID: CGWindowID?
        var serverStart: CGRect?
        var isWindowDrag = false
        var lastProbe: TimeInterval = 0
        var cancelled = false
        var screen: NSScreen?
        var layout: ZoneLayout?
        var selection: [Int] = []
        /// Original size of a window that was snapped before this drag began.
        var priorOriginal: CGSize?
    }

    /// The cursor may travel this far without the window following before the
    /// drag is treated as a non-window drag (text selection, drawing, …).
    private static let giveUpDistance: CGFloat = 48
    private static let moveThreshold: CGFloat = 2
    private static let probeInterval: TimeInterval = 0.03

    init(module: FancyZonesModule) { self.module = module }

    func start() {
        guard monitors.isEmpty else { return }
        let add: (NSEvent.EventTypeMask, @escaping @MainActor (NSEvent) -> Void) -> Void = { [weak self] mask, handler in
            if let m = NSEvent.addGlobalMonitorForEvents(matching: mask, handler: { e in MainActor.assumeIsolated { handler(e) } }) {
                self?.monitors.append(m)
            } else {
                Log.error("fancyZones: could not install global monitor for \(mask.rawValue)")
            }
        }
        add(.leftMouseDown) { [weak self] _ in self?.mouseDown() }
        add(.leftMouseDragged) { [weak self] _ in self?.mouseDragged() }
        add(.leftMouseUp) { [weak self] _ in self?.mouseUp() }
        add(.flagsChanged) { [weak self] _ in self?.refreshIfDragging() }
        add(.keyDown) { [weak self] e in if e.keyCode == 53 { self?.escape() } }
    }

    func stop() {
        for m in monitors { NSEvent.removeMonitor(m) }
        monitors.removeAll()
        drag = nil
        flashWork?.cancel()
        flashWork = nil
        hideOverlay()
        panel?.close()
        panel = nil
        panelScreenID = nil
    }

    /// Abort any drag in progress (e.g. displays changed).
    func cancel() {
        drag?.cancelled = true
        hideOverlay()
        panel?.close()
        panel = nil
        panelScreenID = nil
    }

    // MARK: Event handling

    private func mouseDown() {
        // The AX lookup is deferred to the first drag event: most clicks never drag.
        drag = DragState(mouseDownPoint: WindowAX.mouseLocation)
    }

    private func resolveWindow(_ d: inout DragState) {
        d.resolved = true
        guard WindowAX.isTrusted else {
            d.ignore = true
            Log.infoPublic("fancyZones: drag ignored (Accessibility permission not granted)")
            return
        }
        guard let module else { d.ignore = true; return }
        let p = WindowAX.mouseLocation
        guard let w = WindowAX.window(atAXPoint: p) ?? WindowAX.window(atAXPoint: d.mouseDownPoint),
              let pid = WindowAX.pid(of: w), pid != ProcessInfo.processInfo.processIdentifier,
              !WindowAX.isFullScreen(w),
              let origin = WindowAX.position(w), let size = WindowAX.size(w) else {
            d.ignore = true
            Log.infoPublic("fancyZones: drag ignored (no movable window under the cursor)")
            return
        }
        if let id = WindowAX.windowServerID(at: d.mouseDownPoint, pid: pid) {
            d.serverID = id
            d.serverStart = WindowAX.windowServerBounds(id)
        }
        d.window = w
        d.appName = NSRunningApplication(processIdentifier: pid)?.localizedName ?? "App"
        d.startOrigin = origin
        d.startSize = size
        d.priorOriginal = module.snapRecordOriginal(for: w)
    }

    private func mouseDragged() {
        guard var d = drag, !d.ignore else { return }
        if !d.resolved { resolveWindow(&d); if d.ignore { drag = d; return } }
        guard let w = d.window else { return }

        if !d.isWindowDrag {
            let now = ProcessInfo.processInfo.systemUptime
            guard now - d.lastProbe >= Self.probeInterval else { drag = d; return }
            d.lastProbe = now
            // Prefer the window server's live frame; fall back to AX.
            let f: (pos: CGPoint, size: CGSize, startPos: CGPoint, startSize: CGSize)
            if let id = d.serverID, let start = d.serverStart, let b = WindowAX.windowServerBounds(id) {
                f = (b.origin, b.size, start.origin, start.size)
            } else if let pos = WindowAX.position(w), let size = WindowAX.size(w) {
                f = (pos, size, d.startOrigin, d.startSize)
            } else { d.ignore = true; drag = d; return }
            if abs(f.size.width - f.startSize.width) > 1 || abs(f.size.height - f.startSize.height) > 1 {
                d.ignore = true  // edge/corner resize, not a move
                Log.infoPublic("fancyZones: drag ignored (window is being resized)")
            } else if hypot(f.pos.x - f.startPos.x, f.pos.y - f.startPos.y) >= Self.moveThreshold {
                d.isWindowDrag = true
                Log.infoPublic("fancyZones: window drag detected")
                beginWindowDrag(&d, window: w, position: WindowAX.position(w) ?? f.pos, size: d.startSize)
            } else {
                let p = WindowAX.mouseLocation
                if hypot(p.x - d.mouseDownPoint.x, p.y - d.mouseDownPoint.y) > Self.giveUpDistance {
                    d.ignore = true
                    Log.infoPublic("fancyZones: drag ignored (window did not follow the cursor)")
                }
            }
            drag = d
            if !d.isWindowDrag { return }
        }
        update(&d)
        drag = d
    }

    /// A previously snapped window being dragged out returns to its pre-snap size.
    private func beginWindowDrag(_ d: inout DragState, window w: AXUIElement, position: CGPoint, size: CGSize) {
        guard let module, let orig = d.priorOriginal else { return }
        module.forgetSnap(w)
        guard module.config.restoreSizeOnUnsnap, size.width > 0,
              abs(orig.width - size.width) > 1 || abs(orig.height - size.height) > 1 else { return }
        let p = WindowAX.mouseLocation
        // Keep the grab point under the cursor at the same relative x.
        let ratio = min(max((p.x - position.x) / size.width, 0), 1)
        let newX = p.x - ratio * orig.width
        WindowAX.setSize(w, orig)
        WindowAX.setPosition(w, CGPoint(x: newX, y: position.y))
    }

    private func refreshIfDragging() {
        guard var d = drag, d.isWindowDrag, !d.ignore else { return }
        update(&d)
        drag = d
    }

    private func update(_ d: inout DragState) {
        guard let module, !d.cancelled else { hideOverlay(); return }
        let flags = NSEvent.modifierFlags
        guard module.config.activation.isSatisfied(flags) else {
            d.selection = []
            hideOverlay()
            return
        }
        let p = WindowAX.mouseLocation
        guard let screen = WindowAX.screen(containing: p) else { hideOverlay(); return }
        if d.screen?.persistentID != screen.persistentID || d.layout == nil {
            d.screen = screen
            d.layout = module.layout(for: screen)
            d.selection = []
        }
        guard let layout = d.layout else { return }
        let vis = screen.axVisibleFrame
        guard vis.width > 0, vis.height > 0 else { hideOverlay(); return }
        // Clamp so the menu bar / Dock area maps onto the nearest zone.
        let nx = min(max((p.x - vis.minX) / vis.width, 0), 1)
        let ny = min(max((p.y - vis.minY) / vis.height, 0), 1)
        let hit = layout.zoneIndex(atX: Double(nx), y: Double(ny))
        let spanning = module.config.effectiveSpanFlag.map { flags.contains($0) } ?? false
        if spanning {
            if let hit, !d.selection.contains(hit) { d.selection.append(hit) }
        } else {
            d.selection = hit.map { [$0] } ?? []
        }
        showOverlay(screen: screen, layout: layout, selection: d.selection)
    }

    private func mouseUp() {
        defer { drag = nil; hideOverlay() }
        guard let module, let d = drag, d.isWindowDrag, !d.ignore else { return }
        guard !d.cancelled, let w = d.window, let screen = d.screen, let layout = d.layout, !d.selection.isEmpty,
              module.config.activation.isSatisfied(NSEvent.modifierFlags) else {
            Log.infoPublic("fancyZones: window released without a zone (key not held, cancelled, or outside zones)")
            return
        }
        Log.infoPublic("fancyZones: window released over a zone; snapping")
        guard let target = layout.unionFrame(of: d.selection, in: screen.axVisibleFrame.zRect) else { return }
        let label = d.selection.count > 1 ? "\(d.selection.count) zones" : "zone \(d.selection[0] + 1)"
        let appName = d.appName
        let original = d.priorOriginal ?? d.startSize
        // Let the window server finish the drag before we set the frame, or some
        // apps apply their own final position after ours.
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.05) { [weak module] in
            MainActor.assumeIsolated {
                module?.apply(CGRect(target), to: w, appName: appName, zoneLabel: label, originalSize: original)
            }
        }
    }

    private func escape() {
        guard drag?.isWindowDrag == true else { return }
        drag?.cancelled = true
        hideOverlay()
    }

    // MARK: Overlay

    private func showOverlay(screen: NSScreen, layout: ZoneLayout, selection: [Int]) {
        guard let module else { return }
        flashWork?.cancel()
        let sid = screen.persistentID
        if panel == nil || panelScreenID != sid {
            panel?.orderOut(nil)
            panel?.close()
            let p = OverlayPanel(screen: screen, ignoresMouse: true)
            p.setSwiftUI(ZoneOverlayView(model: model))
            panel = p
            panelScreenID = sid
        }
        let full = screen.axFrame
        let vis = screen.axVisibleFrame.zRect
        let frames: [CGRect] = layout.zones.indices.compactMap { i in
            layout.zoneFrame(at: i, in: vis).map { CGRect(x: $0.x - full.minX, y: $0.y - full.minY, width: $0.w, height: $0.h) }
        }
        var highlighted = Set(selection)
        var span: CGRect?
        if selection.count > 1, let u = layout.unionRect(of: selection) {
            highlighted.formUnion(layout.zoneIndices(coveredBy: u))
            let f = ZoneLayout.frame(of: u, in: vis, spacing: layout.spacing)
            span = CGRect(x: f.x - full.minX, y: f.y - full.minY, width: f.w, height: f.h)
        }
        model.set(frames: frames, highlighted: highlighted, span: span,
                  opacity: module.config.overlayOpacity, showNumbers: module.config.showZoneNumbers,
                  accent: BrandingStore.shared.accentColor)
        if panel?.isVisible == false { panel?.orderFrontRegardless() }
    }

    private func hideOverlay() {
        if panel?.isVisible == true { panel?.orderOut(nil) }
    }

    /// Briefly shows a screen's layout (after choosing a new one in settings).
    func flash(screen: NSScreen) {
        guard drag?.isWindowDrag != true, let module else { return }
        showOverlay(screen: screen, layout: module.layout(for: screen), selection: [])
        let work = DispatchWorkItem { [weak self] in MainActor.assumeIsolated { self?.hideOverlay() } }
        flashWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.9, execute: work)
    }
}

// MARK: - Overlay view

@MainActor
final class ZoneOverlayModel: ObservableObject {
    @Published private(set) var frames: [CGRect] = []
    @Published private(set) var highlighted: Set<Int> = []
    @Published private(set) var span: CGRect?
    @Published private(set) var opacity: Double = 0.35
    @Published private(set) var showNumbers = true
    @Published private(set) var accent: Color = .accentColor

    /// Assigns only changed values so a drag doesn't re-render on every mouse event.
    func set(frames f: [CGRect], highlighted h: Set<Int>, span s: CGRect?, opacity o: Double, showNumbers n: Bool, accent a: Color) {
        if frames != f { frames = f }
        if highlighted != h { highlighted = h }
        if span != s { span = s }
        if opacity != o { opacity = o }
        if showNumbers != n { showNumbers = n }
        if accent != a { accent = a }
    }
}

struct ZoneOverlayView: View {
    @ObservedObject var model: ZoneOverlayModel

    var body: some View {
        ZStack(alignment: .topLeading) {
            ForEach(Array(model.frames.enumerated()), id: \.offset) { i, f in
                let on = model.highlighted.contains(i)
                RoundedRectangle(cornerRadius: 10)
                    .fill(model.accent.opacity(on ? min(model.opacity + 0.3, 0.95) : model.opacity * 0.45))
                    .overlay(RoundedRectangle(cornerRadius: 10)
                        .stroke(on ? Color.white.opacity(0.9) : model.accent.opacity(0.9), lineWidth: on ? 3 : 1.5))
                    .overlay {
                        if model.showNumbers {
                            Text("\(i + 1)")
                                .font(.system(size: min(64, max(18, min(f.width, f.height) / 4)), weight: .bold, design: .rounded))
                                .foregroundStyle(.white.opacity(on ? 1 : 0.75))
                                .shadow(radius: 3)
                        }
                    }
                    .frame(width: f.width, height: f.height)
                    .offset(x: f.minX, y: f.minY)
            }
            if let s = model.span {
                RoundedRectangle(cornerRadius: 12)
                    .stroke(Color.white, style: StrokeStyle(lineWidth: 3, dash: [10, 6]))
                    .frame(width: s.width, height: s.height)
                    .offset(x: s.minX, y: s.minY)
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
        .allowsHitTesting(false)
    }
}

/// Small static preview of a layout, used in settings and the editor.
struct ZoneThumbnail: View {
    let layout: ZoneLayout
    var aspect: CGFloat = 16.0 / 10.0
    var accentOverride: Color? = nil
    var showNumbers = true

    var body: some View {
        let accent = accentOverride ?? BrandingStore.shared.accentColor
        return GeometryReader { geo in
            let inset: CGFloat = 4
            let W = geo.size.width - inset * 2, H = geo.size.height - inset * 2
            ZStack(alignment: .topLeading) {
                ForEach(Array(layout.zones.enumerated()), id: \.offset) { i, z in
                    RoundedRectangle(cornerRadius: 3)
                        .fill(accent.opacity(0.28))
                        .overlay(RoundedRectangle(cornerRadius: 3).stroke(accent.opacity(0.85), lineWidth: 1))
                        .overlay {
                            if showNumbers && layout.zones.count <= 16 {
                                Text("\(i + 1)").font(.system(size: 9, weight: .semibold)).foregroundStyle(.secondary)
                            }
                        }
                        .frame(width: max(2, z.w * W - 2), height: max(2, z.h * H - 2))
                        .offset(x: inset + z.x * W + 1, y: inset + z.y * H + 1)
                }
            }
        }
        .aspectRatio(aspect, contentMode: .fit)
        .background(RoundedRectangle(cornerRadius: 6).fill(Color(nsColor: .windowBackgroundColor)))
        .overlay(RoundedRectangle(cornerRadius: 6).stroke(Color(nsColor: .separatorColor), lineWidth: 1))
        .accessibilityLabel("\(layout.name), \(layout.zones.count) zones")
    }
}
