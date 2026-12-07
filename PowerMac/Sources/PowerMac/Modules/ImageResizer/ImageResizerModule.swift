import AppKit
import PowerMacCore
import SwiftUI
import UniformTypeIdentifiers

/// Batch image resizer (PowerToys Image Resizer). Opens from the menu, the
/// settings page, or the Finder Services menu ("Resize with PowerMac").
@MainActor
final class ImageResizerModule: ObservableObject, PowerModule {
    let id = "imageResizer"
    let name = "Image Resizer"
    let symbol = "photo.on.rectangle.angled"
    let summary = "Resize, convert and re-encode batches of images from Finder or by drag and drop, with presets and safe file naming."
    let category = ModuleCategory.files

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = nil
        var presets: [ResizePreset] = ResizePreset.defaults
        /// nil = Custom size.
        var selectedPresetID: UUID? = ResizePreset.defaults.first?.id
        var customWidth: Double = 1024
        var customHeight: Double = 768
        var customUnit: ResizeUnit = .pixels
        var fit: ResizeFit = .fit
        var shrinkOnly = true
        var ignoreOrientation = true
        var format: ResizeOutputFormat = .same
        var quality: Double = 0.85
        var stripMetadata = false
        var template: String = ResizeMath.defaultTemplate
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "imageResizer.config")
            if oldValue.hotkey != config.hotkey { registerHotkey() }
        }
    }
    @Published private(set) var active = false
    let session = ImageResizerSession()
    private let toolWindow = ToolWindow()

    init() {
        var c = SettingsStore.load(Config.self, key: "imageResizer.config") ?? Config()
        if c.presets.isEmpty { c.presets = ResizePreset.defaults }
        if let sel = c.selectedPresetID, !c.presets.contains(where: { $0.id == sel }) { c.selectedPresetID = c.presets.first?.id }
        config = c
        session.module = self
    }

    func start() { active = true; registerHotkey() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: id)
        session.cancel()
        toolWindow.close()
    }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.open(with: []) }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "Resize Images…", symbol: symbol) { [weak self] in self?.open(with: []) }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Open Image Resizer", hotkey: config.hotkey)] }

    /// Opens the resizer window, adding `urls` (non-images are reported, not added).
    func open(with urls: [URL]) {
        guard active else {
            HUD.show("Turn on Image Resizer in PowerMac settings first", symbol: "exclamationmark.triangle.fill", duration: 2.4)
            Log.error("imageResizer: open requested while module is off")
            return
        }
        session.add(urls)
        toolWindow.show(title: "Image Resizer", size: NSSize(width: 760, height: 640), autosaveName: "PowerMacImageResizer") {
            ImageResizerWindowView(module: self, session: self.session)
        }
    }

    var window: NSWindow? { toolWindow.window }

    /// The request + preset name for the current selection.
    func currentRequest() -> (ResizeRequest, String) {
        let c = config
        if let sel = c.selectedPresetID, let p = c.presets.first(where: { $0.id == sel }) {
            return (ResizeRequest(width: p.width, height: p.height, unit: p.unit, fit: c.fit,
                                  shrinkOnly: c.shrinkOnly, ignoreOrientation: c.ignoreOrientation), p.name)
        }
        return (ResizeRequest(width: c.customWidth, height: c.customHeight, unit: c.customUnit, fit: c.fit,
                              shrinkOnly: c.shrinkOnly, ignoreOrientation: c.ignoreOrientation), "Custom")
    }

    func makeSettingsView() -> AnyView { AnyView(ImageResizerSettingsView(module: self)) }
}

/// Per-window batch state.
@MainActor
final class ImageResizerSession: ObservableObject {
    weak var module: ImageResizerModule?
    @Published var files: [URL] = []
    @Published var replaceOriginals = false
    @Published private(set) var running = false
    @Published private(set) var completed = 0
    @Published private(set) var total = 0
    @Published private(set) var outcomes: [ResizeFileOutcome] = []
    @Published var notice: String?
    private var task: Task<Void, Never>?

    static let maxFiles = 5_000

    func add(_ urls: [URL]) {
        guard !running else { notice = "Wait for the current batch to finish before adding files."; return }
        var known = Set(files.map(\.path))
        var rejected = 0
        for raw in urls {
            let url = raw.standardizedFileURL
            guard !known.contains(url.path) else { continue }
            guard files.count < Self.maxFiles else { notice = "Only the first \(Self.maxFiles) images are kept."; break }
            let type = (try? url.resourceValues(forKeys: [.contentTypeKey]).contentType)
            guard let type, type.conforms(to: .image) else { rejected += 1; continue }
            files.append(url)
            known.insert(url.path)
        }
        if rejected > 0 { notice = "\(rejected) item\(rejected == 1 ? " is" : "s are") not an image and \(rejected == 1 ? "was" : "were") skipped." }
    }

