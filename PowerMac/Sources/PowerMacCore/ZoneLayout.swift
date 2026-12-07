import Foundation

// FancyZones geometry. Everything here is pure and Foundation-only so it is
// covered by PowerMacSelfTest on macOS and Linux.
//
// Coordinate model: zones are stored NORMALIZED (0...1) relative to a screen's
// usable area with a TOP-LEFT origin (y grows downward). That matches the
// Accessibility API's global coordinate space, so the app converts a screen's
// visible frame to top-left (`NSScreen.axVisibleFrame`) and passes it in as a
// `ZRect` in points.

/// A plain rectangle (top-left origin). Used instead of CGRect so the core
/// stays free of CoreGraphics.
public struct ZRect: Codable, Equatable, Hashable {
    public var x: Double
    public var y: Double
    public var w: Double
    public var h: Double

    public init(x: Double, y: Double, w: Double, h: Double) {
        self.x = x; self.y = y; self.w = w; self.h = h
    }

    public static let zero = ZRect(x: 0, y: 0, w: 0, h: 0)
    public static let unit = ZRect(x: 0, y: 0, w: 1, h: 1)

    public var minX: Double { x }
    public var minY: Double { y }
    public var maxX: Double { x + w }
    public var maxY: Double { y + h }
    public var midX: Double { x + w / 2 }
    public var midY: Double { y + h / 2 }
    public var area: Double { max(0, w) * max(0, h) }
    public var isFinite: Bool { x.isFinite && y.isFinite && w.isFinite && h.isFinite }

    /// Closed containment (edges included). Shared edges between adjacent
    /// zones are resolved by `ZoneLayout.zoneIndex(atX:y:)`.
    public func contains(x px: Double, y py: Double) -> Bool {
        px >= minX && px <= maxX && py >= minY && py <= maxY
    }

    /// True when `other` lies inside this rect, allowing `tolerance` slack.
    public func contains(_ other: ZRect, tolerance: Double = 0) -> Bool {
        other.minX >= minX - tolerance && other.maxX <= maxX + tolerance
            && other.minY >= minY - tolerance && other.maxY <= maxY + tolerance
    }

    /// Bounding box of both rects.
    public func union(_ o: ZRect) -> ZRect {
        let l = min(minX, o.minX), t = min(minY, o.minY)
        let r = max(maxX, o.maxX), b = max(maxY, o.maxY)
        return ZRect(x: l, y: t, w: r - l, h: b - t)
    }

    public func intersection(_ o: ZRect) -> ZRect? {
        let l = max(minX, o.minX), t = max(minY, o.minY)
        let r = min(maxX, o.maxX), b = min(maxY, o.maxY)
        guard r > l, b > t else { return nil }
        return ZRect(x: l, y: t, w: r - l, h: b - t)
    }

    /// Intersection-over-union in 0...1 (0 when disjoint or degenerate).
    public func iou(_ o: ZRect) -> Double {
        guard let i = intersection(o) else { return 0 }
        let u = area + o.area - i.area
        return u > 0 ? i.area / u : 0
    }
}

public struct Zone: Codable, Equatable, Hashable, Identifiable {
    public var id: UUID
    public var x: Double
    public var y: Double
    public var w: Double
    public var h: Double

    public init(id: UUID = UUID(), x: Double, y: Double, w: Double, h: Double) {
        self.id = id; self.x = x; self.y = y; self.w = w; self.h = h
    }

    public init(id: UUID = UUID(), rect: ZRect) {
        self.init(id: id, x: rect.x, y: rect.y, w: rect.w, h: rect.h)
    }

    public var rect: ZRect {
        get { ZRect(x: x, y: y, w: w, h: h) }
        set { x = newValue.x; y = newValue.y; w = newValue.w; h = newValue.h }
    }
}

public enum GridAxis: String, Codable {
    case rows
    case columns
}

/// Row/column weights of a grid layout. Weights are always normalized: they
/// sum to 1 and each is at least `ZoneLayout.minZoneFraction`.
public struct GridSpec: Codable, Equatable, Hashable {
    public private(set) var rowWeights: [Double]
    public private(set) var colWeights: [Double]

