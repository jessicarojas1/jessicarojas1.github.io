import AppKit
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

/// One use of Zoom & Draw: a full-screen panel on one display.
/// `image` is nil when drawing over the live screen.
@MainActor
final class ZoomDrawSession: ObservableObject {
    enum Backdrop { case none, white, black }

    @Published var tool: DrawTool = .pen
    @Published var color: DrawColor { didSet { module?.config.color = color } }
    @Published var width: Double { didSet { module?.config.penWidth = width } }
    @Published var backdrop: Backdrop = .none { didSet { canvas.apply(backdrop: backdrop) } }
    @Published private(set) var drawing = Drawing()
    @Published private(set) var scale: Double
    @Published private(set) var message: String?

    let image: CGImage?
    private weak var module: ZoomDrawModule?
    private let screen: NSScreen
    private let canvas: ZoomDrawCanvas
    private var viewport: ZoomViewport
    /// Drawing holds the view still; otherwise a zoomed view follows the mouse.
    private var held: Bool
    private var panel: OverlayPanel?
    private var toolbar: NSView?
    private var keyMonitor: Any?
    private var observers: [NSObjectProtocol] = []
    private var previousApp: NSRunningApplication?
    private var cursorPushed = false
    private var messageWork: DispatchWorkItem?

    init(module: ZoomDrawModule, screen: NSScreen, image: CGImage?) {
        self.module = module
        self.screen = screen
        self.image = image
        color = module.config.color
        width = module.config.penWidth
        held = image == nil
        let m = NSEvent.mouseLocation
        viewport = ZoomViewport(size: screen.frame.size, scale: image == nil ? 1 : module.config.startScale,
                                cursor: CGPoint(x: m.x - screen.frame.minX, y: m.y - screen.frame.minY))
        scale = viewport.scale
        canvas = ZoomDrawCanvas(size: screen.frame.size, image: image, backingScale: screen.backingScaleFactor)
        canvas.session = self
        canvas.show(viewport)
    }

    // MARK: Lifecycle