    func choose() {
        let panel = NSOpenPanel()
        panel.allowedContentTypes = [.image]
        panel.allowsMultipleSelection = true
        panel.canChooseDirectories = false
        panel.message = "Choose images to resize"
        if panel.runModal() == .OK { add(panel.urls) }
    }

    func clear() { guard !running else { return }; files = []; outcomes = []; completed = 0; total = 0; notice = nil }
    func remove(_ url: URL) { guard !running else { return }; files.removeAll { $0 == url } }

    func run(window: NSWindow?) {
        guard !running, let module else { return }
        guard !files.isEmpty else { notice = "Add some images first."; return }
        let (request, presetName) = module.currentRequest()
        let c = module.config
        // Validate once up front so a bad custom size fails fast with one message.
        do { _ = try ResizeMath.plan(source: PixelSize(width: 1000, height: 1000), request: request) }
        catch let e as ResizeError { notice = e.description; return }
        catch { notice = error.localizedDescription; return }
        if c.template.trimmingCharacters(in: .whitespaces).isEmpty && !replaceOriginals {
            notice = "The file name template is empty."
            return
        }
        if replaceOriginals {
            let ok = FileToolSupport.confirm(
                title: "Replace \(files.count) original image\(files.count == 1 ? "" : "s")?",
                message: "The originals are overwritten with the resized versions. If the output format changes the extension, the originals are moved to the Trash instead. This cannot be undone from PowerMac.",
                confirm: "Replace Originals", in: window)
            guard ok else { return }
        }
        let settings = ResizeJobSettings(request: request, presetName: presetName, format: c.format, quality: c.quality,
                                         stripMetadata: c.stripMetadata, template: c.template, replaceOriginals: replaceOriginals)
        let batch = files
        running = true
        completed = 0
        total = batch.count
        outcomes = []
        notice = nil
        Log.info("imageResizer: batch of \(batch.count) started (fit \(request.fit.rawValue), format \(c.format.rawValue))")
        task = Task.detached(priority: .userInitiated) { [weak self] in
            let engine = ImageResizeEngine(settings: settings)
            for url in batch {
                if Task.isCancelled { break }
                let outcome = autoreleasepool { engine.process(url) }
                if !outcome.ok { Log.error("imageResizer: \(url.lastPathComponent): \(outcome.message)") }
                await self?.record(outcome)
            }
            let cancelled = Task.isCancelled
            await self?.finish(cancelled: cancelled)
        }
    }

    private func record(_ o: ResizeFileOutcome) {
        outcomes.append(o)
        completed += 1
    }

    private func finish(cancelled: Bool) {
        running = false
        task = nil
        let failed = outcomes.filter { !$0.ok }.count
        if cancelled {
            notice = "Cancelled after \(completed) of \(total)."
        } else if failed > 0 {
            notice = "Finished with \(failed) error\(failed == 1 ? "" : "s")."
        } else {
            notice = "Resized \(completed) image\(completed == 1 ? "" : "s")."
            HUD.show(notice ?? "Done", symbol: "photo")
        }
        if replaceOriginals { replaceOriginals = false }  // never leave the dangerous option armed
    }

    func cancel() { task?.cancel() }
}

// MARK: - Shared option controls (used by the window and the settings page)

