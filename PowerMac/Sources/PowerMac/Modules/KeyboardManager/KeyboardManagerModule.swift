import AppKit
import Carbon.HIToolbox
import PowerMacCore
import SwiftUI

/// Key remaps via Apple's `hidutil` (no permission needed) and shortcut remaps
/// via a CGEvent tap (needs Accessibility). Off by default: it changes typing.
@MainActor
final class KeyboardManagerModule: ObservableObject, PowerModule {
    let id = "keyboardManager"
    let name = "Keyboard Manager"
    let symbol = "keyboard"
    let summary = "Remap keys (e.g. Caps Lock → Escape) and shortcuts (e.g. ⌃C → ⌘C), globally or for one app, with an emergency pause shortcut."
    let category = ModuleCategory.input
    /// Key remaps use hidutil (no permission); only shortcut remaps need
    /// Accessibility, so that banner is shown in the Shortcuts section when
    /// shortcut remaps exist rather than module-wide.
    let permissions: [PermissionKind] = []
    let defaultEnabled = false

    struct Config: Codable, Equatable {
        var keyRemaps: [KeyRemap] = []
        var shortcutRemaps: [ShortcutRemap] = []
        var allDisabled = false
        var pauseHotkey: Hotkey? = Hotkey(keyCode: kVK_ANSI_K, [.control, .option, .command])
    }

    @Published var config: Config {
        didSet {
            SettingsStore.save(config, key: "keyboardManager.config")
            if oldValue.pauseHotkey != config.pauseHotkey { registerHotkey() }
            apply()
        }
    }
    @Published private(set) var hidStatus: (text: String, isError: Bool)?
    @Published private(set) var tapStatus: (text: String, isError: Bool)?
    @Published private(set) var isRunning = false

    private let tapState = KeyboardTapState()
    private var tap: CFMachPort?
    private var tapSource: CFRunLoopSource?
    private var lastAppliedHIDJSON: String?
    private var wakeObserver: NSObjectProtocol?
    private var activateObserver: NSObjectProtocol?
    private var retryTimer: Timer?

    /// Serial queue so hidutil calls never block the main thread (which also runs
    /// the event tap and every hotkey, incl. the emergency pause) and stay ordered.
    private let hidQueue = DispatchQueue(label: "com.powermac.keyboardManager.hidutil")
    private var hidGeneration = 0
    private static let appliedMarkerKey = "keyboardManager.hidApplied"

    init() {
        config = SettingsStore.load(Config.self, key: "keyboardManager.config") ?? Config()
        cleanUpAfterUncleanExit()
    }

    /// hidutil mappings outlive the process. If the last run set mappings and never
    /// cleared them (crash / force quit) and the module is now disabled, clear them so
    /// typing returns to normal. When the module is enabled, start() re-applies anyway.
    private func cleanUpAfterUncleanExit() {
        guard SettingsStore.load(Bool.self, key: Self.appliedMarkerKey) == true else { return }
        let enabled = SettingsStore.load(Bool.self, key: "module.\(id).enabled") ?? defaultEnabled
        guard !enabled else { return }
        hidQueue.async {
            let err = Self.runHIDUtil(HIDUtilPayload.clearJSON)
            DispatchQueue.main.async {
                if let err { Log.errorPublic("keyboardManager: crash cleanup failed: \(err)") }
                else {
                    SettingsStore.save(false, key: Self.appliedMarkerKey)
                    Log.infoPublic("keyboardManager: cleared key remaps left by an unclean exit")
                }
            }
        }
    }

    // MARK: Lifecycle