    func open() {
        let front = NSWorkspace.shared.frontmostApplication
        if front?.processIdentifier != ProcessInfo.processInfo.processIdentifier { previousApp = front }

        let p = OverlayPanel(screen: screen, ignoresMouse: false, allowsKey: true)
        p.acceptsMouseMovedEvents = true
        // The window server sends clicks on fully transparent pixels to the app below.
        p.backgroundColor = NSColor.black.withAlphaComponent(image == nil ? 0.02 : 1)
        let root = NSView(frame: NSRect(origin: .zero, size: screen.frame.size))
        root.addSubview(canvas)
        let bar = FirstMouseHostingView(rootView: ZoomDrawToolbar(session: self))
        let size = bar.fittingSize
        let topInset = screen.frame.maxY - screen.visibleFrame.maxY + 12
        bar.frame = NSRect(x: (screen.frame.width - size.width) / 2, y: screen.frame.height - topInset - size.height,
                           width: size.width, height: size.height)
        bar.isHidden = !(module?.config.showToolbar ?? true)
        root.addSubview(bar)
        toolbar = bar
        p.contentView = root
        panel = p

        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard let self, self.panel?.isKeyWindow == true else { return e }
            return self.handleKey(e) ? nil : e
        }
        let nc = NotificationCenter.default
        // The image and panel fit one display arrangement only.
        observers.append(nc.addObserver(forName: NSApplication.didChangeScreenParametersNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.module?.closeSession() }
        })
        // Switching to another app must never leave a covering panel that ignores Esc.
        observers.append(nc.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.module?.closeSession(restoreFocus: false) }
        })
        NSCursor.crosshair.push()
        cursorPushed = true
        NSApp.activate()
        p.makeKeyAndOrderFront(nil)
        p.makeFirstResponder(canvas)
    }

    func close(restoreFocus: Bool) {
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
        for o in observers { NotificationCenter.default.removeObserver(o) }
        observers.removeAll()
        messageWork?.cancel()
        panel?.orderOut(nil)
        panel?.contentView = nil
        panel?.close()
        panel = nil
        toolbar = nil
        if cursorPushed { NSCursor.pop(); cursorPushed = false }
        if restoreFocus, let previousApp, !previousApp.isTerminated { previousApp.activate() }
        previousApp = nil
    }

    func requestClose() { module?.closeSession() }

    // MARK: View

    private func refresh() {
        scale = viewport.scale
        canvas.show(viewport)
    }

    func mouseMoved(to p: CGPoint) {
        guard !held else { return }
        viewport.pan(toCursor: p)
        refresh()
    }

    func zoom(by factor: Double, around p: CGPoint) {
        guard image != nil, factor.isFinite, factor > 0 else { return }
        viewport.zoom(to: viewport.scale * factor, around: p)
        refresh()
    }

    /// Right-click: stop holding the view, or close when there is nothing to pan.
    func rightClick(at p: CGPoint) {
        guard image != nil, held else { requestClose(); return }
        held = false
        drawing.end()
        canvas.sync(drawing)
        mouseMoved(to: p)
    }

    // MARK: Drawing

    func beginStroke(at p: CGPoint, straight: Bool) {
        held = true
        let t = tool == .pen && straight ? .line : tool
        // Widths are on-screen points, so a stroke looks the same at any zoom when drawn.
        let w = (t == .highlighter ? width * 4 : width) / viewport.scale
        drawing.begin(DrawStroke(tool: t, color: color, width: w, start: viewport.imagePoint(p)))
        canvas.sync(drawing)
    }
    func extendStroke(to p: CGPoint) {
        guard drawing.current != nil else { return }
        drawing.extend(to: viewport.imagePoint(p))
        canvas.sync(drawing)
    }
    func endStroke() { drawing.end(); canvas.sync(drawing) }
    func undo() { drawing.undo(); canvas.sync(drawing) }
    func clear() { drawing.clear(); canvas.sync(drawing) }

    func adjustWidth(_ delta: Double) {
        width = min(max(width + delta, ZoomDrawModule.penWidths.lowerBound), ZoomDrawModule.penWidths.upperBound)
        say("Width \(Int(width))")
    }

    func copyPicture() {
        guard image != nil || backdrop != .none else {
            say("Copy works when zoomed or on a board")
            return
        }
        guard let picture = canvas.picture(viewport, drawing: drawing, backdrop: backdrop) else {
            say("Couldn’t copy")
            Log.errorPublic("zoomDraw: could not render the picture")
            return
        }
        let pb = NSPasteboard.general
        pb.clearContents()
        say(pb.writeObjects([NSImage(cgImage: picture, size: screen.frame.size)]) ? "Copied" : "Couldn’t copy")
    }

    private func say(_ text: String) {
        message = text
        messageWork?.cancel()
        let work = DispatchWorkItem { [weak self] in MainActor.assumeIsolated { self?.message = nil } }
        messageWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 1.6, execute: work)
    }

    // MARK: Keys

    private func handleKey(_ e: NSEvent) -> Bool {
        let mods = e.modifierFlags.intersection([.command, .option, .control])
        let key = e.charactersIgnoringModifiers?.lowercased().first
        if mods == .command {
            switch key {
            case "z": undo(); return true
            case "c": copyPicture(); return true
            default: return false
            }
        }
        guard mods.isEmpty else { return false }
        switch Int(e.keyCode) {
        case kVK_Escape: requestClose(); return true
        case kVK_Delete: undo(); return true
        case kVK_UpArrow: zoom(by: 1.25, around: canvas.cursor); return true
        case kVK_DownArrow: zoom(by: 0.8, around: canvas.cursor); return true
        default: break
        }
        // Swallow every other plain key so typing never beeps or reaches a control.
        guard let key else { return true }
        if let c = DrawColor.forKey(key) { color = c; return true }
        if let n = key.wholeNumberValue, DrawTool.allCases.indices.contains(n - 1) { tool = DrawTool.allCases[n - 1]; return true }
        switch key {
        case "w": backdrop = backdrop == .white ? .none : .white
        case "k": backdrop = backdrop == .black ? .none : .black
        case "e": clear()
        case "t": toolbar?.isHidden.toggle(); module?.config.showToolbar = toolbar?.isHidden == false
        case "[": adjustWidth(-1)
        case "]": adjustWidth(1)
        default: break
        }
        return true
    }
}

