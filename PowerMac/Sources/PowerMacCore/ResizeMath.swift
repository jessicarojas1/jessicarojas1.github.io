import Foundation

// Portable geometry + naming rules for the Image Resizer. No image I/O here:
// the app target does the decoding/encoding with ImageIO and asks this file
// what size to produce and what to call the result.

/// How the source is mapped onto the requested box.
public enum ResizeFit: String, Codable, CaseIterable, Identifiable, Sendable {
    /// Scale uniformly so the whole image fits inside the box (output may be smaller on one axis).
    case fit
    /// Scale uniformly so the box is fully covered, then center-crop to exactly the box.
    case fill
    /// Scale each axis independently to exactly the box (aspect ratio not preserved).
    case stretch

    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .fit: return "Fit within"
        case .fill: return "Fill & crop"
        case .stretch: return "Stretch"
        }
    }
}

public enum ResizeUnit: String, Codable, CaseIterable, Identifiable, Sendable {
    case pixels, percent
    public var id: String { rawValue }
    public var label: String { self == .pixels ? "px" : "%" }
}

/// Output encoding. `.same` keeps the source's format.
public enum ResizeOutputFormat: String, Codable, CaseIterable, Identifiable, Sendable {
    case same, png, jpeg, heic, tiff
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .same: return "Same as original"
        case .png: return "PNG"
        case .jpeg: return "JPEG"
        case .heic: return "HEIC"
        case .tiff: return "TIFF"
        }
    }
    /// File extension to write. For `.same` the original extension is kept
    /// (or "png" when the original has none).
    public func fileExtension(original: String) -> String {
        switch self {
        case .same: return original.isEmpty ? "png" : original
        case .png: return "png"
        case .jpeg: return "jpg"
        case .heic: return "heic"
        case .tiff: return "tiff"
        }
    }
    /// Whether the encoder honours a lossy quality setting.
    public var usesQuality: Bool { self == .jpeg || self == .heic }
}

/// A named size. `width`/`height` are pixels or percent depending on `unit`.
/// A pixel dimension of 0 means "auto" (derived from the aspect ratio).
public struct ResizePreset: Codable, Equatable, Hashable, Identifiable, Sendable {
    public var id: UUID
    public var name: String
    public var width: Double
    public var height: Double
    public var unit: ResizeUnit

    public init(id: UUID = UUID(), name: String, width: Double, height: Double, unit: ResizeUnit = .pixels) {
        self.id = id
        self.name = name
        self.width = width
        self.height = height
        self.unit = unit
    }

    public static let defaults: [ResizePreset] = [
        ResizePreset(name: "Small", width: 854, height: 480),
        ResizePreset(name: "Medium", width: 1366, height: 768),
        ResizePreset(name: "Large", width: 1920, height: 1080),
        ResizePreset(name: "Phone", width: 320, height: 568),
    ]
}

public struct PixelSize: Equatable, Hashable, Sendable, CustomStringConvertible {
    public var width: Int
    public var height: Int
    public init(width: Int, height: Int) { self.width = width; self.height = height }
    public var description: String { "\(width)×\(height)" }
}

/// What the renderer must do.
public struct ResizePlan: Equatable, Sendable {
    /// Final canvas size written to disk.
    public var output: PixelSize
    /// Size the source is drawn at before cropping. Equals `output` except for `.fill`,
    /// where it is >= `output` on both axes and centered (see `cropOrigin`).
    public var drawSize: PixelSize
    /// Top-left offset (in `drawSize` pixel space) of the crop window. (0,0) unless `.fill`.
    public var cropOriginX: Int
    public var cropOriginY: Int
    /// True when the output has the same pixel size as the source and no crop
    /// (e.g. shrink-only refused to enlarge). The file is still re-encoded.
    public var isIdentity: Bool
    /// True when uniform scaling is enough (fit, or identity): ImageIO's fast
    /// thumbnail path can be used. False for fill (crop) and stretch.
    public var isUniformScale: Bool
}

public enum ResizeError: Error, Equatable, CustomStringConvertible {
    case invalidSource(String)
    case invalidTarget(String)
    case tooLarge(String)

    public var description: String {
        switch self {
        case .invalidSource(let s), .invalidTarget(let s), .tooLarge(let s): return s
        }
    }
}

public struct ResizeRequest: Equatable, Sendable {
    public var width: Double
    public var height: Double
    public var unit: ResizeUnit
    public var fit: ResizeFit
    public var shrinkOnly: Bool
    /// Swap the requested W/H when the source's orientation (portrait vs landscape)
    /// differs from the box's, so "1920×1080" also produces a 1080×1920 portrait.
    public var ignoreOrientation: Bool

