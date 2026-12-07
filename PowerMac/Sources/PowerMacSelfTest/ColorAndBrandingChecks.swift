import Foundation
import PowerMacCore

func runColorChecks(_ t: inout Checker) {
    t.suite = "Color"
    t.equal(RGBAColor(hex: "#FF8000")?.hex, "#FF8000", "hex round-trip")
    t.equal(RGBAColor(hex: "f80")?.hex, "#FF8800", "3-digit hex expands")
    t.equal(RGBAColor(hex: "#11223380")?.r8, 0x11, "8-digit hex red")
    t.near(RGBAColor(hex: "#11223380")?.a ?? 0, 128.0 / 255, tol: 1e-9, "8-digit hex alpha")
    t.expect(RGBAColor(hex: "#GG0000") == nil, "invalid hex rejected")
    t.expect(RGBAColor(hex: "#12345") == nil, "wrong-length hex rejected")
    t.expect(RGBAColor(hex: "") == nil, "empty hex rejected")
    let red = RGBAColor(r: 1, g: 0, b: 0)
    t.equal(ColorFormat.rgb.string(for: red), "rgb(255, 0, 0)", "rgb format")
    t.equal(ColorFormat.hsl.string(for: red), "hsl(0, 100%, 50%)", "hsl format")
    t.equal(ColorFormat.hsv.string(for: red), "hsv(0, 100%, 100%)", "hsv format")
    t.equal(ColorFormat.cmyk.string(for: red), "cmyk(0%, 100%, 100%, 0%)", "cmyk format")
    t.equal(ColorFormat.decimal.string(for: red), "16711680", "decimal format")
    t.equal(ColorFormat.cmyk.string(for: RGBAColor(r: 0, g: 0, b: 0)), "cmyk(0%, 0%, 0%, 100%)", "black cmyk no NaN")
    t.equal(ColorFormat.hsl.string(for: RGBAColor(r: 0.5, g: 0.5, b: 0.5)), "hsl(0, 0%, 50%)", "gray hsl")
    let blue = RGBAColor(r: 0, g: 0, b: 1)
    t.near(blue.hsl.h, 240, "blue hue")
    t.equal(RGBAColor(r: 2, g: -1, b: .nan).hex, "#FF0000", "components clamp, NaN -> 0")
    t.equal(red.shaded(1).hex, "#FFFFFF", "shade to white")
    t.equal(red.shaded(-1).hex, "#000000", "shade to black")
    t.expect(RGBAColor(r: 1, g: 1, b: 1).luminance > 0.99, "white luminance")
}

func runBrandingChecks(_ t: inout Checker) {
    t.suite = "Branding"
    t.equal(BrandingRules.sanitizeLogoURL("https://example.com/logo.png"), "https://example.com/logo.png", "https allowed")
    t.equal(BrandingRules.sanitizeLogoURL(" http://example.com/a.png "), "http://example.com/a.png", "http allowed + trimmed")
    t.expect(BrandingRules.sanitizeLogoURL("javascript:alert(1)") == nil, "javascript rejected")
    t.expect(BrandingRules.sanitizeLogoURL("file:///etc/passwd") == nil, "file rejected")
    t.expect(BrandingRules.sanitizeLogoURL("https://user:pw@example.com/a.png") == nil, "credentials in URL rejected")
    t.expect(BrandingRules.sanitizeLogoURL("data:image/svg+xml;base64,PHN2Zz4=") == nil, "svg data rejected")
    t.expect(BrandingRules.sanitizeLogoURL("data:text/html;base64,PGI+") == nil, "non-image data rejected")
    t.expect(BrandingRules.sanitizeLogoURL("data:image/png,abc") == nil, "non-base64 data rejected")
    t.expect(BrandingRules.sanitizeLogoURL("data:image/png;base64,") == nil, "empty payload rejected")
    let url = BrandingRules.makeDataURL(mimeType: "image/png", data: Data([1, 2, 3]))
    t.expect(url != nil, "makeDataURL png")
    t.equal(BrandingRules.decodeDataURL(url ?? ""), Data([1, 2, 3]), "data URL round-trip")
    t.expect(BrandingRules.makeDataURL(mimeType: "image/png", data: Data(count: BrandingRules.maxLogoBytes + 1)) == nil, "oversize rejected")
    t.equal(BrandingRules.sanitizeDisplayName("  Acme\u{0007} Tools  "), "Acme Tools", "control chars stripped")
    t.equal(BrandingRules.sanitizeDisplayName("   "), BrandingRules.defaultDisplayName, "empty name -> default")
    t.equal(BrandingRules.sanitizeDisplayName(String(repeating: "x", count: 200)).count, 60, "name length capped")
    t.equal(BrandingRules.sanitizeAccentHex("ff0000"), "#FF0000", "accent normalized")
    t.equal(BrandingRules.sanitizeAccentHex("nope"), BrandingRules.defaultAccentHex, "bad accent -> default")
}
