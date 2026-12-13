import AppKit
import Carbon.HIToolbox
import ImageIO
import SwiftUI
import UniformTypeIdentifiers
import Vision

/// OCR anything on screen (or in an image file) to the clipboard, like
/// PowerToys Text Extractor. Region selection uses the system `screencapture -i`
/// UI; recognition uses Vision on-device (no network).
@MainActor
final class TextExtractorModule: ObservableObject, PowerModule {
    let id = "textExtractor"
    let name = "Text Extractor"
    let symbol = "text.viewfinder"
    let summary = "Select any part of the screen and copy the text in it, recognised on-device with Vision."
    let category = ModuleCategory.input
    var permissions: [PermissionKind] { [.screenRecording] }

    nonisolated static let automaticLanguage = "Automatic"
    static let historyLimit = 10

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_T, [.control, .option])
        /// "Automatic" or a Vision language code such as "en-US".
        var language: String = TextExtractorModule.automaticLanguage
        var keepLineBreaks = true
        var showHUD = true
    }

    struct HistoryItem: Identifiable {
        let id = UUID()
        let text: String
        let date: Date
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "textExtractor.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
        }
    }
    /// In memory only — recognised text can be sensitive, so it is never written to disk.
    @Published private(set) var history: [HistoryItem] = []
    @Published private(set) var busy = false
    @Published private(set) var lastError: String?

    private var active = false
    private var captureProcess: Process?
    private var captureFile: URL?

    init() {
        config = SettingsStore.load(Config.self, key: "textExtractor.config") ?? Config()
    }

    func start() { active = true; registerHotkey() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        if let p = captureProcess, p.isRunning { p.terminate() }
        captureProcess = nil
        if let f = captureFile { try? FileManager.default.removeItem(at: f) }
        captureFile = nil
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.captureRegion() }
    }

    var quickActions: [QuickAction] {
        [
            QuickAction(title: "Extract Text from Screen", symbol: symbol) { [weak self] in self?.captureRegion() },
            QuickAction(title: "Extract Text from Image File…", symbol: "photo") { [weak self] in self?.extractFromFile() },
        ]
    }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Extract text from a screen region", hotkey: config.hotkey)] }

    func makeSettingsView() -> AnyView { AnyView(TextExtractorSettingsView(module: self)) }

    // MARK: - Capture

    func captureRegion() {
        guard captureProcess == nil, !busy else { return }
        guard PermissionKind.screenRecording.isGranted else {
            fail("Screen Recording permission is required", log: "screen recording not granted")
            PermissionKind.screenRecording.request()
            return
        }
        let file = URL(fileURLWithPath: NSTemporaryDirectory()).appendingPathComponent("\(UUID().uuidString).png")
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/sbin/screencapture")
        // -i interactive region/window selection, -x no sound, -o no window shadow.
        p.arguments = ["-i", "-x", "-o", file.path]
        p.standardOutput = FileHandle.nullDevice
        p.standardError = FileHandle.nullDevice
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.async { MainActor.assumeIsolated { self?.captureFinished(file) } }
        }
        do {
            try p.run()
            captureProcess = p
            captureFile = file
        } catch {
            fail("Couldn’t start the screen capture", log: "screencapture failed to launch: \(error.localizedDescription)")
        }
    }

    private func captureFinished(_ file: URL) {
        captureProcess = nil
        captureFile = nil
        // Esc in the capture UI leaves no file: that's a cancel, not an error.
        guard FileManager.default.fileExists(atPath: file.path) else { return }
        guard active else { try? FileManager.default.removeItem(at: file); return }
        recognize(file, deleteAfter: true)
    }

    func extractFromFile() {
        guard !busy else { return }
        NSApp.activate()
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.image]
        panel.allowsMultipleSelection = false
        panel.canChooseDirectories = false
        panel.message = "Choose an image to extract text from"
        panel.prompt = "Extract Text"
        guard panel.runModal() == .OK, let url = panel.url else { return }
        recognize(url, deleteAfter: false)
    }

    // MARK: - OCR

    private func recognize(_ file: URL, deleteAfter: Bool) {
        busy = true
        lastError = nil
        recognitionID &+= 1
        let id = recognitionID
        let cfg = config
        // Vision's synchronous perform() must run on a GCD queue, not a Swift
        // concurrency task: on macOS 26+ its text recognizer waits on work that
        // needs the cooperative thread pool, so calling it from Task.detached
        // blocks forever (reproduced; the same call on GCD finishes in ~1 s).
        DispatchQueue.global(qos: .userInitiated).async {
            let result: Result<String, OCRError>
            do {
                defer { if deleteAfter { try? FileManager.default.removeItem(at: file) } }
                result = .success(try TextExtractorModule.ocr(file, language: cfg.language, keepLineBreaks: cfg.keepLineBreaks))
            } catch let e as OCRError {
                result = .failure(e)
            } catch {
                result = .failure(.vision(error.localizedDescription))
            }
            DispatchQueue.main.async { MainActor.assumeIsolated { self.deliver(result, id: id) } }
        }
        // Watchdog: never leave the extractor stuck "busy" if Vision stalls.
        DispatchQueue.main.asyncAfter(deadline: .now() + Self.recognitionTimeout) { [weak self] in
            MainActor.assumeIsolated { self?.deliver(.failure(.timedOut), id: id) }
        }
    }

    /// Generous: a full-screen Retina capture recognises in a few seconds.
    static let recognitionTimeout: TimeInterval = 45
    /// Identifies the in-flight recognition so a late result (or the watchdog)
    /// for an older run is ignored.
    private var recognitionID = 0
    private var deliveredID = 0

    private func deliver(_ result: Result<String, OCRError>, id: Int) {
        // First of {result, watchdog} for the current run wins; the rest are dropped.
        guard id == recognitionID, id != deliveredID else { return }
        deliveredID = id
        busy = false
        switch result {
        case .failure(let e):
            fail(e.userMessage, log: "ocr failed: \(e.logMessage)")
        case .success(let text):
            guard !text.isEmpty else {
                if config.showHUD { HUD.show("No text found", symbol: "text.viewfinder") }
                return
            }
            Clipboard.copy(text)
            history.insert(HistoryItem(text: text, date: Date()), at: 0)
            if history.count > Self.historyLimit { history = Array(history.prefix(Self.historyLimit)) }
            // Only the length is reported — the text itself is never logged.
            Log.info("text extractor: copied \(text.count) characters")
            if config.showHUD { HUD.show("Copied \(text.count) characters", symbol: "text.viewfinder") }
        }
    }

    private func fail(_ message: String, log: String) {
        lastError = message
        Log.error("text extractor: \(log)")
        HUD.show(message, symbol: "exclamationmark.triangle.fill", duration: 2.2)
    }

    func copy(_ item: HistoryItem) {
        Clipboard.copy(item.text)
        HUD.show("Copied \(item.text.count) characters", symbol: "doc.on.doc")
    }

    func clearHistory() { history = [] }

    enum OCRError: Error {
        case unreadableImage
        case tooLarge
        case vision(String)
        case timedOut

        var userMessage: String {
            switch self {
            case .unreadableImage: return "That image couldn’t be read"
            case .tooLarge: return "That file is larger than 200 MB"
            case .vision: return "Text recognition failed"
            case .timedOut: return "Text recognition took too long"
            }
        }
        var logMessage: String {
            switch self {
            case .unreadableImage: return "unreadable image"
            case .tooLarge: return "image file too large"
            case .vision(let s): return s
            case .timedOut: return "recognition timed out"
            }
        }
    }

    /// Largest file and image accepted for OCR. Bigger images are downscaled (longest
    /// side ≤ `maxOCRDimension`) through ImageIO's thumbnail path, which decodes at the
    /// reduced size, so a huge image can't exhaust memory.
    nonisolated static let maxOCRFileBytes = 200 * 1024 * 1024
    nonisolated static let maxOCRPixels = 64_000_000
    nonisolated static let maxOCRDimension = 8192

    nonisolated static func loadBoundedImage(_ file: URL) throws -> CGImage {
        if let size = (try? file.resourceValues(forKeys: [.fileSizeKey]))?.fileSize, size > maxOCRFileBytes {
            throw OCRError.tooLarge
        }
        guard let src = CGImageSourceCreateWithURL(file as CFURL, [kCGImageSourceShouldCache: false] as CFDictionary) else {
            throw OCRError.unreadableImage
        }
        let props = CGImageSourceCopyPropertiesAtIndex(src, 0, nil) as? [CFString: Any]
        let w = (props?[kCGImagePropertyPixelWidth] as? Int) ?? 0
        let h = (props?[kCGImagePropertyPixelHeight] as? Int) ?? 0
        if w > 0, h > 0, w * h <= maxOCRPixels, max(w, h) <= maxOCRDimension {
            guard let image = CGImageSourceCreateImageAtIndex(src, 0, nil) else { throw OCRError.unreadableImage }
            return image
        }
        let opts: [CFString: Any] = [
            kCGImageSourceCreateThumbnailFromImageAlways: true,
            kCGImageSourceCreateThumbnailWithTransform: true,
            kCGImageSourceThumbnailMaxPixelSize: maxOCRDimension,
        ]
        guard let thumb = CGImageSourceCreateThumbnailAtIndex(src, 0, opts as CFDictionary) else { throw OCRError.unreadableImage }
        return thumb
    }

    nonisolated static func ocr(_ file: URL, language: String, keepLineBreaks: Bool) throws -> String {
        let image = try loadBoundedImage(file)
        let request = VNRecognizeTextRequest()
        request.recognitionLevel = .accurate
        request.usesLanguageCorrection = true
        if language == automaticLanguage {
            request.automaticallyDetectsLanguage = true
        } else {
            request.recognitionLanguages = [language]
        }
        try VNImageRequestHandler(cgImage: image, options: [:]).perform([request])
        let pieces: [(CGRect, String)] = (request.results ?? []).compactMap { obs in
            guard let s = obs.topCandidates(1).first?.string, !s.isEmpty else { return nil }
            return (obs.boundingBox, s)
        }
        let lines = groupIntoLines(pieces)
        return lines.joined(separator: keepLineBreaks ? "\n" : " ")
    }

    /// Orders observations top-to-bottom, then left-to-right. Vision boxes are
    /// normalised with a bottom-left origin, so "top" is the largest midY. Boxes
    /// whose vertical centres are within half a line height share a line.
    nonisolated static func groupIntoLines(_ pieces: [(CGRect, String)]) -> [String] {
        let sorted = pieces.sorted { $0.0.midY > $1.0.midY }
        var lines: [[(CGRect, String)]] = []
        for p in sorted {
            if var last = lines.last, let ref = last.first {
                let tolerance = min(ref.0.height, p.0.height) / 2
                if abs(ref.0.midY - p.0.midY) <= tolerance {
                    last.append(p)
                    lines[lines.count - 1] = last
                    continue
                }
            }
            lines.append([p])
        }
        return lines.map { $0.sorted { $0.0.minX < $1.0.minX }.map(\.1).joined(separator: " ") }
    }

    /// Languages offered in settings. Vision's list depends on the OS version.
    static func supportedLanguages() -> [String] {
        let req = VNRecognizeTextRequest()
        req.recognitionLevel = .accurate
        return (try? req.supportedRecognitionLanguages()) ?? ["en-US"]
    }
}