// MARK: - Canvas

/// Shows the image and strokes with Core Animation, so panning a Retina-sized
/// image only moves layers instead of redrawing pixels. Bottom-left origin throughout.
final class ZoomDrawCanvas: NSView {
    weak var session: ZoomDrawSession?
    private let imageLayer = CALayer()
    private let boardLayer = CALayer()
    private let inkLayer = CALayer()
    private let image: CGImage?
    private let backingScale: CGFloat
    /// Strokes currently shown, one layer each.
    private var shown: [DrawStroke] = []

    init(size: CGSize, image: CGImage?, backingScale: CGFloat) {
        self.image = image
        self.backingScale = backingScale
        super.init(frame: NSRect(origin: .zero, size: size))
        let root = CALayer()
        root.masksToBounds = true
        layer = root
        wantsLayer = true
        imageLayer.contents = image
        for l in [imageLayer, boardLayer] {
            l.frame = CGRect(origin: .zero, size: size)
            root.addSublayer(l)
        }
        boardLayer.isHidden = true
        inkLayer.anchorPoint = .zero
        inkLayer.bounds = CGRect(origin: .zero, size: size)
        root.addSublayer(inkLayer)
    }

    @available(*, unavailable)
    required init?(coder: NSCoder) { fatalError("not used") }

    /// Changes layers without Core Animation's default fades.
    private func instantly(_ change: () -> Void) {
        CATransaction.begin()
        CATransaction.setDisableActions(true)
        change()
        CATransaction.commit()
    }

    func show(_ v: ZoomViewport) {
        instantly {
            imageLayer.contentsRect = v.unitRect
            inkLayer.setAffineTransform(Self.transform(v))
            // Keep strokes sharp when magnified.
            for case let l as CAShapeLayer in inkLayer.sublayers ?? [] { l.contentsScale = backingScale * v.scale }
        }
    }

    private static func transform(_ v: ZoomViewport) -> CGAffineTransform {
        CGAffineTransform(a: v.scale, b: 0, c: 0, d: v.scale, tx: -v.origin.x * v.scale, ty: -v.origin.y * v.scale)
    }

    func apply(backdrop: ZoomDrawSession.Backdrop) {
        instantly {
            boardLayer.isHidden = backdrop == .none
            boardLayer.backgroundColor = Self.boardColor(backdrop)
        }
    }

    private static func boardColor(_ b: ZoomDrawSession.Backdrop) -> CGColor {
        b == .black ? CGColor(gray: 0.08, alpha: 1) : CGColor(gray: 1, alpha: 1)
    }

    func sync(_ d: Drawing) {
        let want = d.strokes + (d.current.map { [$0] } ?? [])
        instantly {
            var layers = (inkLayer.sublayers ?? []).compactMap { $0 as? CAShapeLayer }
            while layers.count > want.count { layers.removeLast().removeFromSuperlayer() }
            for (i, s) in want.enumerated() {
                if i < layers.count {
                    // Comparing ends is enough to skip finished strokes cheaply.
                    if shown[i].points.count == s.points.count, shown[i].points.last == s.points.last,
                       shown[i].points[0] == s.points[0], shown[i].tool == s.tool { continue }
                    Self.style(layers[i], s)
                } else {
                    let l = CAShapeLayer()
                    l.contentsScale = imageLayerScale
                    Self.style(l, s)
                    inkLayer.addSublayer(l)
                }
            }
        }
        shown = want
    }