    func start() {
        guard !isRunning else { return }
        isRunning = true
        registerHotkey()
        let wsc = NSWorkspace.shared.notificationCenter
        // hidutil mappings can be reset by sleep/wake on some systems; re-apply.
        wakeObserver = wsc.addObserver(forName: NSWorkspace.didWakeNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.lastAppliedHIDJSON = nil; self?.apply() }
        }
        activateObserver = wsc.addObserver(forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main) { [weak self] note in
            let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
            MainActor.assumeIsolated { self?.tapState.frontBundleID = app?.bundleIdentifier }
        }
        tapState.frontBundleID = NSWorkspace.shared.frontmostApplication?.bundleIdentifier
        lastAppliedHIDJSON = nil
        apply()
    }

    func stop() {
        guard isRunning else { return }
        isRunning = false
        HotkeyManager.shared.unregister(id: id)
        let wsc = NSWorkspace.shared.notificationCenter
        if let wakeObserver { wsc.removeObserver(wakeObserver) }
        if let activateObserver { wsc.removeObserver(activateObserver) }
        wakeObserver = nil
        activateObserver = nil
        retryTimer?.invalidate()
        retryTimer = nil
        removeTap()
        // Only clear if we set something, so we don't wipe another tool's mappings needlessly.
        hidGeneration += 1  // drop any in-flight apply result
        if lastAppliedHIDJSON != nil && lastAppliedHIDJSON != HIDUtilPayload.clearJSON {
            // Synchronous on purpose: at quit this must finish before the process exits.
            // Waits behind any queued apply so the clear is the last mapping written.
            let err = hidQueue.sync { Self.runHIDUtil(HIDUtilPayload.clearJSON) }
            if err == nil { SettingsStore.save(false, key: Self.appliedMarkerKey) }
        }
        lastAppliedHIDJSON = nil
        hidStatus = nil
        tapStatus = nil
    }

    /// True when macOS refused the emergency-pause shortcut (another app owns it).
    @Published private(set) var pauseHotkeyRejected = false

    private func registerHotkey() {
        guard isRunning else { return }
        let ok = HotkeyManager.shared.register(id: id, hotkey: config.pauseHotkey) { [weak self] in self?.togglePause() }
        pauseHotkeyRejected = !ok
        if !ok { HUD.show("Emergency pause shortcut is taken — choose another", symbol: "exclamationmark.triangle.fill") }
    }

    /// Key remaps that would make the emergency pause shortcut impossible to press.
    var remapsBlockingPause: [KeyRemap] {
        guard let pause = pauseCombo else { return [] }
        var blocked: Set<UInt16> = [pause.keyCode]
        if pause.modifiers.contains(.command) { blocked.formUnion([0x37, 0x36]) }
        if pause.modifiers.contains(.option) { blocked.formUnion([0x3A, 0x3D]) }
        if pause.modifiers.contains(.control) { blocked.formUnion([0x3B, 0x3E]) }
        if pause.modifiers.contains(.shift) { blocked.formUnion([0x38, 0x3C]) }
        return config.keyRemaps.filter { $0.enabled && $0.fromKeyCode != $0.toKeyCode && blocked.contains($0.fromKeyCode) }
    }

    func togglePause() {
        config.allDisabled.toggle()
        HUD.show(config.allDisabled ? "Keyboard remaps paused" : "Keyboard remaps resumed",
                 symbol: config.allDisabled ? "pause.circle.fill" : "play.circle.fill")
    }

    var quickActions: [QuickAction] {
        [QuickAction(title: config.allDisabled ? "Resume Remaps" : "Pause Remaps", symbol: "pause.circle") { [weak self] in self?.togglePause() }]
    }
    var shortcuts: [ShortcutInfo] { [ShortcutInfo(title: "Pause / resume keyboard remaps", hotkey: config.pauseHotkey)] }

    func makeSettingsView() -> AnyView { AnyView(KeyboardManagerSettingsView(module: self)) }

    /// While a picker records a key, remapping must not alter what is recorded.
    /// Recording is bounded: it ends automatically after 15 s or when PowerMac loses
    /// focus, so remaps and hotkeys (incl. the emergency pause) can't stay suspended.
    func setRecording(_ on: Bool) {
        tapState.suspended = on
        HotkeyManager.shared.isSuspended = on
        recordingWatchdog?.cancel()
        recordingWatchdog = nil
        if let o = resignObserver { NotificationCenter.default.removeObserver(o); resignObserver = nil }
        guard on else { return }
        let work = DispatchWorkItem { [weak self] in self?.setRecording(false) }
        recordingWatchdog = work
        DispatchQueue.main.asyncAfter(deadline: .now() + 15, execute: work)
        resignObserver = NotificationCenter.default.addObserver(forName: NSApplication.didResignActiveNotification, object: nil, queue: .main) { [weak self] _ in
            MainActor.assumeIsolated { self?.setRecording(false) }
        }
    }
    private var recordingWatchdog: DispatchWorkItem?
    private var resignObserver: NSObjectProtocol?

    var pauseCombo: KeyCombo? {
        guard let h = config.pauseHotkey else { return nil }
        var m: ShortcutModifiers = []
        if h.modifiers & UInt32(cmdKey) != 0 { m.insert(.command) }
        if h.modifiers & UInt32(optionKey) != 0 { m.insert(.option) }
        if h.modifiers & UInt32(controlKey) != 0 { m.insert(.control) }
        if h.modifiers & UInt32(shiftKey) != 0 { m.insert(.shift) }
        return KeyCombo(keyCode: UInt16(h.keyCode), modifiers: m)
    }

    // MARK: Apply

    private func apply() {
        guard isRunning else { return }
        applyKeys()
        applyShortcuts()
    }

    private func applyKeys() {
        let enabled = config.keyRemaps.filter { $0.enabled && $0.fromKeyCode != $0.toKeyCode }
        let json: String
        if config.allDisabled || enabled.isEmpty {
            // Nothing to apply: only clear if we previously set mappings.
            guard let last = lastAppliedHIDJSON, last != HIDUtilPayload.clearJSON else {
                hidStatus = config.allDisabled && !enabled.isEmpty ? ("Paused.", false) : nil
                return
            }
            json = HIDUtilPayload.clearJSON
        } else {
            do { json = try HIDUtilPayload.json(config.keyRemaps) } catch {
                hidStatus = ("Could not build key mapping: \(error)", true)
                Log.error("keyboardManager: \(error)")
                return
            }
        }
        guard json != lastAppliedHIDJSON else { return }
        hidGeneration += 1
        let generation = hidGeneration
        let count = enabled.count
        lastAppliedHIDJSON = json  // optimistic; reset below on failure so the next apply retries
        hidQueue.async { [weak self] in
            let err = Self.runHIDUtil(json)
            DispatchQueue.main.async {
                MainActor.assumeIsolated {
                    guard let self, generation == self.hidGeneration, self.isRunning else { return }
                    self.finishHIDApply(json: json, count: count, error: err)
                }
            }
        }
    }

    private func finishHIDApply(json: String, count: Int, error err: String?) {
        if let err {
            hidStatus = ("hidutil failed: \(err)", true)
            Log.error("keyboardManager: hidutil failed: \(err)")
            lastAppliedHIDJSON = nil
            return
        }
        let isClear = json == HIDUtilPayload.clearJSON
        SettingsStore.save(!isClear, key: Self.appliedMarkerKey)
        hidStatus = isClear ? (config.allDisabled ? ("Paused.", false) : nil)
                            : ("\(count) key remap\(count == 1 ? "" : "s") active.", false)
    }

    /// Runs `/usr/bin/hidutil property --set <json>`; returns an error string or nil.
    /// Synchronous with a short timeout: hidutil returns in milliseconds, and stop()
    /// must finish clearing before the app quits.
    nonisolated private static func runHIDUtil(_ json: String) -> String? {
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/hidutil")
        p.arguments = ["property", "--set", json]
        let errPipe = Pipe()
        p.standardError = errPipe
        p.standardOutput = FileHandle.nullDevice
        let done = DispatchSemaphore(value: 0)
        p.terminationHandler = { _ in done.signal() }
        do { try p.run() } catch { return error.localizedDescription }
        if done.wait(timeout: .now() + 3) == .timedOut {
            p.terminate()
            return "timed out"
        }
        guard p.terminationStatus == 0 else {
            let data = errPipe.fileHandleForReading.readDataToEndOfFile()
            let msg = String(decoding: data.prefix(300), as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            return msg.isEmpty ? "exit status \(p.terminationStatus)" : msg
        }
        return nil
    }

    private func applyShortcuts() {
        let lookup = ShortcutLookup(config.shortcutRemaps)
        tapState.lookup = lookup
        tapState.paused = config.allDisabled
        tapState.held.removeAll()
        // Never install a tap we don't need: an idle tap still sits in every keystroke's path.
        guard !lookup.isEmpty, !config.allDisabled else {
            removeTap()
            retryTimer?.invalidate(); retryTimer = nil
            tapStatus = config.allDisabled && !lookup.isEmpty ? ("Paused.", false) : nil
            return
        }
        if tap == nil { installTap() }
    }

    private func installTap() {
        guard tap == nil else { return }
        guard PermissionKind.accessibility.isGranted else {
            tapStatus = ("Shortcut remaps need the Accessibility permission.", true)
            scheduleRetry()
            return
        }
        let mask = (1 << CGEventType.keyDown.rawValue) | (1 << CGEventType.keyUp.rawValue)
        let refcon = Unmanaged.passUnretained(tapState).toOpaque()
        guard let port = CGEvent.tapCreate(tap: .cgSessionEventTap, place: .headInsertEventTap, options: .defaultTap,
                                           eventsOfInterest: CGEventMask(mask), callback: keyboardManagerTapCallback, userInfo: refcon) else {
            tapStatus = ("Could not install the keyboard event tap. Re-grant Accessibility and try again.", true)
            Log.error("keyboardManager: CGEvent.tapCreate failed")
            scheduleRetry()
            return
        }
        let src = CFMachPortCreateRunLoopSource(kCFAllocatorDefault, port, 0)
        CFRunLoopAddSource(CFRunLoopGetMain(), src, .commonModes)
        CGEvent.tapEnable(tap: port, enable: true)
        tap = port
        tapSource = src
        tapState.tap = port
        retryTimer?.invalidate(); retryTimer = nil
        let n = config.shortcutRemaps.filter(\.enabled).count
        tapStatus = ("\(n) shortcut remap\(n == 1 ? "" : "s") active.", false)
        Log.info("keyboardManager: event tap installed")
    }

    private func scheduleRetry() {
        guard retryTimer == nil else { return }
        retryTimer = Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated {
                guard let self, self.isRunning, self.tap == nil else { self?.retryTimer?.invalidate(); self?.retryTimer = nil; return }
                if PermissionKind.accessibility.isGranted { self.installTap() }
            }
        }
    }

    private func removeTap() {
        if let tap { CGEvent.tapEnable(tap: tap, enable: false); CFMachPortInvalidate(tap) }
        if let tapSource { CFRunLoopRemoveSource(CFRunLoopGetMain(), tapSource, .commonModes) }
        tap = nil
        tapSource = nil
        tapState.tap = nil
        tapState.held.removeAll()
    }
}

