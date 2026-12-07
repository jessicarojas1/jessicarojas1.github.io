import AppKit
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

/// System-wide color picker. Uses NSColorSampler, which gives the native
/// magnifier loupe and does NOT require the Screen Recording permission.
@MainActor
final class ColorPickerModule: ObservableObject, PowerModule {
    let id = "colorPicker"
    let name = "Color Picker"
    let symbol = "eyedropper.halffull"
    let summary = "Pick a color anywhere on screen with a magnifier, copy it as HEX, RGB, HSL, CMYK, SwiftUI and more, and keep a history."
    let category = ModuleCategory.input

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_C, [.control, .option])
        var copyFormat: ColorFormat = .hex
        var shownFormats: [ColorFormat] = [.hex, .rgb, .hsl, .hsv, .cmyk, .swiftUI]
        var showHUD = true
        var historyLimit = 30
    }

    @Published var config: Config { didSet { SettingsStore.save(config, key: "colorPicker.config"); if oldValue.hotkey != config.hotkey { registerHotkey() } } }
    @Published var history: [RGBAColor] { didSet { SettingsStore.save(history, key: "colorPicker.history") } }
    private var sampler: NSColorSampler?
    private var active = false

    init() {
        config = SettingsStore.load(Config.self, key: "colorPicker.config") ?? Config()
        history = SettingsStore.load([RGBAColor].self, key: "colorPicker.history") ?? []
    }

    func start() { active = true; registerHotkey() }
    func stop() { active = false; HotkeyManager.shared.unregister(id: id) }

    private func registerHotkey() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.pick() }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "Pick a Color", symbol: symbol) { [weak self] in self?.pick() }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Pick a color", hotkey: config.hotkey)] }

    func pick() {
        guard sampler == nil else { return }
        let s = NSColorSampler()
        sampler = s
        s.show { [weak self] color in
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    self?.sampler = nil
                    guard let self, let color, let c = color.usingColorSpace(.sRGB) else { return }
                    self.record(RGBAColor(r: Double(c.redComponent), g: Double(c.greenComponent),
                                          b: Double(c.blueComponent), a: Double(c.alphaComponent)))
                }
            }
        }
    }

    func record(_ c: RGBAColor) {
        let text = config.copyFormat.string(for: c)
        Clipboard.copy(text)
        history.removeAll { $0 == c }
        history.insert(c, at: 0)
        if history.count > max(1, config.historyLimit) { history = Array(history.prefix(config.historyLimit)) }
        if config.showHUD { HUD.show("Copied \(text)", symbol: "eyedropper") }
    }

    func makeSettingsView() -> AnyView { AnyView(ColorPickerSettingsView(module: self)) }
}

extension RGBAColor {
    var swiftUIColor: Color { Color(.sRGB, red: r, green: g, blue: b, opacity: a) }
}

private struct ColorPickerSettingsView: View {
    @ObservedObject var module: ColorPickerModule
    @State private var selected: RGBAColor?

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Activation") {
                SettingRow(label: "Shortcut", detail: "Opens the magnifier. Click to pick, Esc to cancel.") {
                    HotkeyRecorder(hotkey: $module.config.hotkey)
                }
                SettingRow(label: "Copy to clipboard as") {
                    Picker("", selection: $module.config.copyFormat) {
                        ForEach(ColorFormat.allCases) { Text($0.label).tag($0) }
                    }.labelsHidden().frame(width: 180)
                }
                SettingRow(label: "Show confirmation") {
                    Toggle("", isOn: $module.config.showHUD).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "History size") {
                    Stepper("\(module.config.historyLimit)", value: $module.config.historyLimit, in: 5...200, step: 5)
                }
            }
            SettingsSection(title: "Formats shown in the editor") {
                LazyVGrid(columns: [GridItem(.adaptive(minimum: 150))], alignment: .leading) {
                    ForEach(ColorFormat.allCases) { f in
                        Toggle(f.label, isOn: Binding(
                            get: { module.config.shownFormats.contains(f) },
                            set: { on in
                                if on { if !module.config.shownFormats.contains(f) { module.config.shownFormats.append(f) } }
                                else { module.config.shownFormats.removeAll { $0 == f } }
                            }))
                    }
                }
            }
            SettingsSection(title: "History") {
                if module.history.isEmpty {
                    Text("No colors picked yet. Press \(module.config.hotkey?.display ?? "the shortcut") or use “Pick a Color”.")
                        .foregroundStyle(.secondary)
                } else {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 34), spacing: 6)], alignment: .leading, spacing: 6) {
                        ForEach(module.history, id: \.self) { c in
                            RoundedRectangle(cornerRadius: 6).fill(c.swiftUIColor)
                                .frame(width: 34, height: 34)
                                .overlay(RoundedRectangle(cornerRadius: 6).stroke(selected == c ? Color.accentColor : Color.primary.opacity(0.15), lineWidth: selected == c ? 3 : 1))
                                .onTapGesture { selected = c }
                                .help(c.hex)
                                .accessibilityLabel(c.hex)
                                .accessibilityAddTraits(.isButton)
                        }
                    }
                    HStack {
                        Spacer()
                        Button("Clear history", role: .destructive) { module.history = []; selected = nil }
                    }
                }
            }
            if let c = selected ?? module.history.first {
                SettingsSection(title: "Editor") { ColorDetail(color: c, formats: module.config.shownFormats) }
            }
        }
    }
}

private struct ColorDetail: View {
    let color: RGBAColor
    let formats: [ColorFormat]

    var body: some View {
        HStack(alignment: .top, spacing: 16) {
            VStack(spacing: 4) {
                RoundedRectangle(cornerRadius: 10).fill(color.swiftUIColor).frame(width: 110, height: 80)
                    .overlay(Text(color.hex).font(.caption.monospaced())
                        .foregroundStyle(color.luminance > 0.45 ? Color.black : Color.white))
                HStack(spacing: 2) {
                    ForEach([-0.6, -0.4, -0.2, 0.2, 0.4, 0.6], id: \.self) { amt in
                        let shade = color.shaded(amt)
                        Rectangle().fill(shade.swiftUIColor).frame(width: 17, height: 22)
                            .onTapGesture { Clipboard.copy(shade.hex); HUD.show("Copied \(shade.hex)") }
                            .help("Copy \(shade.hex)")
                    }
                }
                Text("Shades — click to copy").font(.caption2).foregroundStyle(.secondary)
            }
            VStack(alignment: .leading, spacing: 6) {
                ForEach(formats) { f in
                    let s = f.string(for: color)
                    HStack {
                        Text(f.label).frame(width: 100, alignment: .leading).foregroundStyle(.secondary)
                        Text(s).font(.system(.body, design: .monospaced)).textSelection(.enabled).lineLimit(1)
                        Spacer()
                        Button { Clipboard.copy(s); HUD.show("Copied \(s)") } label: { Image(systemName: "doc.on.doc") }
                            .buttonStyle(.borderless).help("Copy \(f.label)")
                    }
                }
            }
        }
    }
}