    private var imageLayerScale: CGFloat { backingScale * max(inkLayer.affineTransform().a, 1) }

    private static func style(_ l: CAShapeLayer, _ s: DrawStroke) {
        l.path = path(s)
        l.strokeColor = cgColor(s)
        l.fillColor = nil
        l.lineWidth = s.width
        l.lineCap = .round
        l.lineJoin = .round
    }

    private static func cgColor(_ s: DrawStroke) -> CGColor {
        let c = RGBAColor(hex: s.color.hex) ?? RGBAColor(r: 1, g: 0, b: 0)
        return CGColor(srgbRed: c.r, green: c.g, blue: c.b, alpha: s.tool == .highlighter ? 0.4 : 1)
    }

    private static func path(_ s: DrawStroke) -> CGPath {
        let p = CGMutablePath()
        let first = s.points[0], last = s.points[s.points.count - 1]
        switch s.tool {
        case .rectangle: p.addRect(s.box)
        case .ellipse: p.addEllipse(in: s.box)
        case .line, .arrow:
            p.move(to: first)
            p.addLine(to: last)
            if let (a, b) = s.arrowBarbs {
                p.move(to: a)
                p.addLine(to: last)
                p.addLine(to: b)
            }
        case .pen, .highlighter:
            p.move(to: first)
            // Curves through midpoints smooth out mouse jitter.
            for i in 1..<max(s.points.count, 1) {
                let a = s.points[i - 1], b = s.points[i]
                p.addQuadCurve(to: CGPoint(x: (a.x + b.x) / 2, y: (a.y + b.y) / 2), control: a)
            }
            p.addLine(to: last)
        }
        return p
    }

    /// What is on screen, without the toolbar, at full resolution.
    func picture(_ v: ZoomViewport, drawing: Drawing, backdrop: ZoomDrawSession.Backdrop) -> CGImage? {
        let w = Int(bounds.width * backingScale), h = Int(bounds.height * backingScale)
        guard w > 0, h > 0, let space = CGColorSpace(name: CGColorSpace.sRGB),
              let ctx = CGContext(data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 0, space: space,
                                  bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { return nil }
        ctx.scaleBy(x: backingScale, y: backingScale)
        ctx.concatenate(Self.transform(v))
        if backdrop != .none {
            ctx.setFillColor(Self.boardColor(backdrop))
            ctx.fill(bounds)
        } else if let image {
            ctx.interpolationQuality = .high
            ctx.draw(image, in: bounds)
        }
        ctx.setLineCap(.round)
        ctx.setLineJoin(.round)
        for s in drawing.strokes {
            ctx.setStrokeColor(Self.cgColor(s))
            ctx.setLineWidth(s.width)
            ctx.addPath(Self.path(s))
            ctx.strokePath()
        }
        return ctx.makeImage()
    }

    // MARK: Events

    override var acceptsFirstResponder: Bool { true }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .crosshair) }

    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        trackingAreas.forEach(removeTrackingArea)
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.activeAlways, .inVisibleRect, .cursorUpdate, .mouseMoved], owner: self))
    }
    override func cursorUpdate(with event: NSEvent) { NSCursor.crosshair.set() }

    /// Current cursor position in this view.
    var cursor: CGPoint {
        guard let window else { return .zero }
        return convert(window.mouseLocationOutsideOfEventStream, from: nil)
    }
    private func location(_ e: NSEvent) -> CGPoint { convert(e.locationInWindow, from: nil) }

    override func mouseMoved(with e: NSEvent) { session?.mouseMoved(to: location(e)) }
    override func mouseDown(with e: NSEvent) { session?.beginStroke(at: location(e), straight: e.modifierFlags.contains(.shift)) }
    override func mouseDragged(with e: NSEvent) { session?.extendStroke(to: location(e)) }
    override func mouseUp(with e: NSEvent) { session?.endStroke() }
    override func rightMouseDown(with e: NSEvent) { session?.rightClick(at: location(e)) }
    override func magnify(with e: NSEvent) { session?.zoom(by: 1 + e.magnification, around: location(e)) }
    override func scrollWheel(with e: NSEvent) {
        guard e.scrollingDeltaY != 0 else { return }
        // Trackpads send many small precise steps; a mouse wheel sends whole notches.
        let step = e.hasPreciseScrollingDeltas ? e.scrollingDeltaY * 0.005 : (e.scrollingDeltaY > 0 ? 0.15 : -0.15)
        session?.zoom(by: exp(step), around: location(e))
    }
}