private struct TextExtractorSettingsView: View {
    @ObservedObject var module: TextExtractorModule
    @State private var languages: [String] = []

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Activation") {
                SettingRow(label: "Shortcut", detail: "Drag to select a region (Space toggles window selection, Esc cancels).") {
                    HotkeyRecorder(hotkey: $module.config.hotkey)
                }
                HStack {
                    Button { module.captureRegion() } label: { Label("Extract from Screen", systemImage: "text.viewfinder") }
                    Button { module.extractFromFile() } label: { Label("Extract from Image File…", systemImage: "photo") }
                    if module.busy { ProgressView().controlSize(.small) }
                }
                .disabled(module.busy)
                if let err = module.lastError {
                    Label(err, systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange)
                }
            }
            SettingsSection(title: "Recognition", footer: "Recognition runs on this Mac with Apple Vision. Nothing is uploaded.") {
                SettingRow(label: "Language", detail: "Automatic detects the language of the text.") {
                    Picker("", selection: $module.config.language) {
                        Text(TextExtractorModule.automaticLanguage).tag(TextExtractorModule.automaticLanguage)
                        ForEach(languages, id: \.self) { code in
                            Text(Locale.current.localizedString(forIdentifier: code).map { "\($0) (\(code))" } ?? code).tag(code)
                        }
                    }.labelsHidden().frame(width: 220)
                }
                SettingRow(label: "Keep line breaks", detail: "Off joins all lines into one paragraph.") {
                    Toggle("", isOn: $module.config.keepLineBreaks).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Show confirmation") {
                    Toggle("", isOn: $module.config.showHUD).labelsHidden().toggleStyle(.switch)
                }
            }
            SettingsSection(title: "Recent extractions", footer: "The last \(TextExtractorModule.historyLimit) results are kept in memory only and cleared when PowerMac quits.") {
                if module.history.isEmpty {
                    Text("Nothing extracted yet.").foregroundStyle(.secondary)
                } else {
                    ForEach(module.history) { item in
                        HStack(alignment: .top) {
                            VStack(alignment: .leading, spacing: 2) {
                                Text(item.text).lineLimit(2).truncationMode(.tail)
                                Text("\(item.text.count) characters · \(item.date.formatted(date: .omitted, time: .shortened))")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button { module.copy(item) } label: { Image(systemName: "doc.on.doc") }
                                .buttonStyle(.borderless).help("Copy")
                        }
                    }
                    HStack {
                        Spacer()
                        Button("Clear history", role: .destructive) { module.clearHistory() }
                    }
                }
            }
        }
        .onAppear {
            if languages.isEmpty { languages = TextExtractorModule.supportedLanguages() }
            if module.config.language != TextExtractorModule.automaticLanguage, !languages.contains(module.config.language) {
                languages.append(module.config.language)
            }
        }
    }
}