    public var rows: Int { rowWeights.count }
    public var cols: Int { colWeights.count }

    public init(rows: Int, cols: Int, rowWeights: [Double]? = nil, colWeights: [Double]? = nil) {
        let r = min(max(rows, 1), ZoneLayout.maxGridDimension)
        // Keep rows × cols within the zone limit by reducing columns.
        let c = min(max(cols, 1), ZoneLayout.maxGridDimension, max(1, ZoneLayout.maxZones / r))
        self.rowWeights = GridSpec.normalizedWeights(rowWeights, count: r)
        self.colWeights = GridSpec.normalizedWeights(colWeights, count: c)
    }

    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rw = try c.decode([Double].self, forKey: .rowWeights)
        let cw = try c.decode([Double].self, forKey: .colWeights)
        self.init(rows: rw.count, cols: cw.count, rowWeights: rw, colWeights: cw)
    }

    private enum CodingKeys: String, CodingKey { case rowWeights, colWeights }

    /// Returns `count` weights that sum to 1 with each ≥ minZoneFraction.
    /// Missing, mismatched, non-finite or non-positive input yields equal weights.
    public static func normalizedWeights(_ weights: [Double]?, count: Int) -> [Double] {
        let n = max(1, count)
        let equal = Array(repeating: 1.0 / Double(n), count: n)
        guard let weights, weights.count == n, weights.allSatisfy({ $0.isFinite && $0 > 0 }) else { return equal }
        let sum = weights.reduce(0, +)
        guard sum > 0, sum.isFinite else { return equal }
        let minF = ZoneLayout.minZoneFraction
        guard Double(n) * minF < 1 else { return equal }
        let clamped = weights.map { max($0 / sum, minF) }
        let excess = clamped.reduce(0, +) - 1
        guard excess > 1e-12 else { return clamped }
        let reducible = clamped.reduce(0) { $0 + ($1 - minF) }
        guard reducible > 0 else { return equal }
        let factor = 1 - excess / reducible
        return clamped.map { minF + ($0 - minF) * factor }
    }

    /// Cumulative split positions including 0 and 1 (count + 1 values).
    public func boundaries(_ axis: GridAxis) -> [Double] {
        let w = axis == .rows ? rowWeights : colWeights
        var out = [0.0]
        var acc = 0.0
        for v in w.dropLast() { acc += v; out.append(acc) }
        out.append(1)
        return out
    }

    /// Moves inner splitter `index` (1 ..< count) on `axis` to `position`,
    /// clamped so neighbouring cells keep the minimum size. Out-of-range
    /// indices or non-finite positions return the spec unchanged.
    public func movingSplitter(_ axis: GridAxis, index: Int, to position: Double) -> GridSpec {
        var b = boundaries(axis)
        guard index >= 1, index < b.count - 1, position.isFinite else { return self }
        let minF = ZoneLayout.minZoneFraction
        b[index] = min(max(position, b[index - 1] + minF), b[index + 1] - minF)
        let weights = zip(b.dropFirst(), b).map { $0 - $1 }
        return axis == .rows
            ? GridSpec(rows: rows, cols: cols, rowWeights: weights, colWeights: colWeights)
            : GridSpec(rows: rows, cols: cols, rowWeights: rowWeights, colWeights: weights)
    }

    /// Zones in reading order (left→right, top→bottom).
    public func makeZones() -> [Zone] {
        let rb = boundaries(.rows), cb = boundaries(.columns)
        var zones: [Zone] = []
        for r in 0..<rows {
            for c in 0..<cols {
                zones.append(Zone(x: cb[c], y: rb[r], w: cb[c + 1] - cb[c], h: rb[r + 1] - rb[r]))
            }
        }
        return zones
    }
}

public enum ZoneLayoutKind: String, Codable, CaseIterable {
    /// Built-in preset (may also carry a grid spec).
    case template
    /// Rows × columns with adjustable splitters.
    case grid
    /// Free-form zones, may overlap.
    case canvas
}

