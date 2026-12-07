import Foundation

/// Validation rules for user-supplied branding (logo URL, display name, accent).
/// Kept in the portable core so the rules are covered by the self-test runner.
public enum BrandingRules {
    public static let defaultDisplayName = "PowerMac"
    public static let defaultAccentHex = "#0A84FF"
    public static let maxDisplayNameLength = 60
    /// Upper bound for an uploaded logo stored as a data: URL (bytes of the image).
    public static let maxLogoBytes = 2 * 1024 * 1024

    private static let allowedDataImageTypes: Set<String> = [
        "image/png", "image/jpeg", "image/jpg", "image/gif", "image/webp", "image/tiff", "image/bmp", "image/heic",
    ]

    /// Returns the URL string if it is `http(s)://host…` or `data:image/<allowed>;base64,…`,
    /// otherwise nil. Anything else (file:, javascript:, svg data URLs, …) is rejected.
    /// SVG is deliberately excluded: it can carry script and is not needed for a logo.
    public static func sanitizeLogoURL(_ raw: String) -> String? {
        let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return nil }
        let lower = s.lowercased()
        if lower.hasPrefix("data:") {
            guard let comma = s.firstIndex(of: ","), let lowerComma = lower.firstIndex(of: ",") else { return nil }
            let header = lower[lower.index(lower.startIndex, offsetBy: 5)..<lowerComma]
            let parts = header.split(separator: ";").map(String.init)
            guard parts.count == 2, parts[1] == "base64", allowedDataImageTypes.contains(parts[0]) else { return nil }
            let payload = s[s.index(after: comma)...]
            guard !payload.isEmpty, payload.count <= (maxLogoBytes / 3 + 1) * 4 else { return nil }
            return s
        }
        guard let comps = URLComponents(string: s),
              let scheme = comps.scheme?.lowercased(), scheme == "https" || scheme == "http",
              let host = comps.host, !host.isEmpty,
              comps.user == nil, comps.password == nil else { return nil }
        return s
    }

    /// Decodes a sanitized data: URL into its raw bytes.
    public static func decodeDataURL(_ s: String) -> Data? {
        guard sanitizeLogoURL(s) != nil, s.lowercased().hasPrefix("data:"),
              let comma = s.firstIndex(of: ",") else { return nil }
        return Data(base64Encoded: String(s[s.index(after: comma)...]), options: .ignoreUnknownCharacters)
    }

    public static func makeDataURL(mimeType: String, data: Data) -> String? {
        let mime = mimeType.lowercased()
        guard allowedDataImageTypes.contains(mime), !data.isEmpty, data.count <= maxLogoBytes else { return nil }
        return "data:\(mime);base64,\(data.base64EncodedString())"
    }

    /// Trims, strips control characters, and length-limits a display name.
    /// Empty input falls back to the default product name.
    public static func sanitizeDisplayName(_ raw: String) -> String {
        let cleaned = String(raw.unicodeScalars.filter { !CharacterSet.controlCharacters.contains($0) }.map(Character.init))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if cleaned.isEmpty { return defaultDisplayName }
        return String(cleaned.prefix(maxDisplayNameLength))
    }

    /// Normalizes an accent color to `#RRGGBB`, or returns the default.
    public static func sanitizeAccentHex(_ raw: String) -> String {
        RGBAColor(hex: raw)?.hex ?? defaultAccentHex
    }
}