/// State read by the tap callback. The tap's run-loop source is on the main
/// run loop, so the callback and all mutations happen on the main thread.
final class KeyboardTapState {
    var lookup = ShortcutLookup([])
    var paused = false
    var suspended = false
    var frontBundleID: String?
    var tap: CFMachPort?
    /// Source key → target for keys whose keyDown was remapped, so the matching
    /// keyUp is remapped too even if the modifiers were released first.
    var held: [UInt16: KeyCombo] = [:]
    let source = CGEventSource(stateID: .privateState)
    /// Marks events we post so we never remap our own output.
    static let marker: Int64 = 0x504D_4B4D // "PMKM"
}

private let relevantFlags: CGEventFlags = [.maskCommand, .maskAlternate, .maskControl, .maskShift]

private func keyboardManagerTapCallback(proxy: CGEventTapProxy, type: CGEventType, event: CGEvent,
                                        refcon: UnsafeMutableRawPointer?) -> Unmanaged<CGEvent>? {
    guard let refcon else { return Unmanaged.passUnretained(event) }
    let state = Unmanaged<KeyboardTapState>.fromOpaque(refcon).takeUnretainedValue()
    if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
        if let t = state.tap { CGEvent.tapEnable(tap: t, enable: true) }
        return Unmanaged.passUnretained(event)
    }
    guard type == .keyDown || type == .keyUp, !state.paused, !state.suspended, !state.lookup.isEmpty,
          event.getIntegerValueField(.eventSourceUserData) != KeyboardTapState.marker else {
        return Unmanaged.passUnretained(event)
    }
    let code = UInt16(truncatingIfNeeded: event.getIntegerValueField(.keyboardEventKeycode))
    let target: KeyCombo
    if type == .keyUp, let held = state.held.removeValue(forKey: code) {
        target = held
    } else {
        var mods: ShortcutModifiers = []
        let f = event.flags
        if f.contains(.maskCommand) { mods.insert(.command) }
        if f.contains(.maskAlternate) { mods.insert(.option) }
        if f.contains(.maskControl) { mods.insert(.control) }
        if f.contains(.maskShift) { mods.insert(.shift) }
        guard let t = state.lookup.target(for: KeyCombo(keyCode: code, modifiers: mods), bundleID: state.frontBundleID) else {
            return Unmanaged.passUnretained(event)
        }
        target = t
        if type == .keyDown { state.held[code] = t }
    }
    var flags = event.flags.subtracting(relevantFlags)
    if target.modifiers.contains(.command) { flags.insert(.maskCommand) }
    if target.modifiers.contains(.option) { flags.insert(.maskAlternate) }
    if target.modifiers.contains(.control) { flags.insert(.maskControl) }
    if target.modifiers.contains(.shift) { flags.insert(.maskShift) }
    // A fresh event gets its characters computed for the new key; editing the
    // keycode in place would keep the original characters, which apps read.
    if let new = CGEvent(keyboardEventSource: state.source, virtualKey: CGKeyCode(target.keyCode), keyDown: type == .keyDown) {
        new.flags = flags
        new.setIntegerValueField(.keyboardEventAutorepeat, value: event.getIntegerValueField(.keyboardEventAutorepeat))
        new.setIntegerValueField(.eventSourceUserData, value: KeyboardTapState.marker)
        new.tapPostEvent(proxy)
        return nil
    }
    event.setIntegerValueField(.keyboardEventKeycode, value: Int64(target.keyCode))
    event.flags = flags
    return Unmanaged.passUnretained(event)
}