    public init(width: Double, height: Double, unit: ResizeUnit = .pixels, fit: ResizeFit = .fit,
                shrinkOnly: Bool = false, ignoreOrientation: Bool = true) {
        self.width = width
        self.height = height
        self.unit = unit
        self.fit = fit
        self.shrinkOnly = shrinkOnly
        self.ignoreOrientation = ignoreOrientation
    }
}

public enum ResizeMath {
    /// Largest edge accepted for the requested or produced image.
    public static let maxDimension = 32_768
    /// Largest canvas we will allocate (~1.6 GB at 4 bytes/pixel would be too much;
    /// 250 MP RGBA is ~1 GB, the practical ceiling for a desktop tool).
    public static let maxPixels = 250_000_000
    /// Largest percent accepted (10×).
    public static let maxPercent = 1000.0

    /// Computes the output plan for a `source` image of the given pixel size.
    public static func plan(source: PixelSize, request r: ResizeRequest) throws -> ResizePlan {
        guard source.width > 0, source.height > 0 else {
            throw ResizeError.invalidSource("Image has no pixels (\(source)).")
        }
        let sw = Double(source.width), sh = Double(source.height)

        // 1. Resolve the requested box in pixels. 0 on an axis = auto.
        var bw: Double, bh: Double
        switch r.unit {
        case .percent:
            guard r.width.isFinite, r.height.isFinite, r.width >= 0, r.height >= 0 else {
                throw ResizeError.invalidTarget("Percent must be a positive number.")
            }
            guard r.width > 0 || r.height > 0 else { throw ResizeError.invalidTarget("Enter a width or height percent.") }
            guard r.width <= maxPercent, r.height <= maxPercent else {
                throw ResizeError.invalidTarget("Percent must be \(Int(maxPercent)) or less.")
            }
            // A single percent applies to both axes.
            let pw = r.width > 0 ? r.width : r.height
            let ph = r.height > 0 ? r.height : r.width
            bw = sw * pw / 100
            bh = sh * ph / 100
        case .pixels:
            guard r.width.isFinite, r.height.isFinite, r.width >= 0, r.height >= 0 else {
                throw ResizeError.invalidTarget("Width and height must be positive numbers.")
            }
            guard r.width > 0 || r.height > 0 else { throw ResizeError.invalidTarget("Enter a width or a height.") }
            guard r.width <= Double(maxDimension), r.height <= Double(maxDimension) else {
                throw ResizeError.invalidTarget("Width and height must be \(maxDimension) px or less.")
            }
            bw = r.width
            bh = r.height
            if r.ignoreOrientation, bw > 0, bh > 0 {
                let sourcePortrait = sh > sw
                let boxPortrait = bh > bw
                if sw != sh, bw != bh, sourcePortrait != boxPortrait { swap(&bw, &bh) }
            }
        }

        // 2. Map onto the box.
        let fit: ResizeFit = (bw == 0 || bh == 0) ? .fit : r.fit  // one auto axis => aspect is preserved
        var plan: ResizePlan
        switch fit {
        case .fit:
            let scale = uniformScale(sw: sw, sh: sh, bw: bw, bh: bh, cover: false)
            if r.shrinkOnly, scale > 1 { return identity(source) }
            let out = PixelSize(width: roundDim(sw * scale), height: roundDim(sh * scale))
            plan = ResizePlan(output: out, drawSize: out, cropOriginX: 0, cropOriginY: 0,
                              isIdentity: out == source, isUniformScale: true)
        case .fill:
            let scale = uniformScale(sw: sw, sh: sh, bw: bw, bh: bh, cover: true)
            if r.shrinkOnly, scale > 1 { return identity(source) }
            let out = PixelSize(width: roundDim(bw), height: roundDim(bh))
            // Never let rounding make the drawn image smaller than the canvas.
            let draw = PixelSize(width: max(out.width, roundDim(sw * scale)), height: max(out.height, roundDim(sh * scale)))
            plan = ResizePlan(output: out, drawSize: draw,
                              cropOriginX: (draw.width - out.width) / 2, cropOriginY: (draw.height - out.height) / 2,
                              isIdentity: out == source && draw == source, isUniformScale: false)
        case .stretch:
            if r.shrinkOnly, bw > sw || bh > sh { return identity(source) }
            let out = PixelSize(width: roundDim(bw), height: roundDim(bh))
            plan = ResizePlan(output: out, drawSize: out, cropOriginX: 0, cropOriginY: 0,
                              isIdentity: out == source, isUniformScale: out == source)
        }

        guard plan.drawSize.width <= maxDimension, plan.drawSize.height <= maxDimension else {
            throw ResizeError.tooLarge("Result \(plan.drawSize) exceeds \(maxDimension) px per side.")
        }
        guard plan.drawSize.width * plan.drawSize.height <= maxPixels else {
            throw ResizeError.tooLarge("Result \(plan.drawSize) exceeds \(maxPixels / 1_000_000) megapixels.")
        }
        return plan
    }

