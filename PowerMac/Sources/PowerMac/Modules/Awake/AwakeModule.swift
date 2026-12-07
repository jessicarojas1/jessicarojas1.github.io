import AppKit
import IOKit.pwr_mgt
import SwiftUI

/// Keeps the Mac awake using IOKit power assertions (the same mechanism as
/// `caffeinate`). Assertions are released in stop() and at quit; macOS also
/// releases them automatically if the process dies.
@MainActor
final class AwakeModule: ObservableObject, PowerModule {
    let id = "awake"
    let name = "Awake"
    let symbol = "cup.and.saucer.fill"
    let summary = "Keep your Mac awake indefinitely, for a set time, or until a specific time — with or without keeping the display on."
    let category = ModuleCategory.system

    enum Mode: String, Codable, CaseIterable, Identifiable {
        case off, indefinite, timed, until
        var id: String { rawValue }
        var label: String {
            switch self {
            case .off: return "Off (use system power settings)"
            case .indefinite: return "Keep awake indefinitely"
            case .timed: return "Keep awake for a duration"
            case .until: return "Keep awake until a time"
            }
        }
    }

    struct Config: Codable, Equatable {
        var keepDisplayOn = true
        var durationMinutes = 60
        /// Re-applied at launch only for .indefinite; timed sessions don't survive a restart.
        var persistIndefinite = false
    }

    @Published var config: Config { didSet { SettingsStore.save(config, key: "awake.config"); if mode != .off { reapply() } } }
    @Published private(set) var mode: Mode = .off
    @Published private(set) var endsAt: Date?
    @Published private(set) var lastError: String?

    private var assertionID: IOPMAssertionID = 0
    private var hasAssertion = false
    private var timer: Timer?
    private var running = false

    init() {
        config = SettingsStore.load(Config.self, key: "awake.config") ?? Config()
    }

    func start() {
        running = true
        if config.persistIndefinite, SettingsStore.load(Mode.self, key: "awake.lastMode") == .indefinite {
            activate(.indefinite)
        }
    }

    func stop() {
        running = false
        release()
        mode = .off
        endsAt = nil
    }

    var quickActions: [QuickAction] {
        [
            QuickAction(title: mode == .indefinite ? "Awake: On (turn off)" : "Keep Awake Indefinitely", symbol: symbol) { [weak self] in
                guard let self else { return }
                self.mode == .indefinite ? self.activate(.off) : self.activate(.indefinite)
            },
            QuickAction(title: "Keep Awake for 1 Hour", symbol: "timer") { [weak self] in self?.activate(.timed, minutes: 60) },
            QuickAction(title: "Awake Off", symbol: "moon.zzz") { [weak self] in self?.activate(.off) },
        ]
    }

    func activate(_ newMode: Mode, minutes: Int? = nil, until date: Date? = nil) {
        guard running || newMode == .off else { return }
        release()
        mode = newMode
        SettingsStore.save(newMode, key: "awake.lastMode")
        switch newMode {
        case .off:
            endsAt = nil
            return
        case .indefinite:
            endsAt = nil
        case .timed:
            let m = max(1, min(minutes ?? config.durationMinutes, 7 * 24 * 60))
            endsAt = Date().addingTimeInterval(TimeInterval(m * 60))
        case .until:
            guard let date, date > Date() else { lastError = "Pick a time in the future."; mode = .off; return }
            endsAt = date
        }
        guard createAssertion() else { mode = .off; endsAt = nil; return }
        if let endsAt {
            let t = Timer(fire: endsAt, interval: 0, repeats: false) { [weak self] _ in
                MainActor.assumeIsolated { self?.activate(.off); HUD.show("Awake ended", symbol: "moon.zzz") }
            }
            RunLoop.main.add(t, forMode: .common)
            timer = t
        }
        HUD.show(newMode == .indefinite ? "Awake: on" : "Awake until \(endsAt.map { Self.timeFormatter.string(from: $0) } ?? "")", symbol: symbol)
    }

    private func reapply() {
        guard hasAssertion else { return }
        if hasAssertion { IOPMAssertionRelease(assertionID); hasAssertion = false }
        _ = createAssertion()
    }

    private func createAssertion() -> Bool {
        let type = (config.keepDisplayOn ? kIOPMAssertionTypePreventUserIdleDisplaySleep : kIOPMAssertionTypePreventUserIdleSystemSleep) as CFString
        let result = IOPMAssertionCreateWithName(type, IOPMAssertionLevel(kIOPMAssertionLevelOn),
                                                 "PowerMac Awake" as CFString, &assertionID)
        if result == kIOReturnSuccess {
            hasAssertion = true
            lastError = nil
            return true
        }
        lastError = "macOS refused the power assertion (IOReturn \(result))."
        Log.error("awake: IOPMAssertionCreateWithName failed \(result)")
        return false
    }

    private func release() {
        timer?.invalidate()
        timer = nil
        if hasAssertion {
            IOPMAssertionRelease(assertionID)
            hasAssertion = false
        }
    }

    static let timeFormatter: DateFormatter = {
        let f = DateFormatter()
        f.dateStyle = .none
        f.timeStyle = .short
        return f
    }()

    func makeSettingsView() -> AnyView { AnyView(AwakeSettingsView(module: self)) }
}

private struct AwakeSettingsView: View {
    @ObservedObject var module: AwakeModule
    @State private var untilDate = Date().addingTimeInterval(3600)

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "Status") {
                HStack {
                    Image(systemName: module.mode == .off ? "moon.zzz" : "cup.and.saucer.fill")
                        .font(.title2).foregroundStyle(module.mode == .off ? Color.secondary : Color.accentColor)
                    VStack(alignment: .leading) {
                        Text(module.mode.label).font(.headline)
                        if let end = module.endsAt {
                            Text("Ends at \(AwakeModule.timeFormatter.string(from: end))").foregroundStyle(.secondary)
                        }
                    }
                    Spacer()
                    if module.mode != .off { Button("Turn off") { module.activate(.off) } }
                }
                if let e = module.lastError { Text(e).font(.caption).foregroundStyle(.red) }
            }
            SettingsSection(title: "Start") {
                SettingRow(label: "Indefinitely") { Button("Keep awake") { module.activate(.indefinite) } }
                SettingRow(label: "For a duration") {
                    HStack {
                        Stepper("\(module.config.durationMinutes) min", value: $module.config.durationMinutes, in: 5...1440, step: 5)
                        Button("Start") { module.activate(.timed) }
                    }
                }
                SettingRow(label: "Until") {
                    HStack {
                        DatePicker("", selection: $untilDate, in: Date()..., displayedComponents: [.date, .hourAndMinute]).labelsHidden()
                        Button("Start") { module.activate(.until, until: untilDate) }
                    }
                }
            }
            SettingsSection(title: "Options") {
                SettingRow(label: "Keep display on", detail: "Off: the screen may sleep but the Mac stays awake.") {
                    Toggle("", isOn: $module.config.keepDisplayOn).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Resume “indefinitely” after relaunch") {
                    Toggle("", isOn: $module.config.persistIndefinite).labelsHidden().toggleStyle(.switch)
                }
            }
            Text("Verify with `pmset -g assertions` — look for “PowerMac Awake”.").font(.caption).foregroundStyle(.secondary)
        }
    }
}
