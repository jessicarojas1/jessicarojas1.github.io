import AppKit
import Carbon.HIToolbox
import PowerMacCore
import ScreenCaptureKit
import SwiftUI

/// Presenter zoom and on-screen drawing, like Sysinternals ZoomIt. Zoom works on
/// a still image of the display under the cursor, held in memory only and released
/// on close. Drawing without zoom goes over the live screen and needs no permission.
@MainActor
final class ZoomDrawModule: ObservableObject, PowerModule {
    let id = "zoomDraw"
    let name = "Zoom & Draw"
    let symbol = "plus.magnifyingglass"
    let summary = "Zoom into the screen and draw on it while presenting: pen, highlighter, lines, arrows, boxes and a whiteboard."
    let category = ModuleCategory.input
    /// Only zooming needs Screen Recording, so the banner sits in the Zoom section.
    let permissions: [PermissionKind] = []

    struct Config: Codable, Equatable {
        var zoomHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_Z, [.control, .option])
        var drawHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_D, [.control, .option])
        var startScale = 2.0
        var color: DrawColor = .red
        var penWidth = 5.0
        var showToolbar = true
    }
    static let penWidths = 1.0...40.0

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "zoomDraw.config")
            if oldValue.zoomHotkey != config.zoomHotkey || oldValue.drawHotkey != config.drawHotkey { registerHotkeys() }
        }
    }
    /// Shortcuts macOS refused (another app owns them).
    @Published private(set) var rejectedHotkeys: [String] = []

    private var active = false
    private var session: ZoomDrawSession?
    private var capture: Task<Void, Never>?

    init() {
        config = SettingsStore.load(Config.self, key: "zoomDraw.config") ?? Config()
    }

    func start() { active = true; registerHotkeys() }

    func stop() {
        active = false
        HotkeyManager.shared.unregister(id: "zoomDraw.zoom")
        HotkeyManager.shared.unregister(id: "zoomDraw.draw")
        closeSession()
    }

    private func registerHotkeys() {
        guard active else { return }
        var rejected: [String] = []
        if !HotkeyManager.shared.register(id: "zoomDraw.zoom", hotkey: config.zoomHotkey, handler: { [weak self] in self?.toggleZoom() }),
           let h = config.zoomHotkey { rejected.append(h.display) }
        if !HotkeyManager.shared.register(id: "zoomDraw.draw", hotkey: config.drawHotkey, handler: { [weak self] in self?.toggleDraw() }),
           let h = config.drawHotkey { rejected.append(h.display) }
        rejectedHotkeys = rejected
    }

    var quickActions: [QuickAction] {
        [
            QuickAction(title: "Zoom In", symbol: symbol) { [weak self] in self?.toggleZoom() },
            QuickAction(title: "Draw on Screen", symbol: "pencil.tip") { [weak self] in self?.toggleDraw() },
        ]
    }
    var shortcuts: [ShortcutInfo] {
        [ShortcutInfo(title: "Zoom into the screen", hotkey: config.zoomHotkey),
         ShortcutInfo(title: "Draw on the screen", hotkey: config.drawHotkey)]
    }
    func makeSettingsView() -> AnyView { AnyView(ZoomDrawSettingsView(module: self)) }

    // MARK: Opening and closing

    private var isBusy: Bool { session != nil || capture != nil }

    func toggleDraw() {
        guard active else { return }
        if isBusy { closeSession(); return }
        guard let screen = Self.screenUnderMouse() else { return }
        open(screen: screen, image: nil)
    }

    func toggleZoom() {
        guard active else { return }
        if isBusy { closeSession(); return }
        guard PermissionKind.screenRecording.isGranted else {
            HUD.show("Zoom needs the Screen Recording permission", symbol: "lock.shield", duration: 2.5)
            Log.errorPublic("zoomDraw: screen recording not granted")
            PermissionKind.screenRecording.request()
            return
        }
        guard let screen = Self.screenUnderMouse() else { return }
        capture = Task { [weak self] in
            let image = await Self.captureImage(of: screen)
            // Cancelled: closed again, or the module was turned off, while capturing.
            guard let self, !Task.isCancelled else { return }
            self.capture = nil
            guard let image else {
                HUD.show("Couldn’t capture the screen", symbol: "exclamationmark.triangle.fill", duration: 2.2)
                return
            }
            self.open(screen: screen, image: image)
        }
    }

    private func open(screen: NSScreen, image: CGImage?) {
        let s = ZoomDrawSession(module: self, screen: screen, image: image)
        session = s
        s.open()
        Log.infoPublic("zoomDraw: opened (\(image == nil ? "draw" : "zoom"))")
    }

    func closeSession(restoreFocus: Bool = true) {
        capture?.cancel()
        capture = nil
        guard let s = session else { return }
        session = nil
        s.close(restoreFocus: restoreFocus)
        Log.infoPublic("zoomDraw: closed")
    }

    private static func screenUnderMouse() -> NSScreen? {
        let m = NSEvent.mouseLocation
        return NSScreen.screens.first { NSMouseInRect(m, $0.frame, false) } ?? NSScreen.main
    }

    private static func captureImage(of screen: NSScreen) async -> CGImage? {
        guard let number = screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber else { return nil }
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            guard let display = content.displays.first(where: { $0.displayID == number.uint32Value }) else {
                Log.errorPublic("zoomDraw: display not available for capture")
                return nil
            }
            let c = SCStreamConfiguration()
            c.width = Int(screen.frame.width * screen.backingScaleFactor)
            c.height = Int(screen.frame.height * screen.backingScaleFactor)
            c.showsCursor = false
            return try await SCScreenshotManager.captureImage(contentFilter: SCContentFilter(display: display, excludingWindows: []),
                                                              configuration: c)
        } catch {
            Log.errorPublic("zoomDraw: capture failed (code \((error as NSError).code))")
            return nil
        }
    }
}

