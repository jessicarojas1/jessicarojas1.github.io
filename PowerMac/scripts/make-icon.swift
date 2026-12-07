// Renders the PowerMac app icon to an .iconset. Run via scripts/build-app.sh.
import AppKit

let out = CommandLine.arguments.count > 1 ? CommandLine.arguments[1] : "AppIcon.iconset"
try? FileManager.default.createDirectory(atPath: out, withIntermediateDirectories: true)

func render(_ px: Int) -> Data? {
    let s = CGFloat(px)
    guard let rep = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: px, pixelsHigh: px, bitsPerSample: 8,
                                     samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
                                     colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0) else { return nil }
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
    let inset = s * 0.09
    let rect = NSRect(x: inset, y: inset, width: s - inset * 2, height: s - inset * 2)
    let path = NSBezierPath(roundedRect: rect, xRadius: rect.width * 0.225, yRadius: rect.width * 0.225)
    NSGradient(colors: [NSColor(srgbRed: 0.04, green: 0.52, blue: 1, alpha: 1),
                        NSColor(srgbRed: 0.36, green: 0.20, blue: 0.95, alpha: 1)])?.draw(in: path, angle: -60)
    // 3-zone grid motif (FancyZones) with a bolt on top.
    NSColor.white.withAlphaComponent(0.22).setFill()
    let g = rect.insetBy(dx: rect.width * 0.14, dy: rect.height * 0.14)
    let gap = g.width * 0.04
    let colW = (g.width - gap * 2) / 4
    NSBezierPath(roundedRect: NSRect(x: g.minX, y: g.minY, width: colW, height: g.height), xRadius: gap, yRadius: gap).fill()
    NSBezierPath(roundedRect: NSRect(x: g.minX + colW + gap, y: g.minY, width: colW * 2, height: g.height), xRadius: gap, yRadius: gap).fill()
    NSBezierPath(roundedRect: NSRect(x: g.maxX - colW, y: g.minY, width: colW, height: g.height), xRadius: gap, yRadius: gap).fill()
    if let bolt = NSImage(systemSymbolName: "bolt.fill", accessibilityDescription: nil)?
        .withSymbolConfiguration(.init(pointSize: s * 0.42, weight: .bold)) {
        let tinted = NSImage(size: bolt.size, flipped: false) { r in
            bolt.draw(in: r); NSColor.white.set(); r.fill(using: .sourceAtop); return true
        }
        let b = NSRect(x: (s - bolt.size.width) / 2, y: (s - bolt.size.height) / 2, width: bolt.size.width, height: bolt.size.height)
        tinted.draw(in: b)
    }
    NSGraphicsContext.restoreGraphicsState()
    return rep.representation(using: .png, properties: [:])
}

for base in [16, 32, 128, 256, 512] {
    for scale in [1, 2] {
        let name = scale == 1 ? "icon_\(base)x\(base).png" : "icon_\(base)x\(base)@2x.png"
        guard let d = render(base * scale) else { fatalError("render failed") }
        try! d.write(to: URL(fileURLWithPath: out).appendingPathComponent(name))
    }
}
print("wrote \(out)")
