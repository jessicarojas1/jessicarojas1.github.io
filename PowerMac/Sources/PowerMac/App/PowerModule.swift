import SwiftUI

/// Every PowerMac utility implements this protocol and is listed in
/// `ModuleCatalog.all`. The registry owns enable/disable state and calls
/// `start()` / `stop()`; modules must make both idempotent.
@MainActor
protocol PowerModule: AnyObject {
    /// Stable identifier, used as the persistence key. Never change once shipped.
    var id: String { get }
    var name: String { get }
    /// SF Symbol name.
    var symbol: String { get }
    var summary: String { get }
    var category: ModuleCategory { get }
    /// Permissions the module needs to do its job. Shown as banners on its page.
    var permissions: [PermissionKind] { get }
    var defaultEnabled: Bool { get }

    /// Called when the module is enabled (at launch or by the user). Register
    /// hotkeys / monitors here.
    func start()
    /// Called when disabled or at quit. Must release every hotkey, monitor,
    /// event tap, timer, assertion and window the module created.
    func stop()

    /// The module's settings UI. Build it from `SettingsSection` / `SettingRow`
    /// (plain VStacks), not `Form`, because the page is already in a ScrollView.
    func makeSettingsView() -> AnyView

    /// Actions shown in the menu-bar menu and on the dashboard card.
    var quickActions: [QuickAction] { get }
    /// Hotkeys shown in the Shortcut Guide.
    var shortcuts: [ShortcutInfo] { get }
}

extension PowerModule {
    var permissions: [PermissionKind] { [] }
    var defaultEnabled: Bool { true }
    var quickActions: [QuickAction] { [] }
    var shortcuts: [ShortcutInfo] { [] }
}

enum ModuleCategory: String, CaseIterable {
    case windows = "Windowing & Layouts"
    case input = "Input / Output"
    case files = "File Management"
    case system = "System Tools"
    case productivity = "Productivity"
}

struct QuickAction: Identifiable {
    let id = UUID()
    let title: String
    let symbol: String
    let perform: @MainActor () -> Void
}

struct ShortcutInfo: Identifiable {
    let id = UUID()
    let title: String
    let hotkey: Hotkey?
}
