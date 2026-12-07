import AppKit
import PowerMacCore
import SwiftUI

/// Hosts the zone editor in its own window. Editing a built-in layout edits a
/// copy; Save stores it as a custom layout and applies it to the screen.
@MainActor
final class ZoneEditorWindowController: NSObject, NSWindowDelegate {
    private var window: NSWindow?
    private var keyMonitor: Any?
    private let model: ZoneEditorModel
    private let onClose: () -> Void

    init(layout: ZoneLayout, screen: NSScreen, onSave: @escaping (ZoneLayout) -> Bool, onClose: @escaping () -> Void) {
        let vf = screen.visibleFrame
        let aspect = vf.height > 0 ? vf.width / vf.height : 16.0 / 10.0
        model = ZoneEditorModel(layout: layout, aspect: aspect, screenName: screen.localizedName)
        self.onClose = onClose
        super.init()
        model.onSave = { [weak self] draft in
            if onSave(draft) { self?.close() }
        }
        model.onCancel = { [weak self] in self?.close() }
    }

    func show() {
        let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 920, height: 660),
                         styleMask: [.titled, .closable, .resizable, .miniaturizable], backing: .buffered, defer: false)
        w.title = "Zone Editor — \(model.screenName)"
        w.isReleasedWhenClosed = false
        w.minSize = NSSize(width: 720, height: 520)
        w.contentView = NSHostingView(rootView: ZoneEditorView(model: model))
        w.delegate = self
        w.center()
        window = w
        // Delete / Forward-Delete removes the selected canvas zone, unless a text field is editing.
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            guard let self, let win = self.window, win.isKeyWindow,
                  e.keyCode == 51 || e.keyCode == 117,
                  !(win.firstResponder is NSText) else { return e }
            return MainActor.assumeIsolated { self.model.deleteSelected() } ? nil : e
        }
        NSApp.activate(ignoringOtherApps: true)
        w.makeKeyAndOrderFront(nil)
    }

    func close() {
        window?.close()  // triggers windowWillClose → cleanup
    }

    func windowWillClose(_ notification: Notification) {
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
        window?.delegate = nil
        window = nil
        onClose()
    }
}

@MainActor
final class ZoneEditorModel: ObservableObject {
    @Published var draft: ZoneLayout
    @Published var selected: UUID?
    @Published var snapToGrid = true
    @Published var error: String?
    let aspect: CGFloat
    let screenName: String
    let editingBuiltIn: Bool
    var onSave: (ZoneLayout) -> Void = { _ in }
    var onCancel: () -> Void = {}

    init(layout: ZoneLayout, aspect: CGFloat, screenName: String) {
        editingBuiltIn = layout.isBuiltIn
        var d = layout.isBuiltIn ? layout.duplicated(name: "\(layout.name) (Custom)") : layout
        if d.kind == .template { d.kind = d.grid != nil ? .grid : .canvas }
        if d.kind == .grid && d.grid == nil { d.kind = .canvas }
        draft = d
        self.aspect = max(0.3, min(aspect, 5))
        self.screenName = screenName
    }

    var snapStep: Double? { snapToGrid ? ZoneEditMath.defaultSnapStep : nil }

    // Grid
    var grid: GridSpec { draft.grid ?? GridSpec(rows: 1, cols: 2) }

    func setGrid(_ g: GridSpec) { draft = draft.withGrid(g) }

    func setRows(_ n: Int) { setGrid(GridSpec(rows: n, cols: grid.cols, colWeights: grid.colWeights)) }
    func setCols(_ n: Int) { setGrid(GridSpec(rows: grid.rows, cols: n, rowWeights: grid.rowWeights)) }

    func switchToCanvas() {
        draft.kind = .canvas
        draft.grid = nil
    }

    func switchToGrid() {
        draft.kind = .grid
        setGrid(GridSpec(rows: 2, cols: 2))
        selected = nil
    }

    // Canvas
    func addZone() {
        guard draft.zones.count < ZoneLayout.maxZones else { error = "A layout can have at most \(ZoneLayout.maxZones) zones."; return }
        let z = Zone(rect: ZoneEditMath.newZoneRect(existingCount: draft.zones.count))
        draft.zones.append(z)
        selected = z.id
        error = nil
    }