public struct ZoneLayout: Codable, Equatable, Hashable, Identifiable {
    public static let maxZones = 40
    public static let minZoneFraction = 0.02
    public static let maxGridDimension = 10
    public static let maxSpacing = 64.0
    public static let defaultSpacing = 8.0
    public static let maxNameLength = 40
    public static let maxCustomLayouts = 100

    public var id: UUID
    public var name: String
    public var kind: ZoneLayoutKind
    /// Zone order defines zone numbers (1-based in the UI) and hotkey targets.
    public var zones: [Zone]
    /// Gap in points between zones and at the screen edges.
    public var spacing: Double
    public var isBuiltIn: Bool
    /// Present for grid-style layouts; the grid editor regenerates `zones` from it.
    public var grid: GridSpec?

    public init(id: UUID = UUID(), name: String, kind: ZoneLayoutKind, zones: [Zone],
                spacing: Double = ZoneLayout.defaultSpacing, isBuiltIn: Bool = false, grid: GridSpec? = nil) {
        self.id = id; self.name = name; self.kind = kind; self.zones = zones
        self.spacing = spacing; self.isBuiltIn = isBuiltIn; self.grid = grid
    }

    // Tolerant decoding: a missing optional field must not discard a user's saved layouts.
    public init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decodeIfPresent(UUID.self, forKey: .id) ?? UUID()
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? "Custom Layout"
        kind = (try? c.decodeIfPresent(ZoneLayoutKind.self, forKey: .kind)) ?? .canvas
        zones = try c.decodeIfPresent([Zone].self, forKey: .zones) ?? []
        spacing = try c.decodeIfPresent(Double.self, forKey: .spacing) ?? ZoneLayout.defaultSpacing
        isBuiltIn = try c.decodeIfPresent(Bool.self, forKey: .isBuiltIn) ?? false
        grid = try? c.decodeIfPresent(GridSpec.self, forKey: .grid)
    }

    private enum CodingKeys: String, CodingKey { case id, name, kind, zones, spacing, isBuiltIn, grid }

    // MARK: Generators

    public static func grid(rows: Int, cols: Int, rowWeights: [Double]? = nil, colWeights: [Double]? = nil,
                            name: String = "Grid", id: UUID = UUID(), kind: ZoneLayoutKind = .grid,
                            spacing: Double = ZoneLayout.defaultSpacing, isBuiltIn: Bool = false) -> ZoneLayout {
        let spec = GridSpec(rows: rows, cols: cols, rowWeights: rowWeights, colWeights: colWeights)
        return ZoneLayout(id: id, name: name, kind: kind, zones: spec.makeZones(),
                          spacing: spacing, isBuiltIn: isBuiltIn, grid: spec)
    }

    /// Replaces the grid spec and regenerates zones from it.
    public func withGrid(_ spec: GridSpec) -> ZoneLayout {
        var l = self
        l.grid = spec
        l.zones = spec.makeZones()
        return l
    }

    // MARK: Hit testing

    /// Index of the zone containing the normalized point, or nil. When zones
    /// overlap (canvas / Focus) the smallest containing zone wins; equal areas
    /// (e.g. a shared grid edge) resolve to the later zone, which is drawn on top.
    public func zoneIndex(atX x: Double, y: Double) -> Int? {
        guard x.isFinite, y.isFinite else { return nil }
        var best: Int?
        var bestArea = Double.infinity
        for (i, z) in zones.enumerated() where z.rect.contains(x: x, y: y) {
            let a = z.rect.area
            if a <= bestArea + 1e-12 { best = i; bestArea = min(a, bestArea) }
        }
        return best
    }

    // MARK: Pixel geometry

    /// Converts a normalized rect to a pixel frame inside `screen` (points,
    /// top-left origin). Edges on the screen border get the full `spacing`
    /// (outer gap); inner edges get half, so adjacent zones are `spacing` apart.
    /// Edges are rounded to whole points. If the gap would collapse the frame
    /// below 1 pt, the un-inset frame is returned instead.
    public static func frame(of r: ZRect, in screen: ZRect, spacing: Double) -> ZRect {
        let s = (spacing.isFinite ? min(max(spacing, 0), maxSpacing) : 0)
        let eps = 0.001
        let rawL = screen.x + r.minX * screen.w, rawR = screen.x + r.maxX * screen.w
        let rawT = screen.y + r.minY * screen.h, rawB = screen.y + r.maxY * screen.h
        let l = (rawL + (r.minX <= eps ? s : s / 2)).rounded()
        let rr = (rawR - (r.maxX >= 1 - eps ? s : s / 2)).rounded()
        let t = (rawT + (r.minY <= eps ? s : s / 2)).rounded()
        let b = (rawB - (r.maxY >= 1 - eps ? s : s / 2)).rounded()
        if rr - l < 1 || b - t < 1 {
            return ZRect(x: rawL.rounded(), y: rawT.rounded(),
                         w: max(1, (rawR - rawL).rounded()), h: max(1, (rawB - rawT).rounded()))
        }
        return ZRect(x: l, y: t, w: rr - l, h: b - t)
    }

    public func zoneFrame(at index: Int, in screen: ZRect) -> ZRect? {
        guard zones.indices.contains(index) else { return nil }
        return ZoneLayout.frame(of: zones[index].rect, in: screen, spacing: spacing)
    }

    /// Normalized bounding box of the given zones (invalid indices ignored).
    public func unionRect(of indices: [Int]) -> ZRect? {
        let rects = indices.filter { zones.indices.contains($0) }.map { zones[$0].rect }
        guard var u = rects.first else { return nil }
        for r in rects.dropFirst() { u = u.union(r) }
        return u
    }

    /// Pixel frame spanning several zones (multi-zone snap).
    public func unionFrame(of indices: [Int], in screen: ZRect) -> ZRect? {
        unionRect(of: indices).map { ZoneLayout.frame(of: $0, in: screen, spacing: spacing) }
    }

    /// Zones that lie entirely inside `rect` — what a span highlights.
    public func zoneIndices(coveredBy rect: ZRect) -> [Int] {
        zones.indices.filter { rect.contains(zones[$0].rect, tolerance: 0.001) }
    }

    /// Zone whose pixel frame best matches `window` (IoU ≥ `threshold`).
    public func bestZone(matching window: ZRect, in screen: ZRect, threshold: Double = 0.6) -> Int? {
        var best: Int?
        var bestScore = threshold
        for i in zones.indices {
            guard let f = zoneFrame(at: i, in: screen) else { continue }
            let score = f.iou(window)
            if score >= bestScore { best = i; bestScore = score }
        }
        return best
    }

    /// Next/previous zone with wrap-around. With no current zone, forward goes
    /// to the first zone and backward to the last. Nil when there are no zones.
    /// Next/previous zone, optionally continuing onto the next/previous screen when
    /// stepping past the last/first zone. Screens are indexed in left-to-right order.
    /// `zoneCounts[i]` is the zone count of screen i's layout. Returns nil when there
    /// is nowhere to go (no zones anywhere).
    public static func step(screen: Int, zone current: Int?, forward: Bool,
                            zoneCounts: [Int], acrossScreens: Bool) -> (screen: Int, zone: Int)? {
        guard zoneCounts.indices.contains(screen) else { return nil }
        let count = zoneCounts[screen]
        let canCross = acrossScreens && zoneCounts.count > 1
        // An out-of-range index (layout changed since the snap) counts as "not in a zone".
        let current = current.flatMap { (0..<count).contains($0) ? $0 : nil }
        if count > 0, let current {
            let next = current + (forward ? 1 : -1)
            if (0..<count).contains(next) { return (screen, next) }
            if !canCross { return (screen, (next + count) % count) }
        } else if count > 0 && current == nil {
            return (screen, forward ? 0 : count - 1)
        } else if !canCross {
            return nil
        }
        // Cross to the nearest screen in that direction that has zones (wrapping).
        let n = zoneCounts.count
        for k in 1...n {
            let s = ((screen + (forward ? k : -k)) % n + n) % n
            if zoneCounts[s] > 0 { return (s, forward ? 0 : zoneCounts[s] - 1) }
        }
        return nil
    }

    public func adjacentZoneIndex(from current: Int?, forward: Bool) -> Int? {
        guard !zones.isEmpty else { return nil }
        guard let current, zones.indices.contains(current) else { return forward ? 0 : zones.count - 1 }
        return forward ? (current + 1) % zones.count : (current - 1 + zones.count) % zones.count
    }

    // MARK: Validation

    /// Trims, strips control characters, collapses whitespace and caps length.
    public static func sanitizeName(_ raw: String, fallback: String = "Custom Layout") -> String {
        let scalars = raw.unicodeScalars.map { CharacterSet.controlCharacters.contains($0) ? " " : Character($0) }
        let collapsed = String(scalars).split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        let capped = String(collapsed.prefix(maxNameLength)).trimmingCharacters(in: .whitespaces)
        return capped.isEmpty ? fallback : capped
    }

    /// Clamps a zone into the unit square with at least `minZoneFraction` size.
    /// Non-finite values fall back to a full-size zone.
    public static func sanitizeZone(_ z: Zone) -> Zone {
        guard z.rect.isFinite else { return Zone(id: z.id, rect: .unit) }
        let w = min(max(z.w, minZoneFraction), 1)
        let h = min(max(z.h, minZoneFraction), 1)
        let x = min(max(z.x, 0), 1 - w)
        let y = min(max(z.y, 0), 1 - h)
        return Zone(id: z.id, x: x, y: y, w: w, h: h)
    }

    /// A copy safe to persist and use: clamped zones (max 40), unique zone ids,
    /// sanitized name, spacing within 0...maxSpacing, grid zones regenerated.
    public func sanitized() -> ZoneLayout {
        var l = self
        l.name = ZoneLayout.sanitizeName(name)
        l.spacing = spacing.isFinite ? min(max(spacing, 0), ZoneLayout.maxSpacing).rounded() : ZoneLayout.defaultSpacing
        if let g = grid, kind == .grid {
            l.grid = g
            l.zones = g.makeZones()
        } else {
            var seen = Set<UUID>()
            l.zones = zones.prefix(ZoneLayout.maxZones).map { z in
                var s = ZoneLayout.sanitizeZone(z)
                if !seen.insert(s.id).inserted { s.id = UUID() }
                return s
            }
        }
        return l
    }

    /// An editable, persisted copy (new id, not built-in, fresh zone ids).
    /// Templates become grid layouts when they have a grid spec, else canvas.
    public func duplicated(name newName: String? = nil) -> ZoneLayout {
        var l = self
        l.id = UUID()
        l.isBuiltIn = false
        l.name = ZoneLayout.sanitizeName(newName ?? "\(name) Copy")
        if l.kind == .template { l.kind = l.grid != nil ? .grid : .canvas }
        l.zones = zones.map { Zone(rect: $0.rect) }
        return l
    }

    // MARK: Built-ins

    private static func fixedID(_ n: Int) -> UUID {
        UUID(uuidString: String(format: "5A0E0000-0000-4000-8000-%012X", n))!
    }

    public static let priorityGridID = fixedID(1)
    public static let columns3ID = fixedID(3)

    /// Read-only presets. IDs are fixed so per-screen choices survive relaunch.
    public static let builtIns: [ZoneLayout] = [
        grid(rows: 1, cols: 3, colWeights: [1, 2, 1], name: "Priority Grid", id: priorityGridID, kind: .template, isBuiltIn: true),
        grid(rows: 1, cols: 2, name: "Columns (2)", id: fixedID(2), kind: .template, isBuiltIn: true),
        grid(rows: 1, cols: 3, name: "Columns (3)", id: columns3ID, kind: .template, isBuiltIn: true),
        grid(rows: 2, cols: 1, name: "Rows (2)", id: fixedID(4), kind: .template, isBuiltIn: true),
        grid(rows: 3, cols: 1, name: "Rows (3)", id: fixedID(5), kind: .template, isBuiltIn: true),
        grid(rows: 2, cols: 2, name: "Grid (2×2)", id: fixedID(6), kind: .template, isBuiltIn: true),
        grid(rows: 2, cols: 3, name: "Grid (2×3)", id: fixedID(7), kind: .template, isBuiltIn: true),
        grid(rows: 3, cols: 3, name: "Grid (3×3)", id: fixedID(8), kind: .template, isBuiltIn: true),
        ZoneLayout(id: fixedID(9), name: "Halves + Quarters", kind: .template, zones: [
            Zone(x: 0, y: 0, w: 0.5, h: 1),
            Zone(x: 0.5, y: 0, w: 0.5, h: 0.5),
            Zone(x: 0.5, y: 0.5, w: 0.5, h: 0.5),
        ], isBuiltIn: true),
        ZoneLayout(id: fixedID(10), name: "Focus", kind: .template, zones: [
            Zone(x: 0.15, y: 0.1, w: 0.7, h: 0.8),
        ], isBuiltIn: true),
    ]

    public static func builtIn(id: UUID) -> ZoneLayout? { builtIns.first { $0.id == id } }
}

