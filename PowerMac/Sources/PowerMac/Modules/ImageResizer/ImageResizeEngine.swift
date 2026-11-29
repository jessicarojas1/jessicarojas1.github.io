import CoreGraphics
import Foundation
import ImageIO
import PowerMacCore
import UniformTypeIdentifiers

/// Everything one batch needs, captured as a value so the worker never touches
/// main-actor state.
struct ResizeJobSettings: Sendable {
    var request: ResizeRequest
    var presetName: String
    var format: ResizeOutputFormat
    var quality: Double
    var stripMetadata: Bool
    var template: String
    var replaceOriginals: Bool
}

struct ResizeFileOutcome: Identifiable, Sendable {
    let id = UUID()
    let source: URL
    let output: URL?
    let message: String
    let ok: Bool
}

enum ImageResizeFailure: Error, CustomStringConvertible {
    case unreadable
    case noImage
    case render
    case encoderUnavailable(String)
    case writeFailed
    case plan(ResizeError)
    case io(String)

    var description: String {
        switch self {
        case .unreadable: return "Not a readable image."
        case .noImage: return "The file contains no image."
        case .render: return "Could not render the resized image."
        case .encoderUnavailable(let t): return "macOS cannot write \(t) images."
        case .writeFailed: return "Encoding the image failed."
        case .plan(let e): return e.description
        case .io(let s): return s
        }
    }
}

/// ImageIO-based resizer. Runs on a background task; holds no shared mutable state
/// except the per-batch directory name cache, which is confined to one worker.
final class ImageResizeEngine {
    private let settings: ResizeJobSettings
    private let fm = FileManager()
    /// Names present (or already claimed by this batch) per output directory.
    private var namesByDirectory: [String: Set<String>] = [:]

    init(settings: ResizeJobSettings) { self.settings = settings }

    func process(_ url: URL) -> ResizeFileOutcome {
        do {
            let (out, note) = try resizeOne(url)
            let msg = note.map { "Saved \(out.lastPathComponent) — \($0)" } ?? "Saved \(out.lastPathComponent)"
            return ResizeFileOutcome(source: url, output: out, message: msg, ok: true)
        } catch let e as ImageResizeFailure {
            return ResizeFileOutcome(source: url, output: nil, message: e.description, ok: false)
        } catch {
            return ResizeFileOutcome(source: url, output: nil, message: error.localizedDescription, ok: false)
        }
    }

    private func resizeOne(_ url: URL) throws -> (URL, String?) {
        guard let src = CGImageSourceCreateWithURL(url as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary),
              let srcType = CGImageSourceGetType(src) as String? else { throw ImageResizeFailure.unreadable }
        guard CGImageSourceGetCount(src) > 0,
              let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any],
              let pw = (props[kCGImagePropertyPixelWidth] as? NSNumber)?.intValue,
              let ph = (props[kCGImagePropertyPixelHeight] as? NSNumber)?.intValue else { throw ImageResizeFailure.noImage }
        let orientation = (props[kCGImagePropertyOrientation] as? NSNumber)?.intValue ?? 1
        // EXIF orientations 5–8 rotate by 90°, so the displayed size is transposed.
        let oriented = (5...8).contains(orientation) ? PixelSize(width: ph, height: pw) : PixelSize(width: pw, height: ph)

        let plan: ResizePlan
        do { plan = try ResizeMath.plan(source: oriented, request: settings.request) }
        catch let e as ResizeError { throw ImageResizeFailure.plan(e) }

        // Choose the encoder.
        var note: String?
        let originalExt = url.pathExtension
        var outType: String
        var outExt: String
        switch settings.format {
        case .same:
            outType = srcType
            outExt = settings.format.fileExtension(original: originalExt)
        case .png: outType = UTType.png.identifier; outExt = "png"
        case .jpeg: outType = UTType.jpeg.identifier; outExt = "jpg"
        case .heic: outType = UTType.heic.identifier; outExt = "heic"
        case .tiff: outType = UTType.tiff.identifier; outExt = "tiff"
        }
        let writable = (CGImageDestinationCopyTypeIdentifiers() as? [String]) ?? []
        if !writable.contains(outType) {
            if settings.format == .same {
                // e.g. RAW or WebP: ImageIO reads but cannot write them. Say so in the result.
                outType = UTType.png.identifier
                outExt = "png"
                note = "original format can't be written, saved as PNG"
            } else {
                throw ImageResizeFailure.encoderUnavailable(settings.format.label)
            }
        }