    func duplicateSelected() {
        guard let i = selectedIndex else { return }
        guard draft.zones.count < ZoneLayout.maxZones else { error = "A layout can have at most \(ZoneLayout.maxZones) zones."; return }
        let z = Zone(rect: ZoneEditMath.move(draft.zones[i].rect, dx: 0.03, dy: 0.03))
        draft.zones.append(z)
        selected = z.id
    }

    /// Returns true when a zone was deleted (so the key event is consumed).
    @discardableResult
    func deleteSelected() -> Bool {
        guard draft.kind == .canvas, let i = selectedIndex else { return false }
        draft.zones.remove(at: i)
        selected = nil
        error = nil
        return true
    }

    var selectedIndex: Int? { selected.flatMap { id in draft.zones.firstIndex { $0.id == id } } }

    func updateZone(_ id: UUID, rect: ZRect) {
        guard let i = draft.zones.firstIndex(where: { $0.id == id }) else { return }
        draft.zones[i].rect = rect
    }

    func save() {
        guard !draft.zones.isEmpty else { error = "Add at least one zone before saving."; return }
        draft.name = ZoneLayout.sanitizeName(draft.name)
        onSave(draft)
    }
}

struct ZoneEditorView: View {
    @ObservedObject var model: ZoneEditorModel
    @State private var confirmGrid = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack(spacing: 12) {
                TextField("Layout name", text: $model.draft.name).textFieldStyle(.roundedBorder).frame(width: 240)
                Picker("", selection: Binding(
                    get: { model.draft.kind == .grid ? 0 : 1 },
                    set: { v in
                        if v == 1 && model.draft.kind == .grid { model.switchToCanvas() }
                        if v == 0 && model.draft.kind != .grid { confirmGrid = true }
                    })) {
                    Text("Grid").tag(0)
                    Text("Canvas").tag(1)
                }
                .pickerStyle(.segmented).labelsHidden().frame(width: 160)
                .help("Grid: rows and columns with draggable splitters. Canvas: free-form zones that may overlap.")
                Stepper("Spacing \(Int(model.draft.spacing)) pt", value: $model.draft.spacing, in: 0...ZoneLayout.maxSpacing, step: 2)
                Spacer()
                Text("\(model.draft.zones.count) zone\(model.draft.zones.count == 1 ? "" : "s")").foregroundStyle(.secondary)
            }
            if model.editingBuiltIn {
                Text("Built-in layouts can't be changed — saving creates a custom copy.").font(.caption).foregroundStyle(.secondary)
            }
            if model.draft.kind == .grid {
                GridEditor(model: model)
            } else {
                CanvasEditor(model: model)
            }
            HStack {
                if let e = model.error { Label(e, systemImage: "exclamationmark.triangle.fill").foregroundStyle(.orange) }
                Spacer()
                Button("Cancel") { model.onCancel() }.keyboardShortcut(.cancelAction)
                Button("Save & Apply") { model.save() }.keyboardShortcut(.defaultAction)
            }
        }
        .padding(16)
        .alert("Switch to Grid?", isPresented: $confirmGrid) {
            Button("Replace with Grid", role: .destructive) { model.switchToGrid() }
            Button("Keep Canvas", role: .cancel) {}
        } message: {
            Text("The free-form zones will be replaced by a 2×2 grid.")
        }
    }
}

// MARK: - Grid editor

private struct GridEditor: View {
    @ObservedObject var model: ZoneEditorModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 18) {
                Stepper("Rows: \(model.grid.rows)", value: Binding(get: { model.grid.rows }, set: { model.setRows($0) }),
                        in: 1...ZoneLayout.maxGridDimension)
                Stepper("Columns: \(model.grid.cols)", value: Binding(get: { model.grid.cols }, set: { model.setCols($0) }),
                        in: 1...ZoneLayout.maxGridDimension)
                Button("Equalize") { model.setGrid(GridSpec(rows: model.grid.rows, cols: model.grid.cols)) }
                Spacer()
                Text("Drag the splitters to resize rows and columns. Max \(ZoneLayout.maxZones) zones.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            GeometryReader { geo in
                let size = fitted(geo.size, aspect: model.aspect)
                GridCanvas(model: model, size: size)
                    .frame(width: size.width, height: size.height)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }
}

private struct GridCanvas: View {
    @ObservedObject var model: ZoneEditorModel
    let size: CGSize
    private let handle: CGFloat = 12