    private static func identity(_ s: PixelSize) -> ResizePlan {
        ResizePlan(output: s, drawSize: s, cropOriginX: 0, cropOriginY: 0, isIdentity: true, isUniformScale: true)
    }

    /// Scale factor; an axis of 0 is "auto" and ignored.
    private static func uniformScale(sw: Double, sh: Double, bw: Double, bh: Double, cover: Bool) -> Double {
        if bw == 0 { return bh / sh }
        if bh == 0 { return bw / sw }
        return cover ? max(bw / sw, bh / sh) : min(bw / sw, bh / sh)
    }

    /// Rounds half away from zero, never below 1 px, saturating instead of trapping.
    static func roundDim(_ v: Double) -> Int {
        guard v.isFinite else { return Int.max / 4 }
        let r = v.rounded(.toNearestOrAwayFromZero)
        if r >= Double(Int.max / 4) { return Int.max / 4 }
        return max(1, Int(r))
    }

    // MARK: Filenames

    /// Default output name template: "%1 (%2)" → "photo (Small)".
    public static let defaultTemplate = "%1 (%2)"
    /// Max filename length in UTF-8 bytes (APFS/HFS+ limit).
    public static let maxFilenameBytes = 255
    /// Bytes reserved for a collision suffix such as " 12345".
    static let suffixReserve = 8

    /// Expands `%1` (original base name), `%2` (preset name), `%3` (width), `%4` (height)
    /// and `%%` (a literal percent). Unknown `%x` sequences are kept literally.
    public static func renderTemplate(_ template: String, originalName: String, presetName: String,
                                      width: Int, height: Int) -> String {
        var out = ""
        var it = template.makeIterator()
        while let ch = it.next() {
            guard ch == "%" else { out.append(ch); continue }
            guard let next = it.next() else { out.append("%"); break }
            switch next {
            case "1": out += originalName
            case "2": out += presetName
            case "3": out += String(width)
            case "4": out += String(height)
            case "%": out.append("%")
            default: out.append("%"); out.append(next)
            }
        }
        return out
    }

    /// Makes a string safe as a macOS file base name: "/" and ":" become "-",
    /// control characters (incl. NUL) are removed, surrounding whitespace is
    /// trimmed, leading dots are removed (no hidden files), and the result is
    /// capped so `base + "." + ext + collision suffix` fits in 255 UTF-8 bytes.
    /// Falls back to `fallback` (then "image") when nothing usable remains.
    public static func sanitizeBaseName(_ raw: String, fileExtension ext: String, fallback: String = "image") -> String {
        func clean(_ s: String) -> String {
            var t = String(String.UnicodeScalarView(s.unicodeScalars.compactMap { u -> Unicode.Scalar? in
                if u == "/" || u == ":" { return "-" }
                if u.properties.generalCategory == .control { return nil }
                return u
            }))
            t = t.trimmingCharacters(in: .whitespacesAndNewlines)
            while t.hasPrefix(".") { t.removeFirst() }
            return t.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        var base = clean(raw)
        if base.isEmpty { base = clean(fallback) }
        if base.isEmpty { base = "image" }
        let extBytes = ext.isEmpty ? 0 : ext.utf8.count + 1
        let budget = max(1, maxFilenameBytes - extBytes - suffixReserve)
        return truncateUTF8(base, maxBytes: budget)
    }

    /// Truncates on a Character boundary so the UTF-8 length is <= maxBytes.
    public static func truncateUTF8(_ s: String, maxBytes: Int) -> String {
        guard s.utf8.count > maxBytes else { return s }
        var out = ""
        var used = 0
        for ch in s {
            let n = String(ch).utf8.count
            if used + n > maxBytes { break }
            out.append(ch)
            used += n
        }
        return out.trimmingCharacters(in: .whitespaces)
    }

    /// Returns `base.ext`, or `base 2.ext`, `base 3.ext`, … — the first name not in
    /// `existing`. Comparison is case- and normalization-insensitive because the
    /// default APFS volume is. `existing` should contain the directory's current
    /// names plus names already chosen in this batch.
    public static func uniqueFilename(base: String, fileExtension ext: String, existing: Set<String>) -> String {
        let taken = Set(existing.map(foldName))
        func make(_ b: String) -> String { ext.isEmpty ? b : "\(b).\(ext)" }
        let first = make(base)
        if !taken.contains(foldName(first)) { return first }
        for n in 2...99_999 {
            let candidate = make("\(base) \(n)")
            if !taken.contains(foldName(candidate)) { return candidate }
        }
        return make("\(base) \(UUID().uuidString.prefix(8))")
    }

    /// Case- and Unicode-normalization-insensitive key, matching APFS defaults.
    public static func foldName(_ s: String) -> String {
        s.precomposedStringWithCanonicalMapping.lowercased()
    }
}