// MARK: - Settings UI

private struct KeyboardManagerSettingsView: View {
    @ObservedObject var module: KeyboardManagerModule

    var body: some View {
        let keyIssues = RemapValidation.keyIssues(module.config.keyRemaps)
        let shortcutIssues = RemapValidation.shortcutIssues(module.config.shortcutRemaps, keyRemaps: module.config.keyRemaps,
                                                            pauseHotkey: module.pauseCombo)
        VStack(alignment: .leading, spacing: 18) {
            SettingsSection(title: "General") {
                SettingRow(label: "Disable all remaps", detail: "Turns every key and shortcut remap off without deleting them.") {
                    Toggle("", isOn: $module.config.allDisabled).labelsHidden().toggleStyle(.switch)
                }
                SettingRow(label: "Emergency pause shortcut", detail: "Toggles “Disable all” from anywhere.") {
                    HotkeyRecorder(hotkey: $module.config.pauseHotkey)
                }
                if module.pauseHotkeyRejected {
                    Label("macOS refused this shortcut (another app uses it). Choose a different one.", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption).foregroundStyle(.orange)
                }
                if module.config.pauseHotkey == nil && (!module.config.keyRemaps.isEmpty || !module.config.shortcutRemaps.isEmpty) {
                    Label("No emergency pause shortcut is set. If a remap makes typing difficult, use the menu-bar “Pause Remaps” item.", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption).foregroundStyle(.orange)
                }
                if !module.remapsBlockingPause.isEmpty {
                    Label("Some key remaps change a key used by the emergency pause shortcut, so it may no longer be pressable.", systemImage: "exclamationmark.triangle.fill")
                        .font(.caption).foregroundStyle(.orange)
                }
                Text("If PowerMac quits unexpectedly, key remaps stay active until logout. Clear them with: hidutil property --set '{\"UserKeyMapping\":[]}'")
                    .font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                if !module.isRunning {
                    Label("Keyboard Manager is turned off. Enable it to apply these remaps.", systemImage: "info.circle")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }

            SettingsSection(title: "Keys",
                            footer: "Applied system-wide with Apple’s hidutil (no permission needed). This replaces any key mappings set by other tools with hidutil (e.g. a Caps Lock remap from another app). Mappings last until you turn this off, log out or restart.") {
                if module.config.keyRemaps.isEmpty {
                    Text("No key remaps. Example: Caps Lock → Escape.").foregroundStyle(.secondary)
                }
                ForEach($module.config.keyRemaps) { $r in
                    HStack(spacing: 8) {
                        Toggle("", isOn: $r.enabled).labelsHidden()
                        KeyPicker(keyCode: $r.fromKeyCode, module: module)
                        Image(systemName: "arrow.right").foregroundStyle(.secondary)
                        KeyPicker(keyCode: $r.toKeyCode, module: module)
                        IssueBadge(issues: keyIssues.filter { $0.ids.contains(r.id) })
                        Spacer()
                        Button { module.config.keyRemaps.removeAll { $0.id == r.id } } label: { Image(systemName: "minus.circle") }
                            .buttonStyle(.borderless).help("Delete this remap")
                    }
                }
                HStack {
                    Button { module.config.keyRemaps.append(KeyRemap(from: UInt16(kVK_CapsLock), to: UInt16(kVK_Escape))) } label: {
                        Label("Add key remap", systemImage: "plus")
                    }
                    Spacer()
                    StatusText(status: module.hidStatus)
                }
            }

            SettingsSection(title: "Shortcuts",
                            footer: "Applied with a keyboard event tap, which needs the Accessibility permission. App-specific remaps win over “All apps”. Remaps are not chained.") {
                if !module.config.shortcutRemaps.isEmpty { PermissionBanner(kind: .accessibility) }
                if module.config.shortcutRemaps.isEmpty {
                    Text("No shortcut remaps. Example: ⌃C → ⌘C in Terminal.").foregroundStyle(.secondary)
                }
                ForEach($module.config.shortcutRemaps) { $r in
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(spacing: 8) {
                            Toggle("", isOn: $r.enabled).labelsHidden()
                            ComboRecorder(combo: $r.from, module: module)
                            Image(systemName: "arrow.right").foregroundStyle(.secondary)
                            ComboRecorder(combo: $r.to, module: module)
                            IssueBadge(issues: shortcutIssues.filter { $0.ids.contains(r.id) })
                            Spacer()
                            Button { module.config.shortcutRemaps.removeAll { $0.id == r.id } } label: { Image(systemName: "minus.circle") }
                                .buttonStyle(.borderless).help("Delete this remap")
                        }
                        AppScopePicker(bundleID: $r.bundleID).padding(.leading, 28)
                    }
                    Divider()
                }
                HStack {
                    Button {
                        module.config.shortcutRemaps.append(ShortcutRemap(from: KeyCombo(keyCode: UInt16(kVK_ANSI_C), modifiers: [.control]),
                                                                          to: KeyCombo(keyCode: UInt16(kVK_ANSI_C), modifiers: [.command])))
                    } label: { Label("Add shortcut remap", systemImage: "plus") }
                    Spacer()
                    StatusText(status: module.tapStatus)
                }
            }

            let all = (keyIssues + shortcutIssues).filter { $0.severity >= .warning }
            if !all.isEmpty {
                SettingsSection(title: "Conflicts & warnings") {
                    ForEach(Array(Set(all.map(\.message))).sorted(), id: \.self) { m in
                        let sev = all.first { $0.message == m }?.severity ?? .warning
                        Label(m, systemImage: sev == .error ? "xmark.octagon.fill" : "exclamationmark.triangle.fill")
                            .font(.caption).foregroundStyle(sev == .error ? Color.red : Color.orange)
                    }
                }
            }
        }
    }
}