/// Which edge/corner of a zone the canvas editor is dragging.
public enum ZoneHandle: String, CaseIterable {
    case topLeft, top, topRight, right, bottomRight, bottom, bottomLeft, left

    var movesLeft: Bool { self == .topLeft || self == .left || self == .bottomLeft }
    var movesRight: Bool { self == .topRight || self == .right || self == .bottomRight }
    var movesTop: Bool { self == .topLeft || self == .top || self == .topRight }
    var movesBottom: Bool { self == .bottomLeft || self == .bottom || self == .bottomRight }
}

/// Canvas-editor math: move / resize normalized rects with clamping and optional snapping.
public enum ZoneEditMath {
    /// Snap step used by the editor's snap-to-grid toggle (1/24 of the screen).
    public static let defaultSnapStep = 1.0 / 24.0

    public static func snap(_ v: Double, step: Double?) -> Double {
        guard let step, step > 0, step.isFinite, v.isFinite else { return v }
        return (v / step).rounded() * step
    }

    /// Moves `r` by (dx, dy) normalized units, keeping its size and staying inside the unit square.
    public static func move(_ r: ZRect, dx: Double, dy: Double, snapStep: Double? = nil) -> ZRect {
        guard dx.isFinite, dy.isFinite else { return r }
        let x = snap(r.x + dx, step: snapStep)
        let y = snap(r.y + dy, step: snapStep)
        return ZRect(x: min(max(x, 0), max(0, 1 - r.w)), y: min(max(y, 0), max(0, 1 - r.h)), w: r.w, h: r.h)
    }

