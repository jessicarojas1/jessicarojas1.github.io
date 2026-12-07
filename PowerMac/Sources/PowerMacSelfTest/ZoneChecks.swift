import Foundation
import PowerMacCore

func runZoneChecks(_ t: inout Checker) {
    t.suite = "Zones"

    // Grid generator
    let g = ZoneLayout.grid(rows: 2, cols: 3)
    t.equal(g.zones.count, 6, "2×3 grid has 6 zones")
    t.near(g.zones[0].w, 1.0 / 3, tol: 1e-9, "equal column width")
    t.near(g.zones[5].x + g.zones[5].w, 1, tol: 1e-9, "last zone reaches right edge")
    t.near(g.zones[5].y + g.zones[5].h, 1, tol: 1e-9, "last zone reaches bottom edge")
    let weighted = ZoneLayout.grid(rows: 1, cols: 3, colWeights: [1, 2, 1])
    t.near(weighted.zones[1].w, 0.5, tol: 1e-9, "weighted center column")
    t.near(weighted.zones[1].x, 0.25, tol: 1e-9, "weighted center x")
    t.equal(ZoneLayout.grid(rows: 1, cols: 2, colWeights: [1, -1]).zones[0].w, 0.5, "negative weight → equal")
    t.equal(ZoneLayout.grid(rows: 1, cols: 2, colWeights: [1]).zones[0].w, 0.5, "mismatched weights → equal")
    t.equal(ZoneLayout.grid(rows: 1, cols: 2, colWeights: [.nan, 1]).zones[0].w, 0.5, "NaN weight → equal")
    t.equal(ZoneLayout.grid(rows: 0, cols: -3).zones.count, 1, "rows/cols clamp to ≥ 1")
    t.expect(ZoneLayout.grid(rows: 10, cols: 10).zones.count <= ZoneLayout.maxZones, "grid capped at max zones")
    t.equal(ZoneLayout.grid(rows: 50, cols: 1).zones.count, ZoneLayout.maxGridDimension, "dimension capped")
    let tiny = GridSpec.normalizedWeights([1000, 1], count: 2)
    t.expect(tiny[1] >= ZoneLayout.minZoneFraction - 1e-12, "min weight enforced")
    t.near(tiny.reduce(0, +), 1, tol: 1e-9, "weights sum to 1 after min enforcement")

    // Splitters
    let spec = GridSpec(rows: 1, cols: 2)
    t.near(spec.movingSplitter(.columns, index: 1, to: 0.7).colWeights[0], 0.7, tol: 1e-9, "splitter moves")
    t.near(spec.movingSplitter(.columns, index: 1, to: 0.999).colWeights[1], ZoneLayout.minZoneFraction, tol: 1e-9, "splitter clamped at min")
    t.equal(spec.movingSplitter(.columns, index: 0, to: 0.3), spec, "outer boundary immovable")
    t.equal(spec.movingSplitter(.columns, index: 1, to: .nan), spec, "NaN splitter ignored")
    t.equal(spec.movingSplitter(.rows, index: 1, to: 0.5), spec, "out-of-range row splitter ignored")

    // Built-ins
    t.equal(ZoneLayout.builtIns.count, 10, "ten built-in layouts")
    t.equal(Set(ZoneLayout.builtIns.map(\.id)).count, ZoneLayout.builtIns.count, "built-in ids unique")
    t.expect(ZoneLayout.builtIns.allSatisfy(\.isBuiltIn), "built-ins flagged")
    t.equal(ZoneLayout.builtIn(id: ZoneLayout.priorityGridID)?.name, "Priority Grid", "priority grid lookup")
    t.equal(ZoneLayout.builtIn(id: ZoneLayout.priorityGridID)?.zones.count, 3, "priority grid has 3 zones")
    t.expect(ZoneLayout.builtIn(id: UUID()) == nil, "unknown built-in id")
    t.expect(ZoneLayout.builtIns.allSatisfy { $0.sanitized().zones == $0.zones || $0.kind == .template }, "built-ins already valid")

    // Hit testing
    let cols3 = ZoneLayout.builtIn(id: ZoneLayout.columns3ID)!
    t.equal(cols3.zoneIndex(atX: 0.1, y: 0.5), 0, "left column hit")
    t.equal(cols3.zoneIndex(atX: 0.5, y: 0.5), 1, "middle column hit")
    t.equal(cols3.zoneIndex(atX: 0.99, y: 0.99), 2, "right column hit")
    t.expect(cols3.zoneIndex(atX: 1.2, y: 0.5) == nil, "outside → nil")
    t.expect(cols3.zoneIndex(atX: .nan, y: 0.5) == nil, "NaN point → nil")
    t.equal(cols3.zoneIndex(atX: 1.0 / 3, y: 0.5), 1, "shared edge → later zone")
    let overlap = ZoneLayout(name: "o", kind: .canvas, zones: [
        Zone(x: 0, y: 0, w: 1, h: 1), Zone(x: 0.4, y: 0.4, w: 0.2, h: 0.2),
    ])
    t.equal(overlap.zoneIndex(atX: 0.5, y: 0.5), 1, "overlap → smallest zone")
    t.equal(overlap.zoneIndex(atX: 0.1, y: 0.1), 0, "overlap outside small zone")
    t.expect(ZoneLayout(name: "e", kind: .canvas, zones: []).zoneIndex(atX: 0.5, y: 0.5) == nil, "empty layout")

    // Pixel frames with spacing
    let screen = ZRect(x: 0, y: 25, w: 1000, h: 800)
    var halves = ZoneLayout.grid(rows: 1, cols: 2, spacing: 10)
    let left = halves.zoneFrame(at: 0, in: screen)!
    let right = halves.zoneFrame(at: 1, in: screen)!
    t.equal(left, ZRect(x: 10, y: 35, w: 485, h: 780), "left frame: outer 10, inner 5")
    t.equal(right, ZRect(x: 505, y: 35, w: 485, h: 780), "right frame")
    t.near(right.minX - left.maxX, 10, "inner gap equals spacing")
    halves.spacing = 0
    t.equal(halves.zoneFrame(at: 0, in: screen), ZRect(x: 0, y: 25, w: 500, h: 800), "zero spacing")
    t.expect(halves.zoneFrame(at: 5, in: screen) == nil, "bad index → nil")
    let offScreen = ZRect(x: -1440, y: -200, w: 1440, h: 900)
    t.equal(ZoneLayout.frame(of: .unit, in: offScreen, spacing: 0), offScreen, "negative-origin screen (left monitor)")
    let collapsed = ZoneLayout.frame(of: ZRect(x: 0, y: 0, w: 0.02, h: 0.02), in: ZRect(x: 0, y: 0, w: 100, h: 100), spacing: 64)
    t.expect(collapsed.w >= 1 && collapsed.h >= 1, "huge spacing never yields empty frame")
    t.equal(ZoneLayout.frame(of: .unit, in: screen, spacing: .nan), screen, "NaN spacing → 0")
    t.equal(ZoneLayout.frame(of: .unit, in: screen, spacing: 1000).x, 64, "spacing clamped to max")

    // Union / span
    let grid22 = ZoneLayout.grid(rows: 2, cols: 2, spacing: 0)
    t.equal(grid22.unionRect(of: [0, 3]), .unit, "diagonal span covers whole screen")
    t.equal(grid22.unionRect(of: [0, 1]), ZRect(x: 0, y: 0, w: 1, h: 0.5), "top row span")
    t.expect(grid22.unionRect(of: []) == nil, "empty span")
    t.equal(grid22.unionRect(of: [0, 99]), grid22.zones[0].rect, "invalid indices ignored")
    t.equal(grid22.unionFrame(of: [0, 1], in: screen), ZRect(x: 0, y: 25, w: 1000, h: 400), "span pixel frame")
    t.equal(grid22.zoneIndices(coveredBy: ZRect(x: 0, y: 0, w: 1, h: 0.5)), [0, 1], "covered zones")

    // Matching / navigation
    let lf = grid22.zoneFrame(at: 2, in: screen)!
    t.equal(grid22.bestZone(matching: lf, in: screen), 2, "window frame matches zone")
    t.expect(grid22.bestZone(matching: ZRect(x: 300, y: 300, w: 50, h: 50), in: screen) == nil, "small window matches nothing")
    t.equal(grid22.adjacentZoneIndex(from: 3, forward: true), 0, "next wraps")
    t.equal(grid22.adjacentZoneIndex(from: 0, forward: false), 3, "previous wraps")
    t.equal(grid22.adjacentZoneIndex(from: nil, forward: true), 0, "no current → first")
    t.equal(grid22.adjacentZoneIndex(from: nil, forward: false), 3, "no current → last")
    t.expect(ZoneLayout(name: "e", kind: .canvas, zones: []).adjacentZoneIndex(from: nil, forward: true) == nil, "no zones")

    // Validation
    t.equal(ZoneLayout.sanitizeName("  My\u{0007}  Layout \n"), "My Layout", "name sanitized")
    t.equal(ZoneLayout.sanitizeName("   "), "Custom Layout", "empty name fallback")
    t.equal(ZoneLayout.sanitizeName(String(repeating: "a", count: 100)).count, ZoneLayout.maxNameLength, "name capped")
    let bad = ZoneLayout.sanitizeZone(Zone(x: 0.9, y: -1, w: 0.5, h: 0.001))
    t.near(bad.x, 0.5, "x clamped so zone fits")
    t.near(bad.y, 0, "y clamped to 0")
    t.near(bad.h, ZoneLayout.minZoneFraction, "min height enforced")
    t.equal(ZoneLayout.sanitizeZone(Zone(x: .nan, y: 0, w: 1, h: 1)).rect, .unit, "NaN zone → full")
    let many = ZoneLayout(name: "m", kind: .canvas, zones: (0..<60).map { _ in Zone(x: 0, y: 0, w: 0.5, h: 0.5) }, spacing: -4)
    let s = many.sanitized()
    t.equal(s.zones.count, ZoneLayout.maxZones, "zones capped at 40")
    t.equal(s.spacing, 0, "negative spacing → 0")
    let dupID = UUID()
    let dups = ZoneLayout(name: "d", kind: .canvas, zones: [Zone(id: dupID, x: 0, y: 0, w: 1, h: 1), Zone(id: dupID, x: 0, y: 0, w: 1, h: 1)])
    t.equal(Set(dups.sanitized().zones.map(\.id)).count, 2, "duplicate zone ids repaired")

    // Duplicate
    let copy = ZoneLayout.builtIns[0].duplicated()
    t.expect(!copy.isBuiltIn && copy.id != ZoneLayout.builtIns[0].id, "copy is custom with new id")
    t.equal(copy.kind, .grid, "template with grid becomes grid")
    t.equal(copy.name, "Priority Grid Copy", "copy name")
    t.equal(ZoneLayout.builtIns.first { $0.name == "Focus" }!.duplicated().kind, .canvas, "free template becomes canvas")

    // Codable round trip + tolerant decode
    if let data = try? JSONEncoder().encode(weighted), let back = try? JSONDecoder().decode(ZoneLayout.self, from: data) {
        t.equal(back, weighted, "layout round-trips")
    } else { t.expect(false, "layout encode/decode") }
    let minimal = #"{"zones":[{"id":"5A0E0000-0000-4000-8000-0000000000AA","x":0,"y":0,"w":1,"h":1}]}"#
    let decoded = try? JSONDecoder().decode(ZoneLayout.self, from: Data(minimal.utf8))
    t.equal(decoded?.zones.count, 1, "tolerant decode with missing fields")
    t.equal(decoded?.kind, .canvas, "missing kind → canvas")

    // Editor math
    let r = ZRect(x: 0.4, y: 0.4, w: 0.2, h: 0.2)
    t.equal(ZoneEditMath.move(r, dx: 1, dy: 1), ZRect(x: 0.8, y: 0.8, w: 0.2, h: 0.2), "move clamps inside")
    t.equal(ZoneEditMath.move(r, dx: -1, dy: 0).x, 0, "move clamps left")
    t.equal(ZoneEditMath.move(r, dx: .nan, dy: 0), r, "NaN move ignored")
    let grown = ZoneEditMath.resize(r, handle: .bottomRight, dx: 0.1, dy: 0.1)
    t.near(grown.w, 0.3, "resize grows width")
    t.near(grown.x, 0.4, "resize keeps origin")
    let shrunk = ZoneEditMath.resize(r, handle: .left, dx: 0.5, dy: 0)
    t.near(shrunk.w, ZoneLayout.minZoneFraction, "resize never below min")
    t.near(shrunk.maxX, 0.6, "opposite edge fixed")
    t.near(ZoneEditMath.resize(r, handle: .top, dx: 0, dy: -1).y, 0, "resize clamps top")
    t.near(ZoneEditMath.snap(0.13, step: 0.25), 0.25, "snap rounds")
    t.near(ZoneEditMath.snap(0.13, step: nil), 0.13, "no snap step")
    t.near(ZoneEditMath.snap(0.13, step: -1), 0.13, "invalid snap step ignored")
    t.expect(ZRect.unit.contains(ZoneEditMath.newZoneRect(existingCount: 7)), "new zone fits")

    // ZRect
    t.near(ZRect(x: 0, y: 0, w: 2, h: 2).iou(ZRect(x: 1, y: 0, w: 2, h: 2)), 1.0 / 3, tol: 1e-9, "iou")
    t.expect(ZRect(x: 0, y: 0, w: 1, h: 1).intersection(ZRect(x: 2, y: 2, w: 1, h: 1)) == nil, "disjoint intersection")

    // Cross-monitor stepping (ZoneLayout.step)
    func st(_ s: Int, _ z: Int?, _ f: Bool, _ c: [Int], _ a: Bool) -> String {
        ZoneLayout.step(screen: s, zone: z, forward: f, zoneCounts: c, acrossScreens: a).map { "\($0.screen):\($0.zone)" } ?? "nil"
    }
    t.equal(st(0, 0, true, [3, 2], true), "0:1", "step within screen")
    t.equal(st(0, 2, true, [3, 2], true), "1:0", "past last zone -> next screen first zone")
    t.equal(st(1, 0, false, [3, 2], true), "0:2", "before first zone -> previous screen last zone")
    t.equal(st(1, 1, true, [3, 2], true), "0:0", "last screen wraps to first screen")
    t.equal(st(0, 2, true, [3, 2], false), "0:0", "crossing off -> wrap within screen")
    t.equal(st(0, 2, true, [3], true), "0:0", "single screen wraps")
    t.equal(st(0, nil, true, [3, 2], true), "0:0", "unsnapped forward -> first zone")
    t.equal(st(0, nil, false, [3, 2], true), "0:2", "unsnapped backward -> last zone")
    t.equal(st(0, 2, true, [3, 0, 4], true), "2:0", "skips screens without zones")
    t.equal(st(0, nil, true, [0, 0], true), "nil", "no zones anywhere")
    t.equal(st(5, 0, true, [3], true), "nil", "bad screen index")
    t.equal(st(0, 9, true, [3, 2], true), "0:0", "stale zone index treated as unsnapped")
    t.equal(st(0, 9, true, [3], false), "0:0", "stale zone index, single screen")
}