private struct StatusText: View {
    let status: (text: String, isError: Bool)?
    var body: some View {
        if let s = status { Text(s.text).font(.caption).foregroundStyle(s.isError ? Color.red : Color.secondary) }
    }
}

private struct IssueBadge: View {
    let issues: [RemapIssue]
    var body: some View {
        if let worst = issues.max(by: { $0.severity < $1.severity }) {
            Image(systemName: worst.severity == .error ? "xmark.octagon.fill" : worst.severity == .warning ? "exclamationmark.triangle.fill" : "info.circle")
                .foregroundStyle(worst.severity == .error ? Color.red : worst.severity == .warning ? Color.orange : Color.secondary)
                .help(issues.map(\.message).joined(separator: "\n"))
        }
    }
}

/// Click "Record" and press a key (modifier keys and Caps Lock included), or
/// pick from the menu of special keys.
private struct KeyPicker: View {
    @Binding var keyCode: UInt16
    let module: KeyboardManagerModule
    @State private var recording = false
    @State private var monitor: Any?

    var body: some View {
        HStack(spacing: 2) {
            Button(action: toggle) {
                Text(recording ? "Press a key…" : KeyTable.name(keyCode: keyCode))
                    .frame(minWidth: 110)
                    .foregroundStyle(recording ? Color.accentColor : .primary)
            }
            .help("Click, then press the key. Click again to cancel.")
            Menu {
                Section("Special keys") {
                    ForEach(KeyTable.specialKeyCodes, id: \.self) { c in
                        Button(KeyTable.name(keyCode: c)) { stop(); keyCode = c }
                    }
                }
                Menu("All keys") {
                    ForEach(KeyTable.all, id: \.keyCode) { k in
                        Button(k.name) { stop(); keyCode = k.keyCode }
                    }
                }
            } label: { Image(systemName: "chevron.down") }
                .menuStyle(.borderlessButton).menuIndicator(.hidden).frame(width: 22)
        }
        .onDisappear(perform: stop)
    }

