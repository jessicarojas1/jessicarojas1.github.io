import Foundation
#if canImport(CoreGraphics)
import CoreGraphics  // CGPoint/CGRect operators; Foundation provides them on Linux
#endif
import PowerMacCore

func runZoomDrawChecks(_ t: inout Checker) {
    t.suite = "ZoomDraw"
    let size = CGSize(width: 1000, height: 600)
    func near(_ t: inout Checker, _ a: CGPoint, _ x: Double, _ y: Double, _ m: String) {
        t.near(Double(a.x), x, m + " (x)"); t.near(Double(a.y), y, m + " (y)")
    }

    // Panning reaches every corner and never shows anything outside the image.
    var v = ZoomViewport(size: size, scale: 2, cursor: .zero)
    near(&t, v.origin, 0, 0, "cursor at 0,0 shows that corner")
    v.pan(toCursor: CGPoint(x: 1000, y: 600))
    near(&t, v.origin, 500, 300, "cursor at far corner shows that corner")
    v.pan(toCursor: CGPoint(x: 400, y: 100))
    near(&t, v.imagePoint(CGPoint(x: 400, y: 100)), 400, 100, "point under cursor is unchanged by zooming")
    v.pan(toCursor: CGPoint(x: 5000, y: -900))
    near(&t, v.origin, 500, 0, "cursor outside the screen is clamped")

    // Zooming holds the point under the cursor.
    v = ZoomViewport(size: size, scale: 2, cursor: CGPoint(x: 300, y: 300))
    let p = CGPoint(x: 600, y: 200), before = v.imagePoint(p)
    v.zoom(to: 4, around: p)
    near(&t, v.imagePoint(p), Double(before.x), Double(before.y), "zoom in keeps the point under the cursor")
    v.zoom(to: 1, around: p)
    near(&t, v.origin, 0, 0, "zooming out fully shows the whole screen")
    t.equal(v.visible, CGRect(origin: .zero, size: size), "scale 1 shows everything")
    v.zoom(to: 99, around: p)
    t.near(v.scale, ZoomViewport.maxScale, "scale capped")
    v.zoom(to: 0.1, around: p)
    t.near(v.scale, 1, "scale never below 1")
    v.zoom(to: .nan, around: p)
    t.near(v.scale, 1, "NaN scale rejected")
    t.near(Double(ZoomViewport(size: size, scale: 4, cursor: .zero).unitRect.width), 0.25, "unit rect")
    t.equal(ZoomViewport(size: .zero, scale: 2, cursor: .zero).unitRect.width, 1, "empty size does not divide by zero")

    // Strokes
    var pen = DrawStroke(tool: .pen, color: .red, width: 4, start: .zero)
    t.expect(pen.isVisible, "a click with the pen is a dot")
    pen.extend(to: CGPoint(x: 0.1, y: 0))
    t.equal(pen.points.count, 1, "tiny moves skipped")
    for i in 1...DrawStroke.maxPoints + 50 { pen.extend(to: CGPoint(x: Double(i), y: 0)) }
    t.equal(pen.points.count, DrawStroke.maxPoints, "point count bounded")
    var rect = DrawStroke(tool: .rectangle, color: .blue, width: 4, start: CGPoint(x: 50, y: 80))
    t.expect(!rect.isVisible, "a click with a shape draws nothing")
    rect.extend(to: CGPoint(x: 90, y: 90))
    rect.extend(to: CGPoint(x: 10, y: 20))
    t.equal(rect.points.count, 2, "shapes keep start and end only")
    t.equal(rect.box, CGRect(x: 10, y: 20, width: 40, height: 60), "box is normalized")
    t.expect(rect.arrowBarbs == nil, "only arrows have barbs")
    var arrow = DrawStroke(tool: .arrow, color: .red, width: 5, start: .zero)
    t.expect(arrow.arrowBarbs == nil, "no barbs before dragging")
    arrow.extend(to: CGPoint(x: 100, y: 0))
    if let (a, b) = arrow.arrowBarbs {
        t.expect(a.x < 100 && b.x < 100, "barbs point back along the arrow")
        t.near(Double(a.y), -Double(b.y), "barbs are symmetric")
        t.near(Double(hypot(a.x - 100, a.y)), 20, "barb length follows the width")
    } else { t.expect(false, "arrow has barbs") }

    // Drawing
    var d = Drawing()
    d.undo()
    t.expect(d.isEmpty, "undo on an empty drawing is harmless")
    d.begin(pen); d.end()
    d.begin(DrawStroke(tool: .line, color: .red, width: 4, start: .zero)); d.end()
    t.equal(d.strokes.count, 1, "stray shape click not kept")
    d.begin(rect)
    d.undo()
    t.expect(d.current == nil && d.strokes.count == 1, "undo cancels the stroke in progress first")
    d.undo()
    t.expect(d.isEmpty, "undo removes the last stroke")
    d.begin(rect); d.begin(arrow)
    t.equal(d.strokes.count, 1, "starting a stroke finishes the previous one")
    d.clear()
    t.expect(d.isEmpty, "clear")

    t.equal(Set(DrawColor.allCases.map(\.key)).count, DrawColor.allCases.count, "color keys are unique")
    t.equal(DrawColor.forKey("g"), .green, "color by key")
    t.expect(DrawColor.forKey("z") == nil, "unknown color key")
    t.expect(DrawColor.allCases.allSatisfy { RGBAColor(hex: $0.hex) != nil }, "color hex values parse")
}