    /// Drags one handle by (dx, dy). The opposite edges stay fixed; size never
    /// drops below `minSize` and edges never leave the unit square.
    public static func resize(_ r: ZRect, handle: ZoneHandle, dx: Double, dy: Double,
                              snapStep: Double? = nil, minSize: Double = ZoneLayout.minZoneFraction) -> ZRect {
        guard dx.isFinite, dy.isFinite else { return r }
        var l = r.minX, t = r.minY, rr = r.maxX, b = r.maxY
        if handle.movesLeft { l = min(max(snap(l + dx, step: snapStep), 0), rr - minSize) }
        if handle.movesRight { rr = max(min(snap(rr + dx, step: snapStep), 1), l + minSize) }
        if handle.movesTop { t = min(max(snap(t + dy, step: snapStep), 0), b - minSize) }
        if handle.movesBottom { b = max(min(snap(b + dy, step: snapStep), 1), t + minSize) }
        return ZRect(x: l, y: t, w: rr - l, h: b - t)
    }

    /// Default rect for a newly added canvas zone, cascaded so new zones don't stack exactly.
    public static func newZoneRect(existingCount: Int) -> ZRect {
        let step = Double(max(0, existingCount) % 8) * 0.04
        return ZRect(x: 0.3 + step, y: 0.3 + step, w: 0.3, h: 0.3)
    }
}