    private func toggle() { recording ? stop() : startRecording() }

    private func startRecording() {
        recording = true
        module.setRecording(true)
        monitor = NSEvent.addLocalMonitorForEvents(matching: [.keyDown, .flagsChanged]) { event in
            let code = event.keyCode
            if event.type == .flagsChanged {
                // Ignore releases: a modifier press sets its flag (Caps Lock toggles, so accept both).
                let pressed = !event.modifierFlags.intersection([.command, .option, .control, .shift, .function]).isEmpty
                guard pressed || code == UInt16(kVK_CapsLock) else { return nil }
            }
            if KeyTable.info(keyCode: code) != nil { keyCode = code }
            stop()
            return nil
        }
    }

    private func stop() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
        if recording { module.setRecording(false) }
        recording = false
    }
}

/// Records a key combination (any key, any modifiers).
private struct ComboRecorder: View {
    @Binding var combo: KeyCombo
    let module: KeyboardManagerModule
    @State private var recording = false
    @State private var monitor: Any?

    var body: some View {
        Button(action: toggle) {
            Text(recording ? "Type shortcut…" : combo.display)
                .frame(minWidth: 110)
                .foregroundStyle(recording ? Color.accentColor : .primary)
        }
        .help("Click, then press the key combination. Click again to cancel.")
        .onDisappear(perform: stop)
    }

