import Foundation
import PowerMacCore

func runResizeChecks(_ t: inout Checker) {
    t.suite = "Resize"
    let landscape = PixelSize(width: 4000, height: 3000)
    let portrait = PixelSize(width: 3000, height: 4000)

    func plan(_ s: PixelSize, _ r: ResizeRequest) -> ResizePlan? { try? ResizeMath.plan(source: s, request: r) }

    // Fit
    t.equal(plan(landscape, ResizeRequest(width: 1920, height: 1080))?.output, PixelSize(width: 1440, height: 1080), "fit limited by height")
    t.equal(plan(PixelSize(width: 4000, height: 1000), ResizeRequest(width: 1920, height: 1080))?.output, PixelSize(width: 1920, height: 480), "fit limited by width")
    t.equal(plan(landscape, ResizeRequest(width: 1920, height: 1080))?.isUniformScale, true, "fit is uniform")
    // Orientation swap
    t.equal(plan(portrait, ResizeRequest(width: 1920, height: 1080, ignoreOrientation: true))?.output, PixelSize(width: 1080, height: 1440), "portrait swaps box")
    t.equal(plan(portrait, ResizeRequest(width: 1920, height: 1080, ignoreOrientation: false))?.output, PixelSize(width: 810, height: 1080), "no swap when disabled")
    t.equal(plan(PixelSize(width: 500, height: 500), ResizeRequest(width: 200, height: 100))?.output, PixelSize(width: 100, height: 100), "square source never swaps")
    // Fill
    let fill = plan(landscape, ResizeRequest(width: 1000, height: 1000, fit: .fill))
    t.equal(fill?.output, PixelSize(width: 1000, height: 1000), "fill output is the box")
    t.equal(fill?.drawSize, PixelSize(width: 1333, height: 1000), "fill draw size covers box")
    t.equal(fill?.cropOriginX, 166, "fill crop centered x")
    t.equal(fill?.cropOriginY, 0, "fill crop y")
    t.equal(fill?.isUniformScale, false, "fill needs CGContext path")
    // Stretch
    t.equal(plan(landscape, ResizeRequest(width: 100, height: 900, fit: .stretch, ignoreOrientation: false))?.output, PixelSize(width: 100, height: 900), "stretch exact")
    // Auto axis
    t.equal(plan(landscape, ResizeRequest(width: 800, height: 0, fit: .fill))?.output, PixelSize(width: 800, height: 600), "height auto keeps aspect")
    t.equal(plan(landscape, ResizeRequest(width: 0, height: 300, fit: .stretch))?.output, PixelSize(width: 400, height: 300), "width auto keeps aspect")
    // Shrink only
    let small = PixelSize(width: 640, height: 480)
    let s1 = plan(small, ResizeRequest(width: 1920, height: 1080, shrinkOnly: true))
    t.equal(s1?.output, small, "shrink-only refuses enlarge (fit)")
    t.equal(s1?.isIdentity, true, "shrink-only identity flag")
    t.equal(plan(small, ResizeRequest(width: 1920, height: 1080, shrinkOnly: false))?.output, PixelSize(width: 1440, height: 1080), "enlarge allowed when off")
    t.equal(plan(small, ResizeRequest(width: 1000, height: 100, fit: .stretch, shrinkOnly: true, ignoreOrientation: false))?.output, small, "shrink-only stretch any axis up -> identity")
    t.equal(plan(small, ResizeRequest(width: 400, height: 400, fit: .fill, shrinkOnly: true))?.output, PixelSize(width: 400, height: 400), "shrink-only fill shrinking ok")
    // Percent
    t.equal(plan(landscape, ResizeRequest(width: 50, height: 50, unit: .percent))?.output, PixelSize(width: 2000, height: 1500), "50%")
    t.equal(plan(landscape, ResizeRequest(width: 25, height: 0, unit: .percent))?.output, PixelSize(width: 1000, height: 750), "single percent applies to both")
    t.equal(plan(PixelSize(width: 3, height: 3), ResizeRequest(width: 1, height: 1, unit: .percent))?.output, PixelSize(width: 1, height: 1), "never below 1 px")
    t.equal(plan(PixelSize(width: 5, height: 3), ResizeRequest(width: 50, height: 50, unit: .percent))?.output, PixelSize(width: 3, height: 2), "rounds half away from zero")
    // Invalid / boundaries
    t.expect(plan(PixelSize(width: 0, height: 10), ResizeRequest(width: 10, height: 10)) == nil, "zero source rejected")
    t.expect(plan(landscape, ResizeRequest(width: 0, height: 0)) == nil, "both auto rejected")
    t.expect(plan(landscape, ResizeRequest(width: -5, height: 10)) == nil, "negative rejected")
    t.expect(plan(landscape, ResizeRequest(width: .nan, height: 10)) == nil, "NaN rejected")
    t.expect(plan(landscape, ResizeRequest(width: .infinity, height: 10)) == nil, "infinity rejected")
    t.expect(plan(landscape, ResizeRequest(width: 40_000, height: 10)) == nil, "over max dimension rejected")
    t.expect(plan(landscape, ResizeRequest(width: 5000, height: 0, unit: .percent)) == nil, "over max percent rejected")
    t.expect(plan(PixelSize(width: 1, height: 30000), ResizeRequest(width: 30000, height: 30000, fit: .fill)) == nil, "fill draw size over limit rejected")
    t.expect(plan(landscape, ResizeRequest(width: 20000, height: 20000, fit: .stretch)) == nil, "over max pixels rejected")
    t.expect(plan(PixelSize(width: 1, height: 1), ResizeRequest(width: 32768, height: 1)) != nil, "1px source to max width ok")
    t.equal(plan(PixelSize(width: Int.max / 8, height: 1), ResizeRequest(width: 100, height: 100))?.output, PixelSize(width: 100, height: 1), "huge source no overflow")

    // Templates
    t.equal(ResizeMath.renderTemplate(ResizeMath.defaultTemplate, originalName: "photo", presetName: "Small", width: 854, height: 480), "photo (Small)", "default template")
    t.equal(ResizeMath.renderTemplate("%1_%3x%4", originalName: "a", presetName: "S", width: 10, height: 20), "a_10x20", "w/h tokens")
    t.equal(ResizeMath.renderTemplate("100%% %9 %", originalName: "a", presetName: "S", width: 1, height: 1), "100% %9 %", "literal percents")
    t.equal(ResizeMath.renderTemplate("%10", originalName: "a", presetName: "S", width: 1, height: 1), "a0", "%1 followed by digit")
    t.equal(ResizeMath.sanitizeBaseName("a/b:c", fileExtension: "png"), "a-b-c", "slash and colon replaced")
    t.equal(ResizeMath.sanitizeBaseName("  ..hidden\u{0}\u{7} ", fileExtension: "png"), "hidden", "dots, NUL, control, spaces stripped")
    t.equal(ResizeMath.sanitizeBaseName("   ", fileExtension: "png", fallback: "orig"), "orig", "empty -> fallback")
    t.equal(ResizeMath.sanitizeBaseName("", fileExtension: "png", fallback: "..."), "image", "empty fallback -> image")
    let long = ResizeMath.sanitizeBaseName(String(repeating: "é", count: 300), fileExtension: "jpeg")
    t.expect(long.utf8.count + ".jpeg".utf8.count + 8 <= 255, "length capped with suffix room")
    t.expect(!long.isEmpty && long.allSatisfy { $0 == "é" }, "truncated on character boundary")
    t.equal(ResizeMath.truncateUTF8("👍👍", maxBytes: 5), "👍", "emoji not split")

    // Collisions
    t.equal(ResizeMath.uniqueFilename(base: "a", fileExtension: "png", existing: []), "a.png", "no collision")
    t.equal(ResizeMath.uniqueFilename(base: "a", fileExtension: "png", existing: ["A.PNG"]), "a 2.png", "case-insensitive collision")
    t.equal(ResizeMath.uniqueFilename(base: "a", fileExtension: "png", existing: ["a.png", "a 2.png", "a 3.png"]), "a 4.png", "counts up")
    t.equal(ResizeMath.uniqueFilename(base: "é", fileExtension: "", existing: ["e\u{301}"]), "é 2", "normalization-insensitive")

    // Formats
    t.equal(ResizeOutputFormat.same.fileExtension(original: "JPG"), "JPG", "same keeps ext")
    t.equal(ResizeOutputFormat.same.fileExtension(original: ""), "png", "same without ext -> png")
    t.equal(ResizeOutputFormat.jpeg.fileExtension(original: "png"), "jpg", "jpeg ext")
    t.equal(ResizePreset.defaults.map(\.name), ["Small", "Medium", "Large", "Phone"], "default presets")
}