    var body: some View {
        let g = model.grid
        let colB = g.boundaries(.columns), rowB = g.boundaries(.rows)
        ZStack(alignment: .topLeading) {
            EditorBackdrop()
            ForEach(Array(model.draft.zones.enumerated()), id: \.offset) { i, z in
                ZoneTile(number: i + 1, selected: false)
                    .frame(width: max(4, z.w * size.width - 4), height: max(4, z.h * size.height - 4))
                    .offset(x: z.x * size.width + 2, y: z.y * size.height + 2)
            }
            ForEach(1..<max(1, colB.count - 1), id: \.self) { i in
                Splitter(vertical: true)
                    .frame(width: handle, height: size.height)
                    .offset(x: colB[i] * size.width - handle / 2, y: 0)
                    .gesture(DragGesture(coordinateSpace: .named("grid")).onChanged { v in
                        model.setGrid(model.grid.movingSplitter(.columns, index: i, to: Double(v.location.x / size.width)))
                    })
            }
            ForEach(1..<max(1, rowB.count - 1), id: \.self) { i in
                Splitter(vertical: false)
                    .frame(width: size.width, height: handle)
                    .offset(x: 0, y: rowB[i] * size.height - handle / 2)
                    .gesture(DragGesture(coordinateSpace: .named("grid")).onChanged { v in
                        model.setGrid(model.grid.movingSplitter(.rows, index: i, to: Double(v.location.y / size.height)))
                    })
            }
        }
        .coordinateSpace(name: "grid")
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }
}

private struct Splitter: View {
    let vertical: Bool
    @State private var hovering = false

    var body: some View {
        ZStack {
            Color.clear.contentShape(Rectangle())
            Capsule()
                .fill(hovering ? Color.white : Color.white.opacity(0.6))
                .frame(width: vertical ? 4 : 44, height: vertical ? 44 : 4)
                .shadow(radius: 2)
        }
        .onHover { h in
            hovering = h
            if h { (vertical ? NSCursor.resizeLeftRight : NSCursor.resizeUpDown).push() } else { NSCursor.pop() }
        }
        .accessibilityLabel(vertical ? "Column splitter" : "Row splitter")
    }
}

// MARK: - Canvas editor

private struct CanvasEditor: View {
    @ObservedObject var model: ZoneEditorModel

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack(spacing: 10) {
                Button { model.addZone() } label: { Label("Add Zone", systemImage: "plus.square") }
                    .disabled(model.draft.zones.count >= ZoneLayout.maxZones)
                Button { model.duplicateSelected() } label: { Label("Duplicate", systemImage: "plus.square.on.square") }
                    .disabled(model.selected == nil)
                Button(role: .destructive) { model.deleteSelected() } label: { Label("Delete", systemImage: "trash") }
                    .disabled(model.selected == nil)
                Toggle("Snap to grid", isOn: $model.snapToGrid).toggleStyle(.checkbox)
                Spacer()
                Text("Drag to move, drag handles to resize, ⌫ deletes the selected zone.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            GeometryReader { geo in
                let size = fitted(geo.size, aspect: model.aspect)
                CanvasSurface(model: model, size: size)
                    .frame(width: size.width, height: size.height)
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
            }
        }
    }
}

private struct CanvasSurface: View {
    @ObservedObject var model: ZoneEditorModel
    let size: CGSize
    @State private var moveStart: ZRect?
    @State private var resizeStart: ZRect?
    private let handleSize: CGFloat = 10

