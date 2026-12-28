import AppKit
import SwiftUI

/// Menu-bar app lifecycle: status item, settings window, module start/stop.
@MainActor
final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private var statusItem: NSStatusItem?
    private var settingsWindow: NSWindow?
    let navigation = SettingsNavigation()

    func applicationDidFinishLaunching(_ notification: Notification) {
        installMainMenu()
        let item = NSStatusBar.system.statusItem(withLength: NSStatusItem.squareLength)
        item.button?.image = NSImage(systemSymbolName: "bolt.square", accessibilityDescription: "PowerMac")
        item.button?.image?.isTemplate = true
        let menu = NSMenu()
        menu.delegate = self
        item.menu = menu
        statusItem = item

        ModuleRegistry.shared.startEnabled()

        // Finder → Services: Resize / Rename / What's Using This (see Info.plist NSServices).
        NSApp.servicesProvider = PowerMacServices.shared
        NSUpdateDynamicServices()

        if SettingsStore.load(Bool.self, key: "app.hasLaunched") != true {
            SettingsStore.save(true, key: "app.hasLaunched")
            showSettings(page: .dashboard)
        }
    }

    func applicationWillTerminate(_ notification: Notification) {
        // Releases power assertions, event taps and hotkeys deterministically.
        ModuleRegistry.shared.stopAll()
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showSettings(page: nil)
        return true
    }

    // MARK: Menu

    /// Rebuilt each time it opens so it always reflects enabled modules and branding.
    func menuNeedsUpdate(_ menu: NSMenu) {
        menu.removeAllItems()
        let header = NSMenuItem(title: BrandingStore.shared.displayName, action: nil, keyEquivalent: "")
        header.isEnabled = false
        menu.addItem(header)
        menu.addItem(.separator())

        let registry = ModuleRegistry.shared
        for m in registry.modules where registry.isEnabled(m.id) && !m.quickActions.isEmpty {
            for qa in m.quickActions {
                let mi = NSMenuItem(title: qa.title, action: #selector(runQuickAction(_:)), keyEquivalent: "")
                mi.target = self
                mi.image = NSImage(systemSymbolName: qa.symbol, accessibilityDescription: nil)
                mi.representedObject = QuickActionBox(qa.perform)
                menu.addItem(mi)
            }
        }
        menu.addItem(.separator())
        let settings = NSMenuItem(title: "Settings…", action: #selector(openSettingsFromMenu), keyEquivalent: ",")
        settings.target = self
        menu.addItem(settings)
        let quit = NSMenuItem(title: "Quit \(BrandingStore.shared.displayName)", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        menu.addItem(quit)
    }

    @objc private func runQuickAction(_ sender: NSMenuItem) {
        (sender.representedObject as? QuickActionBox)?.perform()
    }

    @objc private func openSettingsFromMenu() { showSettings(page: nil) }

    // MARK: Settings window

    func showSettings(page: SettingsPage?) {
        if let page { navigation.selection = page }
        if settingsWindow == nil {
            let root = SettingsRootView()
                .environmentObject(navigation)
                .environmentObject(ModuleRegistry.shared)
                .environmentObject(BrandingStore.shared)
            let w = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 980, height: 680),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
                             backing: .buffered, defer: false)
            // Minimum goes on the view: NSHostingView overwrites the window's own minSize.
            w.contentView = NSHostingView(rootView: root.frame(minWidth: 820, minHeight: 520))
            w.isReleasedWhenClosed = false
            w.delegate = self
            w.center()
            w.setFrameAutosaveName("PowerMacSettings")
            settingsWindow = w
            NotificationCenter.default.addObserver(forName: .powerMacBrandingChanged, object: nil, queue: .main) { [weak self] _ in
                MainActor.assumeIsolated { self?.updateWindowTitle() }
            }
        }
        updateWindowTitle()
        // Show in the Dock / ⌘-Tab only while the settings window is open.
        NSApp.setActivationPolicy(.regular)
        settingsWindow?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    private func updateWindowTitle() {
        settingsWindow?.title = "\(BrandingStore.shared.displayName) Settings"
    }

    func windowWillClose(_ notification: Notification) {
        if (notification.object as? NSWindow) === settingsWindow {
            NSApp.setActivationPolicy(.accessory)
        }
    }

    /// Minimal main menu so ⌘C/⌘V/⌘W/⌘Q work in text fields while the settings window is key.
    private func installMainMenu() {
        let main = NSMenu()
        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "Quit PowerMac", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let editItem = NSMenuItem()
        let edit = NSMenu(title: "Edit")
        edit.addItem(withTitle: "Undo", action: Selector(("undo:")), keyEquivalent: "z")
        edit.addItem(withTitle: "Redo", action: Selector(("redo:")), keyEquivalent: "Z")
        edit.addItem(.separator())
        edit.addItem(withTitle: "Cut", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        edit.addItem(withTitle: "Copy", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        edit.addItem(withTitle: "Paste", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        edit.addItem(withTitle: "Select All", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = edit
        main.addItem(editItem)

        let windowItem = NSMenuItem()
        let window = NSMenu(title: "Window")
        window.addItem(withTitle: "Close", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        windowItem.submenu = window
        main.addItem(windowItem)
        NSApp.mainMenu = main
    }
}

private final class QuickActionBox: NSObject {
    let perform: @MainActor () -> Void
    init(_ p: @escaping @MainActor () -> Void) { perform = p }
}

extension NSApplication {
    @MainActor var powerMac: AppDelegate? { delegate as? AppDelegate }
}