    private func toggle() { recording ? stop() : startRecording() }

    private func startRecording() {
        recording = true
        module.setRecording(true)
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            let f = event.modifierFlags
            var m: ShortcutModifiers = []
            if f.contains(.command) { m.insert(.command) }
            if f.contains(.option) { m.insert(.option) }
            if f.contains(.control) { m.insert(.control) }
            if f.contains(.shift) { m.insert(.shift) }
            if KeyTable.info(keyCode: event.keyCode) != nil { combo = KeyCombo(keyCode: event.keyCode, modifiers: m) }
            stop()
            return nil
        }
    }

    private func stop() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
        if recording { module.setRecording(false) }
        recording = false
    }
}

/// "All apps" or a bundle ID, chosen from running apps or typed.
private struct AppScopePicker: View {
    @Binding var bundleID: String?
    @State private var draft = ""
    @State private var error: String?

    private var runningApps: [(name: String, id: String)] {
        let apps = NSWorkspace.shared.runningApplications.filter { $0.activationPolicy == .regular }
        var seen = Set<String>()
        return apps.compactMap { a -> (String, String)? in
            guard let id = a.bundleIdentifier, seen.insert(id).inserted else { return nil }
            return (a.localizedName ?? id, id)
        }.sorted { $0.0.localizedCaseInsensitiveCompare($1.0) == .orderedAscending }
    }

    var body: some View {
        HStack(spacing: 6) {
            Text("In:").font(.caption).foregroundStyle(.secondary)
            Menu(bundleID ?? "All apps") {
                Button("All apps") { bundleID = nil; draft = ""; error = nil }
                Divider()
                ForEach(runningApps, id: \.id) { app in
                    Button("\(app.name) (\(app.id))") { bundleID = app.id; draft = app.id; error = nil }
                }
            }.frame(maxWidth: 260)
            TextField("or bundle ID", text: $draft).textFieldStyle(.roundedBorder).frame(width: 180).font(.caption)
                .onSubmit {
                    let s = draft.trimmingCharacters(in: .whitespacesAndNewlines)
                    if s.isEmpty { bundleID = nil; error = nil }
                    else if RemapValidation.isValidBundleID(s) { bundleID = s; error = nil }
                    else { error = "Invalid bundle ID" }
                }
            if let error { Text(error).font(.caption).foregroundStyle(.red) }
        }
        .onAppear { draft = bundleID ?? "" }
    }
}
