import AppKit
import ImageIO
import PowerMacCore
import SwiftUI
import UniformTypeIdentifiers

/// Persisted, live-applied branding: display name, logo, accent color.
/// Stored locally in UserDefaults (PowerMac has no backend).
@MainActor
final class BrandingStore: ObservableObject {
    static let shared = BrandingStore()

    struct Stored: Codable { var displayName: String; var logoURL: String; var accentHex: String }

    @Published private(set) var displayName = BrandingRules.defaultDisplayName
    @Published private(set) var logoURL = ""
    @Published private(set) var accentHex = BrandingRules.defaultAccentHex
    /// Decoded logo, nil when unset or when loading failed (UI then shows the default mark).
    @Published private(set) var logoImage: NSImage?
    @Published private(set) var logoError: String?

    private var loadTask: Task<Void, Never>?

    var accentColor: Color { Color(nsColor: accentNSColor) }
    var accentNSColor: NSColor {
        let c = RGBAColor(hex: accentHex) ?? RGBAColor(hex: BrandingRules.defaultAccentHex)!
        return NSColor(srgbRed: c.r, green: c.g, blue: c.b, alpha: 1)
    }

    private init() {
        if let s = SettingsStore.load(Stored.self, key: "branding") {
            displayName = BrandingRules.sanitizeDisplayName(s.displayName)
            accentHex = BrandingRules.sanitizeAccentHex(s.accentHex)
            logoURL = BrandingRules.sanitizeLogoURL(s.logoURL) ?? ""
        }
        reloadLogo()
    }

    func setDisplayName(_ s: String) { displayName = BrandingRules.sanitizeDisplayName(s); persist() }
    func setAccentHex(_ s: String) { accentHex = BrandingRules.sanitizeAccentHex(s); persist() }

    /// Returns false (and leaves the current logo) if the URL is not allowed.
    @discardableResult
    func setLogoURL(_ s: String) -> Bool {
        if s.trimmingCharacters(in: .whitespaces).isEmpty { logoURL = ""; persist(); reloadLogo(); return true }
        guard let ok = BrandingRules.sanitizeLogoURL(s) else {
            logoError = "Only http(s):// or data:image/… URLs are allowed."
            return false
        }
        logoURL = ok
        persist()
        reloadLogo()
        return true
    }

    /// Lets the user pick an image file and stores it as a data: URL so it works offline.
    func uploadLogo() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.png, .jpeg, .gif, .webP, .tiff, .bmp, .heic]
        panel.allowsMultipleSelection = false
        guard panel.runModal() == .OK, let url = panel.url else { return }
        do {
            let attrs = try FileManager.default.attributesOfItem(atPath: url.path)
            if let size = attrs[.size] as? Int, size > BrandingRules.maxLogoBytes {
                logoError = "Logo must be 2 MB or smaller."
                return
            }
            let data = try Data(contentsOf: url)
            guard NSImage(data: data) != nil else { logoError = "That file is not a readable image."; return }
            let mime = UTType(filenameExtension: url.pathExtension)?.preferredMIMEType ?? "image/png"
            guard let dataURL = BrandingRules.makeDataURL(mimeType: mime, data: data) else {
                logoError = "Unsupported image type."
                return
            }
            setLogoURL(dataURL)
        } catch {
            logoError = "Could not read file: \(error.localizedDescription)"
        }
    }

    func resetToDefaults() {
        displayName = BrandingRules.defaultDisplayName
        accentHex = BrandingRules.defaultAccentHex
        logoURL = ""
        persist()
        reloadLogo()
    }

    private func persist() {
        SettingsStore.save(Stored(displayName: displayName, logoURL: logoURL, accentHex: accentHex), key: "branding")
        NotificationCenter.default.post(name: .powerMacBrandingChanged, object: nil)
    }

    private func reloadLogo() {
        loadTask?.cancel()
        logoError = nil
        guard !logoURL.isEmpty else { logoImage = nil; return }
        if let data = BrandingRules.decodeDataURL(logoURL) {
            logoImage = NSImage(data: data)
            if logoImage == nil { logoError = "Stored logo could not be decoded; using default." }
            return
        }
        guard let url = URL(string: logoURL) else { logoImage = nil; return }
        logoImage = nil
        loadTask = Task { [weak self] in
            var req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 10)
            req.setValue("PowerMac", forHTTPHeaderField: "User-Agent")
            let session = SafeHTTP.makeSession(timeout: 15)
            defer { session.finishTasksAndInvalidate() }
            do {
                let (data, resp) = try await SafeHTTP.data(req, session: session, maxBytes: BrandingRules.maxLogoBytes * 2)
                if Task.isCancelled { return }
                let okStatus = resp.map { (200..<300).contains($0.statusCode) } ?? false
                guard okStatus, let img = Self.rasterImage(data) else {
                    self?.logoError = "Logo URL did not return a usable image; using default."
                    return
                }
                self?.logoImage = img
                NotificationCenter.default.post(name: .powerMacBrandingChanged, object: nil)
            } catch {
                if !Task.isCancelled { self?.logoError = "Logo download failed (\(error.localizedDescription)); using default." }
            }
        }
    }
}

extension BrandingStore {
    /// Decodes only raster image formats (PNG/JPEG/GIF/WebP/TIFF/BMP/HEIC) via ImageIO;
    /// NSImage(data:) would also accept PDF/EPS from the network.
    nonisolated static func rasterImage(_ data: Data) -> NSImage? {
        let allowed: Set<String> = ["public.png", "public.jpeg", "com.compuserve.gif", "org.webmproject.webp",
                                    "public.tiff", "com.microsoft.bmp", "public.heic"]
        guard let src = CGImageSourceCreateWithData(data as CFData, nil),
              let type = CGImageSourceGetType(src) as String?, allowed.contains(type),
              let cg = CGImageSourceCreateImageAtIndex(src, 0, nil) else { return nil }
        return NSImage(cgImage: cg, size: NSSize(width: cg.width, height: cg.height))
    }
}

extension Notification.Name {
    static let powerMacBrandingChanged = Notification.Name("PowerMacBrandingChanged")
}

/// The brand mark: custom logo when set and loadable, otherwise the default glyph.
struct BrandMark: View {
    @ObservedObject var branding = BrandingStore.shared
    var size: CGFloat = 28

    var body: some View {
        if let img = branding.logoImage {
            Image(nsImage: img).resizable().aspectRatio(contentMode: .fit)
                .frame(width: size, height: size)
                .clipShape(RoundedRectangle(cornerRadius: size * 0.2))
        } else {
            Image(systemName: "bolt.square.fill")
                .resizable().aspectRatio(contentMode: .fit)
                .foregroundStyle(branding.accentColor)
                .frame(width: size, height: size)
        }
    }
}