    var body: some View {
        ZStack(alignment: .topLeading) {
            EditorBackdrop()
                .onTapGesture { model.selected = nil }
            if model.snapToGrid { SnapGridLines(step: ZoneEditMath.defaultSnapStep).allowsHitTesting(false) }
            ForEach(Array(model.draft.zones.enumerated()), id: \.element.id) { i, z in
                ZoneTile(number: i + 1, selected: model.selected == z.id)
                    .frame(width: max(6, z.w * size.width), height: max(6, z.h * size.height))
                    .offset(x: z.x * size.width, y: z.y * size.height)
                    .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .named("canvas"))
                        .onChanged { v in
                            if moveStart == nil { moveStart = z.rect; model.selected = z.id }
                            guard let start = moveStart else { return }
                            model.updateZone(z.id, rect: ZoneEditMath.move(start, dx: Double(v.translation.width / size.width),
                                                                           dy: Double(v.translation.height / size.height),
                                                                           snapStep: model.snapStep))
                        }
                        .onEnded { _ in moveStart = nil })
            }
            if let i = model.selectedIndex {
                let z = model.draft.zones[i]
                ForEach(ZoneHandle.allCases, id: \.self) { h in
                    let p = handlePoint(h, z.rect)
                    RoundedRectangle(cornerRadius: 2)
                        .fill(Color.white)
                        .overlay(RoundedRectangle(cornerRadius: 2).stroke(Color.accentColor, lineWidth: 1.5))
                        .frame(width: handleSize, height: handleSize)
                        .offset(x: p.x - handleSize / 2, y: p.y - handleSize / 2)
                        .gesture(DragGesture(minimumDistance: 0, coordinateSpace: .named("canvas"))
                            .onChanged { v in
                                if resizeStart == nil { resizeStart = z.rect }
                                guard let start = resizeStart else { return }
                                model.updateZone(z.id, rect: ZoneEditMath.resize(start, handle: h,
                                                                                 dx: Double(v.translation.width / size.width),
                                                                                 dy: Double(v.translation.height / size.height),
                                                                                 snapStep: model.snapStep))
                            }
                            .onEnded { _ in resizeStart = nil })
                        .accessibilityLabel("Resize handle \(h.rawValue)")
                }
            }
        }
        .coordinateSpace(name: "canvas")
        .clipShape(RoundedRectangle(cornerRadius: 8))
    }

    private func handlePoint(_ h: ZoneHandle, _ r: ZRect) -> CGPoint {
        let x0 = r.minX * size.width, x1 = r.maxX * size.width, xm = r.midX * size.width
        let y0 = r.minY * size.height, y1 = r.maxY * size.height, ym = r.midY * size.height
        switch h {
        case .topLeft: return CGPoint(x: x0, y: y0)
        case .top: return CGPoint(x: xm, y: y0)
        case .topRight: return CGPoint(x: x1, y: y0)
        case .right: return CGPoint(x: x1, y: ym)
        case .bottomRight: return CGPoint(x: x1, y: y1)
        case .bottom: return CGPoint(x: xm, y: y1)
        case .bottomLeft: return CGPoint(x: x0, y: y1)
        case .left: return CGPoint(x: x0, y: ym)
        }
    }
}

private struct SnapGridLines: View {
    let step: Double
    var body: some View {
        Canvas { ctx, size in
            var path = Path()
            var v = step
            while v < 1 - 1e-9 {
                path.move(to: CGPoint(x: v * size.width, y: 0)); path.addLine(to: CGPoint(x: v * size.width, y: size.height))
                path.move(to: CGPoint(x: 0, y: v * size.height)); path.addLine(to: CGPoint(x: size.width, y: v * size.height))
                v += step
            }
            ctx.stroke(path, with: .color(.white.opacity(0.08)), lineWidth: 0.5)
        }
    }
}

private struct EditorBackdrop: View {
    var body: some View {
        RoundedRectangle(cornerRadius: 8)
            .fill(LinearGradient(colors: [Color(white: 0.22), Color(white: 0.12)], startPoint: .top, endPoint: .bottom))
            .contentShape(Rectangle())
    }
}

private struct ZoneTile: View {
    let number: Int
    let selected: Bool
    @ObservedObject private var branding = BrandingStore.shared

    var body: some View {
        RoundedRectangle(cornerRadius: 6)
            .fill(branding.accentColor.opacity(selected ? 0.55 : 0.3))
            .overlay(RoundedRectangle(cornerRadius: 6)
                .stroke(selected ? Color.white : branding.accentColor, lineWidth: selected ? 2.5 : 1.5))
            .overlay(Text("\(number)").font(.system(size: 22, weight: .bold, design: .rounded)).foregroundStyle(.white))
            .contentShape(Rectangle())
            .accessibilityLabel("Zone \(number)")
    }
}

/// Largest size with the given aspect ratio that fits in `available`.
private func fitted(_ available: CGSize, aspect: CGFloat) -> CGSize {
    guard available.width > 0, available.height > 0, aspect > 0 else { return .zero }
    let w = min(available.width, available.height * aspect)
    return CGSize(width: w, height: w / aspect)
}
