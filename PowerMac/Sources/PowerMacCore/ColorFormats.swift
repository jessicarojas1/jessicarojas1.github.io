import Foundation

/// An sRGB color with components in 0...1. Pure value type so the formatting
/// logic is testable without AppKit.
public struct RGBAColor: Codable, Equatable, Hashable, Sendable {
    public var r: Double
    public var g: Double
    public var b: Double
    public var a: Double

    public init(r: Double, g: Double, b: Double, a: Double = 1) {
        self.r = RGBAColor.clamp(r)
        self.g = RGBAColor.clamp(g)
        self.b = RGBAColor.clamp(b)
        self.a = RGBAColor.clamp(a)
    }

    /// Accepts `#RGB`, `#RRGGBB`, `#RRGGBBAA` (leading `#` optional).
    public init?(hex: String) {
        var s = hex.trimmingCharacters(in: .whitespacesAndNewlines)
        if s.hasPrefix("#") { s.removeFirst() }
        guard s.allSatisfy({ $0.isHexDigit }) else { return nil }
        if s.count == 3 { s = s.map { "\($0)\($0)" }.joined() }
        guard s.count == 6 || s.count == 8, let v = UInt64(s, radix: 16) else { return nil }
        if s.count == 6 {
            self.init(r: Double((v >> 16) & 0xFF) / 255, g: Double((v >> 8) & 0xFF) / 255, b: Double(v & 0xFF) / 255)
        } else {
            self.init(r: Double((v >> 24) & 0xFF) / 255, g: Double((v >> 16) & 0xFF) / 255,
                      b: Double((v >> 8) & 0xFF) / 255, a: Double(v & 0xFF) / 255)
        }
    }

    static func clamp(_ v: Double) -> Double { v.isFinite ? min(max(v, 0), 1) : 0 }

    public var r8: Int { Int((r * 255).rounded()) }
    public var g8: Int { Int((g * 255).rounded()) }
    public var b8: Int { Int((b * 255).rounded()) }

    public var hex: String { String(format: "#%02X%02X%02X", r8, g8, b8) }

    /// Hue 0..<360, saturation/lightness 0...1.
    public var hsl: (h: Double, s: Double, l: Double) {
        let mx = max(r, g, b), mn = min(r, g, b)
        let l = (mx + mn) / 2
        guard mx != mn else { return (0, 0, l) }
        let d = mx - mn
        let s = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn)
        return (hue(mx: mx, d: d), s, l)
    }

    /// Hue 0..<360, saturation/value 0...1.
    public var hsv: (h: Double, s: Double, v: Double) {
        let mx = max(r, g, b), mn = min(r, g, b)
        let d = mx - mn
        let s = mx == 0 ? 0 : d / mx
        return (d == 0 ? 0 : hue(mx: mx, d: d), s, mx)
    }

    public var cmyk: (c: Double, m: Double, y: Double, k: Double) {
        let k = 1 - max(r, g, b)
        guard k < 1 else { return (0, 0, 0, 1) }
        return ((1 - r - k) / (1 - k), (1 - g - k) / (1 - k), (1 - b - k) / (1 - k), k)
    }

    private func hue(mx: Double, d: Double) -> Double {
        var h: Double
        if mx == r { h = (g - b) / d + (g < b ? 6 : 0) }
        else if mx == g { h = (b - r) / d + 2 }
        else { h = (r - g) / d + 4 }
        h *= 60
        return h >= 360 ? h - 360 : h
    }

    /// Mix toward white (amount > 0) or black (amount < 0). amount in -1...1.
    public func shaded(_ amount: Double) -> RGBAColor {
        let t = min(max(amount, -1), 1)
        let target: Double = t >= 0 ? 1 : 0
        let f = abs(t)
        return RGBAColor(r: r + (target - r) * f, g: g + (target - g) * f, b: b + (target - b) * f, a: a)
    }

    /// WCAG relative luminance, used to pick legible text over a swatch.
    public var luminance: Double {
        func lin(_ c: Double) -> Double { c <= 0.03928 ? c / 12.92 : pow((c + 0.055) / 1.055, 2.4) }
        return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)
    }
}

public enum ColorFormat: String, CaseIterable, Codable, Identifiable, Sendable {
    case hex, rgb, rgba, hsl, hsv, cmyk, decimal, swiftUI, nsColor, uiColor

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .hex: return "HEX"
        case .rgb: return "RGB"
        case .rgba: return "RGBA"
        case .hsl: return "HSL"
        case .hsv: return "HSV / HSB"
        case .cmyk: return "CMYK"
        case .decimal: return "Decimal"
        case .swiftUI: return "SwiftUI Color"
        case .nsColor: return "NSColor"
        case .uiColor: return "UIColor"
        }
    }

    public func string(for c: RGBAColor) -> String {
        func p(_ v: Double) -> Int { Int((v * 100).rounded()) }
        func f(_ v: Double) -> String { String(format: "%.3f", v) }
        switch self {
        case .hex: return c.hex
        case .rgb: return "rgb(\(c.r8), \(c.g8), \(c.b8))"
        case .rgba: return "rgba(\(c.r8), \(c.g8), \(c.b8), \(String(format: "%.2f", c.a)))"
        case .hsl:
            let v = c.hsl
            return "hsl(\(Int(v.h.rounded()) % 360), \(p(v.s))%, \(p(v.l))%)"
        case .hsv:
            let v = c.hsv
            return "hsv(\(Int(v.h.rounded()) % 360), \(p(v.s))%, \(p(v.v))%)"
        case .cmyk:
            let v = c.cmyk
            return "cmyk(\(p(v.c))%, \(p(v.m))%, \(p(v.y))%, \(p(v.k))%)"
        case .decimal: return String((c.r8 << 16) | (c.g8 << 8) | c.b8)
        case .swiftUI: return "Color(red: \(f(c.r)), green: \(f(c.g)), blue: \(f(c.b)))"
        case .nsColor: return "NSColor(srgbRed: \(f(c.r)), green: \(f(c.g)), blue: \(f(c.b)), alpha: \(f(c.a)))"
        case .uiColor: return "UIColor(red: \(f(c.r)), green: \(f(c.g)), blue: \(f(c.b)), alpha: \(f(c.a)))"
        }
    }
}
