import AppKit
import Carbon.HIToolbox

/// A global keyboard shortcut. `modifiers` uses Carbon flags (cmdKey, optionKey, …)
/// because RegisterEventHotKey needs them; Carbon hotkeys work without the
/// Accessibility permission.
struct Hotkey: Codable, Equatable, Hashable {
    var keyCode: UInt32
    var modifiers: UInt32

    init(keyCode: UInt32, modifiers: UInt32) {
        self.keyCode = keyCode
        self.modifiers = modifiers
    }

    init(keyCode: Int, _ mods: NSEvent.ModifierFlags) {
        self.init(keyCode: UInt32(keyCode), modifiers: Hotkey.carbonFlags(mods))
    }

    static func carbonFlags(_ f: NSEvent.ModifierFlags) -> UInt32 {
        var m: UInt32 = 0
        if f.contains(.command) { m |= UInt32(cmdKey) }
        if f.contains(.option) { m |= UInt32(optionKey) }
        if f.contains(.control) { m |= UInt32(controlKey) }
        if f.contains(.shift) { m |= UInt32(shiftKey) }
        return m
    }

    var display: String {
        var s = ""
        if modifiers & UInt32(controlKey) != 0 { s += "⌃" }
        if modifiers & UInt32(optionKey) != 0 { s += "⌥" }
        if modifiers & UInt32(shiftKey) != 0 { s += "⇧" }
        if modifiers & UInt32(cmdKey) != 0 { s += "⌘" }
        return s + KeyNames.name(for: Int(keyCode))
    }
}

enum KeyNames {
    private static let special: [Int: String] = [
        kVK_Space: "Space", kVK_Return: "↩", kVK_Tab: "⇥", kVK_Escape: "⎋", kVK_Delete: "⌫",
        kVK_ForwardDelete: "⌦", kVK_LeftArrow: "←", kVK_RightArrow: "→", kVK_UpArrow: "↑",
        kVK_DownArrow: "↓", kVK_Home: "↖", kVK_End: "↘", kVK_PageUp: "⇞", kVK_PageDown: "⇟",
        kVK_F1: "F1", kVK_F2: "F2", kVK_F3: "F3", kVK_F4: "F4", kVK_F5: "F5", kVK_F6: "F6",
        kVK_F7: "F7", kVK_F8: "F8", kVK_F9: "F9", kVK_F10: "F10", kVK_F11: "F11", kVK_F12: "F12",
        kVK_ANSI_A: "A", kVK_ANSI_B: "B", kVK_ANSI_C: "C", kVK_ANSI_D: "D", kVK_ANSI_E: "E",
        kVK_ANSI_F: "F", kVK_ANSI_G: "G", kVK_ANSI_H: "H", kVK_ANSI_I: "I", kVK_ANSI_J: "J",
        kVK_ANSI_K: "K", kVK_ANSI_L: "L", kVK_ANSI_M: "M", kVK_ANSI_N: "N", kVK_ANSI_O: "O",
        kVK_ANSI_P: "P", kVK_ANSI_Q: "Q", kVK_ANSI_R: "R", kVK_ANSI_S: "S", kVK_ANSI_T: "T",
        kVK_ANSI_U: "U", kVK_ANSI_V: "V", kVK_ANSI_W: "W", kVK_ANSI_X: "X", kVK_ANSI_Y: "Y",
        kVK_ANSI_Z: "Z", kVK_ANSI_0: "0", kVK_ANSI_1: "1", kVK_ANSI_2: "2", kVK_ANSI_3: "3",
        kVK_ANSI_4: "4", kVK_ANSI_5: "5", kVK_ANSI_6: "6", kVK_ANSI_7: "7", kVK_ANSI_8: "8",
        kVK_ANSI_9: "9", kVK_ANSI_Minus: "-", kVK_ANSI_Equal: "=", kVK_ANSI_LeftBracket: "[",
        kVK_ANSI_RightBracket: "]", kVK_ANSI_Semicolon: ";", kVK_ANSI_Quote: "'", kVK_ANSI_Comma: ",",
        kVK_ANSI_Period: ".", kVK_ANSI_Slash: "/", kVK_ANSI_Backslash: "\\", kVK_ANSI_Grave: "`",
        kVK_F13: "F13", kVK_F14: "F14", kVK_F15: "F15", kVK_F16: "F16", kVK_F17: "F17",
        kVK_F18: "F18", kVK_F19: "F19", kVK_F20: "F20",
        // Keypad keys are distinct key codes from their main-keyboard twins;
        // label them so a recorded ⌃⌥Keypad/ isn't shown as "Key75".
        kVK_ANSI_Keypad0: "Keypad 0", kVK_ANSI_Keypad1: "Keypad 1", kVK_ANSI_Keypad2: "Keypad 2",
        kVK_ANSI_Keypad3: "Keypad 3", kVK_ANSI_Keypad4: "Keypad 4", kVK_ANSI_Keypad5: "Keypad 5",
        kVK_ANSI_Keypad6: "Keypad 6", kVK_ANSI_Keypad7: "Keypad 7", kVK_ANSI_Keypad8: "Keypad 8",
        kVK_ANSI_Keypad9: "Keypad 9", kVK_ANSI_KeypadDecimal: "Keypad .", kVK_ANSI_KeypadMultiply: "Keypad *",
        kVK_ANSI_KeypadPlus: "Keypad +", kVK_ANSI_KeypadClear: "Keypad Clear", kVK_ANSI_KeypadDivide: "Keypad /",
        kVK_ANSI_KeypadEnter: "Keypad ↩", kVK_ANSI_KeypadMinus: "Keypad -", kVK_ANSI_KeypadEquals: "Keypad =",
    ]
    static func name(for keyCode: Int) -> String { special[keyCode] ?? "Key\(keyCode)" }
}