struct ImageResizeOptionsView: View {
    @ObservedObject var module: ImageResizerModule

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            SettingRow(label: "Size") {
                Picker("", selection: $module.config.selectedPresetID) {
                    ForEach(module.config.presets) { p in
                        Text("\(p.name) — \(Self.describe(p))").tag(Optional(p.id))
                    }
                    Text("Custom").tag(UUID?.none)
                }.labelsHidden().frame(width: 260)
            }
            if module.config.selectedPresetID == nil {
                SettingRow(label: "Custom size", detail: "0 on one side = keep aspect ratio. In % mode one value scales both sides.") {
                    HStack(spacing: 6) {
                        NumberField(value: $module.config.customWidth).frame(width: 70)
                        Text("×")
                        NumberField(value: $module.config.customHeight).frame(width: 70)
                        Picker("", selection: $module.config.customUnit) {
                            ForEach(ResizeUnit.allCases) { Text($0.label).tag($0) }
                        }.labelsHidden().frame(width: 60)
                    }
                }
            }
            SettingRow(label: "Fit") {
                Picker("", selection: $module.config.fit) {
                    ForEach(ResizeFit.allCases) { Text($0.label).tag($0) }
                }.labelsHidden().pickerStyle(.segmented).frame(width: 280)
            }
            SettingRow(label: "Only shrink, never enlarge", detail: "Images already smaller than the size are re-saved unchanged in size.") {
                Toggle("", isOn: $module.config.shrinkOnly).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "Ignore orientation", detail: "Swap width and height for portrait images.") {
                Toggle("", isOn: $module.config.ignoreOrientation).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "Output format") {
                Picker("", selection: $module.config.format) {
                    ForEach(ResizeOutputFormat.allCases) { Text($0.label).tag($0) }
                }.labelsHidden().frame(width: 180)
            }
            if module.config.format.usesQuality || module.config.format == .same {
                SettingRow(label: "JPEG / HEIC quality", detail: module.config.format == .same ? "Used when the original is JPEG or HEIC." : nil) {
                    HStack {
                        Slider(value: $module.config.quality, in: 0.1...1.0, step: 0.05).frame(width: 160)
                        Text("\(Int((module.config.quality * 100).rounded()))%").monospacedDigit().frame(width: 40, alignment: .trailing)
                    }
                }
            }
            SettingRow(label: "Strip metadata", detail: "Removes EXIF, GPS location and IPTC data. The color profile is kept.") {
                Toggle("", isOn: $module.config.stripMetadata).labelsHidden().toggleStyle(.switch)
            }
            SettingRow(label: "File name", detail: "%1 original name · %2 size name · %3 width · %4 height. Example: \(templateExample)") {
                TextField("%1 (%2)", text: $module.config.template).frame(width: 200).textFieldStyle(.roundedBorder)
            }
        }
    }

    private var templateExample: String {
        let (_, preset) = module.currentRequest()
        let base = ResizeMath.renderTemplate(module.config.template, originalName: "photo", presetName: preset, width: 1366, height: 768)
        let ext = module.config.format.fileExtension(original: "jpg")
        return ResizeMath.sanitizeBaseName(base, fileExtension: ext, fallback: "photo") + "." + ext
    }

    static func describe(_ p: ResizePreset) -> String {
        func f(_ v: Double) -> String { v == 0 ? "auto" : (v.rounded() == v ? String(Int(v)) : String(format: "%.1f", v)) }
        return p.unit == .percent ? "\(f(p.width))% × \(f(p.height))%" : "\(f(p.width)) × \(f(p.height))"
    }
}

/// Numeric text field bound to a Double; rejects non-numbers by keeping the last valid value.
struct NumberField: View {
    @Binding var value: Double
    var body: some View {
        TextField("", value: $value, format: .number.precision(.fractionLength(0...2)).grouping(.never))
            .textFieldStyle(.roundedBorder)
            .multilineTextAlignment(.trailing)
    }
}

// MARK: - Window

