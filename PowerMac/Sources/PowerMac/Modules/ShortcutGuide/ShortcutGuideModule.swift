import AppKit
import Carbon.HIToolbox
import SwiftUI

/// Full-screen cheat sheet of PowerMac hotkeys plus essential macOS shortcuts.
@MainActor
final class ShortcutGuideModule: ObservableObject, PowerModule {
    let id = "shortcutGuide"
    let name = "Shortcut Guide"
    let symbol = "keyboard"
    let summary = "Press a shortcut to see every PowerMac hotkey and the most useful macOS shortcuts at a glance."
    let category = ModuleCategory.productivity

    struct Config: Codable, Equatable {
        var hotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_Slash, [.control, .option])
        var backgroundOpacity = 0.82
    }

    @Published var config: Config { didSet { SettingsStore.save(config, key: "shortcutGuide.config"); if oldValue.hotkey != config.hotkey { register() } } }
    private var panels: [OverlayPanel] = []
    private var keyMonitor: Any?
    private var active = false

    init() { config = SettingsStore.load(Config.self, key: "shortcutGuide.config") ?? Config() }

    func start() { active = true; register() }
    func stop() { active = false; HotkeyManager.shared.unregister(id: id); hide() }

    private func register() {
        guard active else { return }
        HotkeyManager.shared.register(id: id, hotkey: config.hotkey) { [weak self] in self?.toggle() }
    }

    var quickActions: [QuickAction] { [QuickAction(title: "Show Shortcut Guide", symbol: symbol) { [weak self] in self?.show() }] }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Show / hide this guide", hotkey: config.hotkey)] }

    func toggle() { panels.isEmpty ? show() : hide() }

    func show() {
        guard panels.isEmpty, let screen = NSScreen.main else { return }
        let registry = ModuleRegistry.shared
        let groups: [GuideGroup] = registry.modules
            .filter { registry.isEnabled($0.id) && !$0.shortcuts.isEmpty }
            .map { m in GuideGroup(title: m.name, symbol: m.symbol, rows: m.shortcuts.map { ($0.title, $0.hotkey?.display ?? "—") }) }
        let panel = OverlayPanel(screen: screen, ignoresMouse: false, allowsKey: true, level: .modalPanel)
        panel.setSwiftUI(ShortcutGuideView(groups: groups, opacity: config.backgroundOpacity) { [weak self] in self?.hide() })
        panel.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        panels = [panel]
        keyMonitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { [weak self] e in
            if e.keyCode == UInt16(kVK_Escape) { self?.hide(); return nil }
            return e
        }
    }

    func hide() {
        panels.forEach { $0.orderOut(nil) }
        panels = []
        if let keyMonitor { NSEvent.removeMonitor(keyMonitor) }
        keyMonitor = nil
    }

    func makeSettingsView() -> AnyView { AnyView(ShortcutGuideSettings(module: self)) }
}

struct GuideGroup: Identifiable {
    let id = UUID()
    let title: String
    let symbol: String
    let rows: [(String, String)]
}

private let macEssentials: [GuideGroup] = [
    GuideGroup(title: "macOS — Everyday", symbol: "command", rows: [
        ("Spotlight", "⌘Space"), ("Switch apps", "⌘⇥"), ("Quit app", "⌘Q"), ("Close window", "⌘W"),
        ("Hide app", "⌘H"), ("Force Quit", "⌥⌘⎋"), ("Lock screen", "⌃⌘Q"), ("Emoji & symbols", "⌃⌘Space"),
    ]),
    GuideGroup(title: "macOS — Screenshots", symbol: "camera.viewfinder", rows: [
        ("Whole screen", "⇧⌘3"), ("Selection", "⇧⌘4"), ("Screenshot toolbar", "⇧⌘5"), ("To clipboard", "add ⌃"),
    ]),
    GuideGroup(title: "macOS — Windows", symbol: "macwindow", rows: [
        ("Mission Control", "⌃↑"), ("App windows", "⌃↓"), ("Next window of app", "⌘`"), ("Minimize", "⌘M"),
        ("Full screen", "⌃⌘F"), ("Show desktop", "F11 / fn F11"),
    ]),
]

private struct ShortcutGuideView: View {
    let groups: [GuideGroup]
    let opacity: Double
    let dismiss: () -> Void
    @ObservedObject var branding = BrandingStore.shared

    var body: some View {
        ZStack {
            Color.black.opacity(opacity).ignoresSafeArea().onTapGesture(perform: dismiss)
            VStack(alignment: .leading, spacing: 20) {
                HStack(spacing: 12) {
                    BrandMark(size: 36)
                    Text("\(branding.displayName) Shortcut Guide").font(.largeTitle.weight(.semibold))
                    Spacer()
                    Text("Esc or click to close").foregroundStyle(.secondary)
                }
                ScrollView {
                    LazyVGrid(columns: [GridItem(.adaptive(minimum: 300), spacing: 18, alignment: .top)], spacing: 18) {
                        ForEach(groups + macEssentials) { g in
                            VStack(alignment: .leading, spacing: 8) {
                                Label(g.title, systemImage: g.symbol).font(.headline).foregroundStyle(branding.accentColor)
                                ForEach(Array(g.rows.enumerated()), id: \.offset) { _, row in
                                    HStack {
                                        Text(row.0)
                                        Spacer()
                                        Text(row.1).font(.system(.body, design: .monospaced))
                                            .padding(.horizontal, 6).padding(.vertical, 2)
                                            .background(RoundedRectangle(cornerRadius: 5).fill(Color.white.opacity(0.12)))
                                    }
                                }
                            }
                            .padding(14)
                            .background(RoundedRectangle(cornerRadius: 12).fill(Color.white.opacity(0.07)))
                        }
                    }
                }
            }
            .foregroundStyle(.white)
            .padding(48)
            .frame(maxWidth: 1200)
            // "Click to close" must work anywhere, including the gaps between
            // cards; previously only the dim strip outside the content did.
            .contentShape(Rectangle())
            .onTapGesture(perform: dismiss)
        }
    }
}

private struct ShortcutGuideSettings: View {
    @ObservedObject var module: ShortcutGuideModule
    var body: some View {
        SettingsSection(title: "Activation") {
            SettingRow(label: "Shortcut") { HotkeyRecorder(hotkey: $module.config.hotkey) }
            SettingRow(label: "Background opacity") {
                Slider(value: $module.config.backgroundOpacity, in: 0.4...0.95).frame(width: 200)
            }
        }
    }
}