/// Registers system-wide hotkeys via Carbon's RegisterEventHotKey.
@MainActor
final class HotkeyManager {
    static let shared = HotkeyManager()

    private struct Entry { let ref: EventHotKeyRef; let numericID: UInt32; let handler: () -> Void }
    private var entries: [String: Entry] = [:]
    private var handlersByNumeric: [UInt32: () -> Void] = [:]
    private var nextID: UInt32 = 1
    private var handlerInstalled = false
    /// While the recorder is capturing, hotkeys must not fire.
    var isSuspended = false

    private init() {}

    /// Registers (or re-registers) `hotkey` under `id`. Returns false if macOS
    /// refused it (usually because another app owns the combination).
    @discardableResult
    func register(id: String, hotkey: Hotkey?, handler: @escaping () -> Void) -> Bool {
        unregister(id: id)
        guard let hotkey else { return true }
        installHandlerIfNeeded()
        let numeric = nextID
        nextID += 1
        var ref: EventHotKeyRef?
        let hkID = EventHotKeyID(signature: OSType(0x50574D43) /* 'PWMC' */, id: numeric)
        let status = RegisterEventHotKey(hotkey.keyCode, hotkey.modifiers, hkID, GetApplicationEventTarget(), 0, &ref)
        guard status == noErr, let ref else {
            Log.errorPublic("hotkey \(hotkey.display) for \(id) rejected (OSStatus \(status))")
            return false
        }
        entries[id] = Entry(ref: ref, numericID: numeric, handler: handler)
        handlersByNumeric[numeric] = handler
        return true
    }

    func unregister(id: String) {
        guard let e = entries.removeValue(forKey: id) else { return }
        UnregisterEventHotKey(e.ref)
        handlersByNumeric.removeValue(forKey: e.numericID)
    }

    fileprivate func fire(_ numeric: UInt32) {
        guard !isSuspended, let h = handlersByNumeric[numeric] else { return }
        h()
    }

    private func installHandlerIfNeeded() {
        guard !handlerInstalled else { return }
        handlerInstalled = true
        var spec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        InstallEventHandler(GetApplicationEventTarget(), { _, event, _ -> OSStatus in
            var hkID = EventHotKeyID()
            let err = GetEventParameter(event, EventParamName(kEventParamDirectObject), EventParamType(typeEventHotKeyID),
                                        nil, MemoryLayout<EventHotKeyID>.size, nil, &hkID)
            guard err == noErr else { return err }
            let numeric = hkID.id
            DispatchQueue.main.async { MainActor.assumeIsolated { HotkeyManager.shared.fire(numeric) } }
            return noErr
        }, 1, &spec, nil, nil)
    }
}