        let opaqueTarget = outType == UTType.jpeg.identifier
        let image = try render(src, plan: plan, oriented: oriented, flattenAlpha: opaqueTarget)

        // Encode into a temporary file on the destination volume, then move into place.
        let dir = url.deletingLastPathComponent()
        let tempDir: URL
        do {
            tempDir = try fm.url(for: .itemReplacementDirectory, in: .userDomainMask, appropriateFor: dir, create: true)
        } catch {
            throw ImageResizeFailure.io("Cannot create a temporary folder: \(error.localizedDescription)")
        }
        defer { try? fm.removeItem(at: tempDir) }
        let temp = tempDir.appendingPathComponent(UUID().uuidString).appendingPathExtension(outExt)
        try encode(image, to: temp, type: outType, sourceProps: props)

        if settings.replaceOriginals {
            return (try replaceOriginal(url, with: temp, outExt: outExt), note)
        }
        let originalBase = url.deletingPathExtension().lastPathComponent
        let rendered = ResizeMath.renderTemplate(settings.template, originalName: originalBase, presetName: settings.presetName,
                                                 width: plan.output.width, height: plan.output.height)
        let base = ResizeMath.sanitizeBaseName(rendered, fileExtension: outExt, fallback: originalBase)
        return (try moveIntoPlace(temp, directory: dir, base: base, ext: outExt), note)
    }

    // MARK: Rendering

    private func render(_ src: CGImageSource, plan: ResizePlan, oriented: PixelSize, flattenAlpha: Bool) throws -> CGImage {
        let out = plan.output
        let canDownsample = plan.isUniformScale && out.width <= oriented.width && out.height <= oriented.height
        let thumbMax = canDownsample ? max(out.width, out.height) : max(oriented.width, oriented.height)
        // With-transform applies the EXIF orientation; the result is upright pixels.
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceShouldCacheImmediately: true,
            kCGImageSourceThumbnailMaxPixelSize: thumbMax,
        ]
        guard let base = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { throw ImageResizeFailure.render }
        let hasAlpha: Bool = {
            switch base.alphaInfo {
            case .none, .noneSkipFirst, .noneSkipLast: return false
            default: return true
            }
        }()
        if canDownsample, base.width == out.width, base.height == out.height, !(flattenAlpha && hasAlpha) {
            return base
        }
        // CGContext path: exact size, fill/crop, stretch, enlargement, or alpha flattening.
        let space = base.colorSpace.flatMap { $0.supportsOutput ? $0 : nil } ?? CGColorSpace(name: CGColorSpace.sRGB)!
        guard let ctx = CGContext(data: nil, width: out.width, height: out.height, bitsPerComponent: 8, bytesPerRow: 0,
                                  space: space, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else {
            throw ImageResizeFailure.render
        }
        ctx.interpolationQuality = .high
        if flattenAlpha && hasAlpha {
            ctx.setFillColor(CGColor(gray: 1, alpha: 1))
            ctx.fill(CGRect(x: 0, y: 0, width: out.width, height: out.height))
        }
        // CG's origin is bottom-left; the crop origin is measured from the top.
        let bottomMargin = plan.drawSize.height - out.height - plan.cropOriginY
        let rect = CGRect(x: -plan.cropOriginX, y: -bottomMargin, width: plan.drawSize.width, height: plan.drawSize.height)
        ctx.draw(base, in: rect)
        guard let img = ctx.makeImage() else { throw ImageResizeFailure.render }
        return img
    }

    private func encode(_ image: CGImage, to url: URL, type: String, sourceProps: [CFString: Any]) throws {
        guard let dest = CGImageDestinationCreateWithURL(url as CFURL, type as CFString, 1, nil) else {
            throw ImageResizeFailure.encoderUnavailable(type)
        }
        var props: [CFString: Any] = [:]
        if !settings.stripMetadata {
            // Keep EXIF/IPTC/GPS/TIFF dictionaries, but the pixels are now upright and resized.
            for key in [kCGImagePropertyExifDictionary, kCGImagePropertyIPTCDictionary, kCGImagePropertyGPSDictionary,
                        kCGImagePropertyTIFFDictionary, kCGImagePropertyPNGDictionary] {
                if let v = sourceProps[key] { props[key] = v }
            }
            if var exif = props[kCGImagePropertyExifDictionary] as? [CFString: Any] {
                exif[kCGImagePropertyExifPixelXDimension] = image.width
                exif[kCGImagePropertyExifPixelYDimension] = image.height
                props[kCGImagePropertyExifDictionary] = exif
            }
            if var tiff = props[kCGImagePropertyTIFFDictionary] as? [CFString: Any] {
                tiff[kCGImagePropertyTIFFOrientation] = 1
                props[kCGImagePropertyTIFFDictionary] = tiff
            }
        }
        props[kCGImagePropertyOrientation] = 1
        if type == UTType.jpeg.identifier || type == UTType.heic.identifier {
            props[kCGImageDestinationLossyCompressionQuality] = min(max(settings.quality, 0.05), 1.0)
        }
        CGImageDestinationAddImage(dest, image, props as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { throw ImageResizeFailure.writeFailed }
    }

    // MARK: Placement

    private func existingNames(in dir: URL) -> Set<String> {
        if let cached = namesByDirectory[dir.path] { return cached }
        let names = Set((try? fm.contentsOfDirectory(atPath: dir.path)) ?? [])
        namesByDirectory[dir.path] = names
        return names
    }

    /// Never overwrites: `moveItem` fails if the destination exists, in which case
    /// the listing is refreshed and the next free suffix is tried.
    private func moveIntoPlace(_ temp: URL, directory dir: URL, base: String, ext: String) throws -> URL {
        var lastError: Error?
        for attempt in 0..<5 {
            if attempt > 0 { namesByDirectory[dir.path] = nil }
            let name = ResizeMath.uniqueFilename(base: base, fileExtension: ext, existing: existingNames(in: dir))
            let dest = dir.appendingPathComponent(name)
            do {
                try fm.moveItem(at: temp, to: dest)
                namesByDirectory[dir.path, default: []].insert(name)
                return dest
            } catch CocoaError.fileWriteFileExists {
                lastError = CocoaError(.fileWriteFileExists)
                continue
            } catch {
                throw ImageResizeFailure.io("Could not save into \(dir.lastPathComponent): \(error.localizedDescription)")
            }
        }
        throw ImageResizeFailure.io("Could not find a free file name (\(lastError?.localizedDescription ?? "unknown")).")
    }

    /// Same extension: atomic `replaceItemAt`. Different extension (format change):
    /// write the new file next to it, then move the original to the Trash so it is recoverable.
    private func replaceOriginal(_ original: URL, with temp: URL, outExt: String) throws -> URL {
        if outExt.lowercased() == original.pathExtension.lowercased() {
            do {
                let result = try fm.replaceItemAt(original, withItemAt: temp, backupItemName: nil, options: [])
                return result ?? original
            } catch {
                throw ImageResizeFailure.io("Could not replace the original: \(error.localizedDescription)")
            }
        }
        let dir = original.deletingLastPathComponent()
        let base = original.deletingPathExtension().lastPathComponent
        let dest = try moveIntoPlace(temp, directory: dir, base: base, ext: outExt)
        do {
            try fm.trashItem(at: original, resultingItemURL: nil)
        } catch {
            // The new file exists; the original is untouched. Report rather than hide it.
            throw ImageResizeFailure.io("Saved \(dest.lastPathComponent) but could not move the original to the Trash: \(error.localizedDescription)")
        }
        return dest
    }
}