// MARK: - Settings

private struct ZoomDrawSettingsView: View {
    @ObservedObject var module: ZoomDrawModule

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            if !module.rejectedHotkeys.isEmpty {
                Label("macOS refused \(module.rejectedHotkeys.joined(separator: ", ")) (another app uses it). Choose a different shortcut.",
                      systemImage: "exclamationmark.triangle.fill").font(.caption).foregroundStyle(.orange)
            }
            SettingsSection(title: "Zoom", footer: "Zoom shows a still image of the screen. It stays in memory and is discarded when you close it.") {
                PermissionBanner(kind: .screenRecording)
                SettingRow(label: "Shortcut", detail: "Zooms the display under the pointer. Press again or Esc to close.") {
                    HotkeyRecorder(hotkey: $module.config.zoomHotkey)
                }
                SettingRow(label: "Starting zoom") {
                    HStack {
                        Slider(value: $module.config.startScale, in: 1.25...ZoomViewport.maxScale, step: 0.25).frame(width: 160)
                        Text(String(format: "%.2f×", module.config.startScale)).monospacedDigit().frame(width: 50, alignment: .trailing)
                    }
                }
            }
            SettingsSection(title: "Draw", footer: "Drawing without zoom goes over the live screen and needs no permission.") {
                SettingRow(label: "Shortcut", detail: "Draws on the display under the pointer.") {
                    HotkeyRecorder(hotkey: $module.config.drawHotkey)
                }
                SettingRow(label: "Pen color") {
                    Picker("", selection: $module.config.color) {
                        ForEach(DrawColor.allCases) { Text($0.rawValue.capitalized).tag($0) }
                    }.labelsHidden().frame(width: 140)
                }
                SettingRow(label: "Pen width") {
                    HStack {
                        Slider(value: $module.config.penWidth, in: ZoomDrawModule.penWidths, step: 1).frame(width: 160)
                        Text("\(Int(module.config.penWidth)) pt").monospacedDigit().frame(width: 50, alignment: .trailing)
                    }
                }
                SettingRow(label: "Show toolbar", detail: "Turn off for a clean screen; every tool also has a key.") {
                    Toggle("", isOn: $module.config.showToolbar).labelsHidden().toggleStyle(.switch)
                }
            }
            SettingsSection(title: "How to use") {
                VStack(alignment: .leading, spacing: 4) {
                    Text("• Zoomed: move the mouse to look around; scroll, pinch or ↑ ↓ to zoom.")
                    Text("• Drag to draw. The view holds still while you draw; right-click to look around again.")
                    Text("• Tools: 1 pen, 2 highlighter, 3 line, 4 arrow, 5 box, 6 ellipse. Hold ⇧ with the pen for a straight line.")
                    Text("• Colors: R, G, B, Y, O, P. Width: [ and ].")
                    Text("• W whiteboard, K blackboard, ⌘Z undo, E erase all, ⌘C copy the picture, T toolbar, Esc close.")
                }.foregroundStyle(.secondary)
            }
        }
    }
}