// MARK: - Toolbar

private struct ZoomDrawToolbar: View {
    @ObservedObject var session: ZoomDrawSession

    private func symbol(_ t: DrawTool) -> String {
        switch t {
        case .pen: return "pencil.tip"
        case .highlighter: return "highlighter"
        case .line: return "line.diagonal"
        case .arrow: return "arrow.up.right"
        case .rectangle: return "rectangle"
        case .ellipse: return "circle"
        }
    }

    var body: some View {
        HStack(spacing: 4) {
            ForEach(Array(DrawTool.allCases.enumerated()), id: \.element) { i, t in
                button(symbol(t), "\(t == .rectangle ? "Box" : t.rawValue.capitalized) (\(i + 1))", on: session.tool == t) { session.tool = t }
            }
            Divider().frame(height: 18)
            ForEach(DrawColor.allCases) { c in
                Button { session.color = c } label: {
                    Circle().fill(swatch(c)).frame(width: 16, height: 16)
                        .overlay(Circle().stroke(Color.primary, lineWidth: session.color == c ? 2 : 0).padding(-3))
                        .frame(width: 24, height: 26).contentShape(Rectangle())
                }
                .buttonStyle(.plain)
                .help("\(c.rawValue.capitalized) (\(String(c.key).uppercased()))")
                .accessibilityLabel(c.rawValue.capitalized)
                .accessibilityAddTraits(session.color == c ? .isSelected : [])
            }
            Divider().frame(height: 18)
            button("rectangle.inset.filled", "Whiteboard (W)", on: session.backdrop == .white) { session.backdrop = session.backdrop == .white ? .none : .white }
            button("rectangle.fill", "Blackboard (K)", on: session.backdrop == .black) { session.backdrop = session.backdrop == .black ? .none : .black }
            button("arrow.uturn.backward", "Undo (⌘Z)") { session.undo() }.disabled(session.drawing.isEmpty)
            button("eraser", "Erase all (E)") { session.clear() }.disabled(session.drawing.isEmpty)
            button("doc.on.doc", "Copy picture (⌘C)") { session.copyPicture() }
            Text(session.message ?? (session.image == nil ? "Draw" : String(format: "%.1f×", session.scale)))
                .font(.system(size: 12, weight: .semibold)).monospacedDigit().lineLimit(1).minimumScaleFactor(0.6)
                .frame(width: 110)
            button("xmark", "Close (Esc)") { session.requestClose() }
        }
        .padding(.horizontal, 8).padding(.vertical, 5)
        .background(.regularMaterial, in: Capsule())
        .overlay(Capsule().stroke(Color.primary.opacity(0.12), lineWidth: 0.5))
        .fixedSize()
    }

    private func button(_ symbol: String, _ label: String, on: Bool = false, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            Image(systemName: symbol).frame(width: 30, height: 26)
                .background(RoundedRectangle(cornerRadius: 6).fill(on ? BrandingStore.shared.accentColor.opacity(0.35) : .clear))
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain).help(label).accessibilityLabel(label)
        .accessibilityAddTraits(on ? .isSelected : [])
    }

    private func swatch(_ c: DrawColor) -> Color {
        let v = RGBAColor(hex: c.hex) ?? RGBAColor(r: 1, g: 0, b: 0)
        return Color(.sRGB, red: v.r, green: v.g, blue: v.b)
    }
}