private struct ImageResizerWindowView: View {
    @ObservedObject var module: ImageResizerModule
    @ObservedObject var session: ImageResizerSession
    @State private var dropTargeted = false

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            fileList
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    ImageResizeOptionsView(module: module)
                    SettingRow(label: "Replace originals", detail: "Off: new files are created next to the originals and nothing is ever overwritten.") {
                        Toggle("", isOn: $session.replaceOriginals).labelsHidden().toggleStyle(.switch)
                    }
                }.padding(.trailing, 6)
            }
            .frame(maxHeight: 330)
            .disabled(session.running)
            Divider()
            footer
        }
        .padding(16)
        .frame(minWidth: 620, minHeight: 560)
    }

    private var fileList: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Images").font(.headline)
                Text("\(session.files.count)").foregroundStyle(.secondary)
                Spacer()
                Button("Add Images…") { session.choose() }.disabled(session.running)
                Button("Clear") { session.clear() }.disabled(session.running || session.files.isEmpty)
            }
            ZStack {
                RoundedRectangle(cornerRadius: 8)
                    .strokeBorder(dropTargeted ? BrandingStore.shared.accentColor : Color(nsColor: .separatorColor),
                                  style: StrokeStyle(lineWidth: dropTargeted ? 2 : 1, dash: session.files.isEmpty ? [5] : []))
                if session.files.isEmpty {
                    VStack(spacing: 6) {
                        Image(systemName: "photo.badge.plus").font(.largeTitle).foregroundStyle(.secondary)
                        Text("Drop images here or click “Add Images…”").foregroundStyle(.secondary)
                    }
                } else {
                    List {
                        ForEach(session.files, id: \.self) { url in
                            HStack {
                                Image(nsImage: NSWorkspace.shared.icon(forFile: url.path)).resizable().frame(width: 18, height: 18)
                                Text(url.lastPathComponent).lineLimit(1).truncationMode(.middle)
                                Spacer()
                                if let o = session.outcomes.last(where: { $0.source == url }) {
                                    Image(systemName: o.ok ? "checkmark.circle.fill" : "xmark.octagon.fill")
                                        .foregroundStyle(o.ok ? Color.green : Color.red)
                                        .help(o.message)
                                } else if !session.running {
                                    Button { session.remove(url) } label: { Image(systemName: "minus.circle") }
                                        .buttonStyle(.borderless).help("Remove from the list")
                                }
                            }
                        }
                    }
                    .listStyle(.inset)
                    .clipShape(RoundedRectangle(cornerRadius: 8))
                }
            }
            .frame(minHeight: 140)
            .dropDestination(for: URL.self) { urls, _ in
                session.add(urls)
                return true
            } isTargeted: { dropTargeted = $0 }
        }
    }

    private var footer: some View {
        VStack(alignment: .leading, spacing: 8) {
            if session.running || session.total > 0 {
                ProgressView(value: Double(session.completed), total: Double(max(session.total, 1))) {
                    Text("\(session.completed) of \(session.total)")
                }
            }
            let errors = session.outcomes.filter { !$0.ok }
            if !errors.isEmpty {
                ScrollView {
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(errors) { o in
                            Text("\(o.source.lastPathComponent): \(o.message)").font(.caption).foregroundStyle(.red)
                                .textSelection(.enabled)
                        }
                    }.frame(maxWidth: .infinity, alignment: .leading)
                }.frame(maxHeight: 70)
            }
            HStack {
                if let notice = session.notice { Text(notice).font(.callout).foregroundStyle(.secondary) }
                Spacer()
                if session.running {
                    Button("Cancel") { session.cancel() }
                } else {
                    if let last = session.outcomes.last(where: { $0.ok })?.output {
                        Button("Show in Finder") { NSWorkspace.shared.activateFileViewerSelecting([last]) }
                    }
                    Button(session.replaceOriginals ? "Resize & Replace" : "Resize") { session.run(window: module.window) }
                        .keyboardShortcut(.defaultAction)
                        .disabled(session.files.isEmpty)
                }
            }
        }
    }
}

// MARK: - Settings page

private struct ImageResizerSettingsView: View {
    @ObservedObject var module: ImageResizerModule

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Image Resizer", footer: "Also available in Finder: select images, then right-click › Services › Resize with PowerMac.") {
                HStack {
                    Button("Open Image Resizer") { module.open(with: []) }.disabled(!module.active)
                    if !module.active { Text("Turn the module on to use it.").font(.caption).foregroundStyle(.secondary) }
                }
                SettingRow(label: "Shortcut", detail: "Opens the resizer window.") { HotkeyRecorder(hotkey: $module.config.hotkey) }
            }
            SettingsSection(title: "Defaults", footer: "Changes made in the resizer window are remembered here too.") {
                ImageResizeOptionsView(module: module)
            }
            SettingsSection(title: "Size presets") {
                ForEach($module.config.presets) { $p in
                    HStack(spacing: 6) {
                        TextField("Name", text: $p.name).textFieldStyle(.roundedBorder).frame(width: 140)
                        NumberField(value: $p.width).frame(width: 70)
                        Text("×")
                        NumberField(value: $p.height).frame(width: 70)
                        Picker("", selection: $p.unit) { ForEach(ResizeUnit.allCases) { Text($0.label).tag($0) } }
                            .labelsHidden().frame(width: 60)
                        Spacer()
                        Button { remove(p.id) } label: { Image(systemName: "trash") }
                            .buttonStyle(.borderless).help("Delete preset")
                            .disabled(module.config.presets.count <= 1)
                    }
                }
                HStack {
                    Button("Add Preset") {
                        module.config.presets.append(ResizePreset(name: "Preset \(module.config.presets.count + 1)", width: 800, height: 600))
                    }
                    Spacer()
                    Button("Restore Default Presets") {
                        module.config.presets = ResizePreset.defaults
                        module.config.selectedPresetID = ResizePreset.defaults.first?.id
                    }
                }
                Text("0 for a side means “auto” (keeps the aspect ratio). Pixel sides are limited to \(ResizeMath.maxDimension) px.")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
    }

    private func remove(_ id: UUID) {
        module.config.presets.removeAll { $0.id == id }
        if module.config.selectedPresetID == id { module.config.selectedPresetID = module.config.presets.first?.id }
    }
}
