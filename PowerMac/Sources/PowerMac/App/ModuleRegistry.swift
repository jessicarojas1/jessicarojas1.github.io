import SwiftUI

/// Owns the module list and each module's enabled flag.
@MainActor
final class ModuleRegistry: ObservableObject {
    static let shared = ModuleRegistry()

    let modules: [any PowerModule]
    @Published private(set) var enabled: [String: Bool] = [:]
    private var running: Set<String> = []

    private init() {
        modules = ModuleCatalog.makeAll()
        for m in modules {
            enabled[m.id] = SettingsStore.load(Bool.self, key: "module.\(m.id).enabled") ?? m.defaultEnabled
        }
    }

    func module(id: String) -> (any PowerModule)? { modules.first { $0.id == id } }

    func isEnabled(_ id: String) -> Bool { enabled[id] ?? false }

    func setEnabled(_ id: String, _ on: Bool) {
        guard let m = module(id: id) else { return }
        enabled[id] = on
        SettingsStore.save(on, key: "module.\(id).enabled")
        on ? startModule(m) : stopModule(m)
        NotificationCenter.default.post(name: .powerMacModulesChanged, object: nil)
    }

    func startEnabled() {
        for m in modules where isEnabled(m.id) { startModule(m) }
    }

    func stopAll() {
        for m in modules { stopModule(m) }
    }

    /// Re-runs start for a module after its settings change (e.g. a new hotkey).
    func restartIfRunning(_ id: String) {
        guard let m = module(id: id), running.contains(id) else { return }
        m.stop(); m.start()
    }

    private func startModule(_ m: any PowerModule) {
        guard !running.contains(m.id) else { return }
        m.start()
        running.insert(m.id)
        Log.infoPublic("module started: \(m.id)")
    }

    private func stopModule(_ m: any PowerModule) {
        guard running.contains(m.id) else { return }
        m.stop()
        running.remove(m.id)
        Log.infoPublic("module stopped: \(m.id)")
    }

    func binding(for id: String) -> Binding<Bool> {
        Binding(get: { self.isEnabled(id) }, set: { self.setEnabled(id, $0) })
    }
}

extension Notification.Name {
    static let powerMacModulesChanged = Notification.Name("PowerMacModulesChanged")
}
