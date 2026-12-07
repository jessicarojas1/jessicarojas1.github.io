import Foundation

// MARK: - Key table

/// One physical key: macOS virtual keycode (Carbon kVK_*) and its HID usage.
public struct KeyInfo: Equatable, Hashable {
    public let keyCode: UInt16
    /// Full hidutil value: (usagePage << 32) | usage. Keyboard page 0x07 for
    /// normal keys, Apple vendor top-case page 0xFF for Fn.
    public let hidUsage: UInt64
    public let name: String
    public let isModifier: Bool
}

public enum KeyTable {
    public static let keyboardPage: UInt64 = 0x7_0000_0000
    public static let appleTopCasePage: UInt64 = 0xFF_0000_0000

    private static func k(_ code: UInt16, _ usage: UInt64, _ name: String, mod: Bool = false, page: UInt64 = keyboardPage) -> KeyInfo {
        KeyInfo(keyCode: code, hidUsage: page | usage, name: name, isModifier: mod)
    }

    /// Full US ANSI layout + ISO section key, modifiers (left/right), Fn,
    /// Caps Lock, F1–F20, arrows, navigation cluster, keypad.
    public static let all: [KeyInfo] = [
        k(0x00, 0x04, "A"), k(0x0B, 0x05, "B"), k(0x08, 0x06, "C"), k(0x02, 0x07, "D"), k(0x0E, 0x08, "E"),
        k(0x03, 0x09, "F"), k(0x05, 0x0A, "G"), k(0x04, 0x0B, "H"), k(0x22, 0x0C, "I"), k(0x26, 0x0D, "J"),
        k(0x28, 0x0E, "K"), k(0x25, 0x0F, "L"), k(0x2E, 0x10, "M"), k(0x2D, 0x11, "N"), k(0x1F, 0x12, "O"),
        k(0x23, 0x13, "P"), k(0x0C, 0x14, "Q"), k(0x0F, 0x15, "R"), k(0x01, 0x16, "S"), k(0x11, 0x17, "T"),
        k(0x20, 0x18, "U"), k(0x09, 0x19, "V"), k(0x0D, 0x1A, "W"), k(0x07, 0x1B, "X"), k(0x10, 0x1C, "Y"),
        k(0x06, 0x1D, "Z"),
        k(0x12, 0x1E, "1"), k(0x13, 0x1F, "2"), k(0x14, 0x20, "3"), k(0x15, 0x21, "4"), k(0x17, 0x22, "5"),
        k(0x16, 0x23, "6"), k(0x1A, 0x24, "7"), k(0x1C, 0x25, "8"), k(0x19, 0x26, "9"), k(0x1D, 0x27, "0"),
        k(0x24, 0x28, "Return"), k(0x35, 0x29, "Escape"), k(0x33, 0x2A, "Delete (Backspace)"), k(0x30, 0x2B, "Tab"),
        k(0x31, 0x2C, "Space"), k(0x1B, 0x2D, "-"), k(0x18, 0x2E, "="), k(0x21, 0x2F, "["), k(0x1E, 0x30, "]"),
        k(0x2A, 0x31, "\\"), k(0x29, 0x33, ";"), k(0x27, 0x34, "'"), k(0x32, 0x35, "`"), k(0x2B, 0x36, ","),
        k(0x2F, 0x37, "."), k(0x2C, 0x38, "/"), k(0x0A, 0x64, "§ (ISO section)"),
        k(0x39, 0x39, "Caps Lock", mod: true),
        k(0x7A, 0x3A, "F1"), k(0x78, 0x3B, "F2"), k(0x63, 0x3C, "F3"), k(0x76, 0x3D, "F4"), k(0x60, 0x3E, "F5"),
        k(0x61, 0x3F, "F6"), k(0x62, 0x40, "F7"), k(0x64, 0x41, "F8"), k(0x65, 0x42, "F9"), k(0x6D, 0x43, "F10"),
        k(0x67, 0x44, "F11"), k(0x6F, 0x45, "F12"), k(0x69, 0x68, "F13"), k(0x6B, 0x69, "F14"), k(0x71, 0x6A, "F15"),
        k(0x6A, 0x6B, "F16"), k(0x40, 0x6C, "F17"), k(0x4F, 0x6D, "F18"), k(0x50, 0x6E, "F19"), k(0x5A, 0x6F, "F20"),
        k(0x72, 0x49, "Help / Insert"), k(0x73, 0x4A, "Home"), k(0x74, 0x4B, "Page Up"), k(0x75, 0x4C, "Forward Delete"),
        k(0x77, 0x4D, "End"), k(0x79, 0x4E, "Page Down"),
        k(0x7C, 0x4F, "Right Arrow"), k(0x7B, 0x50, "Left Arrow"), k(0x7D, 0x51, "Down Arrow"), k(0x7E, 0x52, "Up Arrow"),
        k(0x47, 0x53, "Keypad Clear"), k(0x4B, 0x54, "Keypad /"), k(0x43, 0x55, "Keypad *"), k(0x4E, 0x56, "Keypad -"),
        k(0x45, 0x57, "Keypad +"), k(0x4C, 0x58, "Keypad Enter"), k(0x53, 0x59, "Keypad 1"), k(0x54, 0x5A, "Keypad 2"),
        k(0x55, 0x5B, "Keypad 3"), k(0x56, 0x5C, "Keypad 4"), k(0x57, 0x5D, "Keypad 5"), k(0x58, 0x5E, "Keypad 6"),
        k(0x59, 0x5F, "Keypad 7"), k(0x5B, 0x60, "Keypad 8"), k(0x5C, 0x61, "Keypad 9"), k(0x52, 0x62, "Keypad 0"),
        k(0x41, 0x63, "Keypad ."), k(0x51, 0x67, "Keypad ="), k(0x6E, 0x65, "Context Menu"),
        k(0x3B, 0xE0, "Left Control", mod: true), k(0x38, 0xE1, "Left Shift", mod: true),
        k(0x3A, 0xE2, "Left Option", mod: true), k(0x37, 0xE3, "Left Command", mod: true),
        k(0x3E, 0xE4, "Right Control", mod: true), k(0x3C, 0xE5, "Right Shift", mod: true),
        k(0x3D, 0xE6, "Right Option", mod: true), k(0x36, 0xE7, "Right Command", mod: true),
        k(0x3F, 0x03, "Fn", mod: true, page: appleTopCasePage),
    ]

    private static let byKeyCode: [UInt16: KeyInfo] = Dictionary(all.map { ($0.keyCode, $0) }, uniquingKeysWith: { a, _ in a })
    private static let byHID: [UInt64: KeyInfo] = Dictionary(all.map { ($0.hidUsage, $0) }, uniquingKeysWith: { a, _ in a })

    public static func info(keyCode: UInt16) -> KeyInfo? { byKeyCode[keyCode] }
    public static func info(hidUsage: UInt64) -> KeyInfo? { byHID[hidUsage] }
    public static func hidUsage(forKeyCode c: UInt16) -> UInt64? { byKeyCode[c]?.hidUsage }
    public static func keyCode(forHIDUsage u: UInt64) -> UInt16? { byHID[u]?.keyCode }
    public static func name(keyCode: UInt16) -> String { byKeyCode[keyCode]?.name ?? "Key \(keyCode)" }

    /// Keys offered in the "special keys" dropdown (hard or impossible to record by pressing).
    public static let specialKeyCodes: [UInt16] = [0x39, 0x35, 0x3F, 0x36, 0x37, 0x3D, 0x3A, 0x3E, 0x3B, 0x3C, 0x38,
                                                   0x75, 0x72, 0x73, 0x77, 0x74, 0x79, 0x6E, 0x0A, 0x69, 0x6B, 0x71]
}

// MARK: - Models

/// Single key → single key, applied system-wide with hidutil.
public struct KeyRemap: Codable, Hashable, Identifiable {
    public var id: UUID
    public var enabled: Bool
    public var fromKeyCode: UInt16
    public var toKeyCode: UInt16

    public init(id: UUID = UUID(), enabled: Bool = true, from: UInt16, to: UInt16) {
        self.id = id
        self.enabled = enabled
        self.fromKeyCode = from
        self.toKeyCode = to
    }
}

public struct ShortcutModifiers: OptionSet, Codable, Hashable {
    public let rawValue: UInt8
    public init(rawValue: UInt8) { self.rawValue = rawValue }
    public static let command = ShortcutModifiers(rawValue: 1)
    public static let option = ShortcutModifiers(rawValue: 2)
    public static let control = ShortcutModifiers(rawValue: 4)
    public static let shift = ShortcutModifiers(rawValue: 8)

    public var symbols: String {
        (contains(.control) ? "⌃" : "") + (contains(.option) ? "⌥" : "") + (contains(.shift) ? "⇧" : "") + (contains(.command) ? "⌘" : "")
    }
}

public struct KeyCombo: Codable, Hashable {
    public var keyCode: UInt16
    public var modifiers: ShortcutModifiers
    public init(keyCode: UInt16, modifiers: ShortcutModifiers) { self.keyCode = keyCode; self.modifiers = modifiers }
    public var display: String { modifiers.symbols + KeyTable.name(keyCode: keyCode) }
}

/// Shortcut → shortcut, applied with an event tap, optionally only in one app.
public struct ShortcutRemap: Codable, Hashable, Identifiable {
    public var id: UUID
    public var enabled: Bool
    public var from: KeyCombo
    public var to: KeyCombo
    /// nil = all apps.
    public var bundleID: String?

    public init(id: UUID = UUID(), enabled: Bool = true, from: KeyCombo, to: KeyCombo, bundleID: String? = nil) {
        self.id = id
        self.enabled = enabled
        self.from = from
        self.to = to
        self.bundleID = bundleID
    }
}

// MARK: - hidutil payload

public enum HIDUtilPayload {
    public enum BuildError: Error, Equatable, CustomStringConvertible {
        case unknownKey(UInt16)
        public var description: String {
            switch self { case .unknownKey(let c): return "Key code \(c) has no HID usage mapping." }
        }
    }

    /// The UserKeyMapping array for enabled remaps. Duplicated sources keep the first.
    public static func userKeyMapping(_ remaps: [KeyRemap]) throws -> [[String: UInt64]] {
        var seen = Set<UInt16>()
        var out: [[String: UInt64]] = []
        for r in remaps where r.enabled && r.fromKeyCode != r.toKeyCode {
            guard seen.insert(r.fromKeyCode).inserted else { continue }
            guard let src = KeyTable.hidUsage(forKeyCode: r.fromKeyCode) else { throw BuildError.unknownKey(r.fromKeyCode) }
            guard let dst = KeyTable.hidUsage(forKeyCode: r.toKeyCode) else { throw BuildError.unknownKey(r.toKeyCode) }
            out.append(["HIDKeyboardModifierMappingSrc": src, "HIDKeyboardModifierMappingDst": dst])
        }
        return out
    }

    /// The single JSON argument for `hidutil property --set <json>`.
    /// An empty list clears all user key mappings.
    public static func json(_ remaps: [KeyRemap]) throws -> String {
        let mapping = try userKeyMapping(remaps).map { d in d.mapValues { NSNumber(value: $0) } }
        let data = try JSONSerialization.data(withJSONObject: ["UserKeyMapping": mapping], options: [.sortedKeys])
        return String(decoding: data, as: UTF8.self)
    }

    public static var clearJSON: String { #"{"UserKeyMapping":[]}"# }
}

// MARK: - Validation

public struct RemapIssue: Equatable, Hashable, CustomStringConvertible {
    public enum Severity: Int, Comparable { case info, warning, error
        public static func < (a: Severity, b: Severity) -> Bool { a.rawValue < b.rawValue }
    }
    public let severity: Severity
    public let ids: [UUID]
    public let message: String
    public init(_ severity: Severity, _ ids: [UUID], _ message: String) { self.severity = severity; self.ids = ids; self.message = message }
    public var description: String { message }
}

public enum RemapValidation {
    public static func keyIssues(_ remaps: [KeyRemap]) -> [RemapIssue] {
        var issues: [RemapIssue] = []
        let active = remaps.filter(\.enabled)
        for (from, group) in Dictionary(grouping: active, by: \.fromKeyCode) where group.count > 1 {
            issues.append(.init(.error, group.map(\.id), "\(KeyTable.name(keyCode: from)) is remapped more than once; only the first is applied."))
        }
        for r in active {
            if r.fromKeyCode == r.toKeyCode {
                issues.append(.init(.warning, [r.id], "\(KeyTable.name(keyCode: r.fromKeyCode)) → itself does nothing."))
            }
            if KeyTable.info(keyCode: r.fromKeyCode) == nil || KeyTable.info(keyCode: r.toKeyCode) == nil {
                issues.append(.init(.error, [r.id], "Unsupported key (code \(r.fromKeyCode) or \(r.toKeyCode))."))
            }
        }
        // A printable key remapped away with nothing producing it is legal but often surprising.
        for r in active where r.fromKeyCode != r.toKeyCode {
            let printable = KeyTable.info(keyCode: r.fromKeyCode).map { !$0.isModifier } ?? false
            if printable, r.fromKeyCode != 0x35, !active.contains(where: { $0.toKeyCode == r.fromKeyCode }) {
                issues.append(.init(.info, [r.id], "Nothing types \(KeyTable.name(keyCode: r.fromKeyCode)) any more unless another remap produces it."))
            }
        }
        return issues
    }

    /// `keyRemaps` lets us warn when a shortcut's key is itself remapped at
    /// the HID level (the tap only ever sees the remapped key).
    public static func shortcutIssues(_ remaps: [ShortcutRemap], keyRemaps: [KeyRemap] = [], pauseHotkey: KeyCombo? = nil) -> [RemapIssue] {
        var issues: [RemapIssue] = []
        let active = remaps.filter(\.enabled)
        struct Scope: Hashable { let combo: KeyCombo; let app: String? }
        for (scope, group) in Dictionary(grouping: active, by: { Scope(combo: $0.from, app: $0.bundleID) }) where group.count > 1 {
            issues.append(.init(.error, group.map(\.id), "\(scope.combo.display) is remapped more than once\(scope.app.map { " for \($0)" } ?? ""); only the first is used."))
        }
        let hidSources = Dictionary(keyRemaps.filter(\.enabled).map { ($0.fromKeyCode, $0.toKeyCode) }, uniquingKeysWith: { a, _ in a })
        for r in active {
            if r.from == r.to { issues.append(.init(.warning, [r.id], "\(r.from.display) → itself does nothing.")) }
            if r.from.modifiers.isEmpty && !(KeyTable.info(keyCode: r.from.keyCode)?.name.hasPrefix("F") ?? false) {
                issues.append(.init(.warning, [r.id], "\(r.from.display) has no modifier, so it changes normal typing."))
            }
            if let bid = r.bundleID, !isValidBundleID(bid) {
                issues.append(.init(.error, [r.id], "“\(bid)” is not a valid bundle identifier."))
            }
            if let to = hidSources[r.from.keyCode] {
                issues.append(.init(.warning, [r.id], "\(KeyTable.name(keyCode: r.from.keyCode)) is remapped to \(KeyTable.name(keyCode: to)) under Keys, so this shortcut never fires as written."))
            }
            if let p = pauseHotkey, r.from == p {
                issues.append(.init(.error, [r.id], "\(r.from.display) is the emergency pause shortcut."))
            }
        }
        // Chains are not followed (A→B, B→C does not make A→C); tell the user.
        for r in active where active.contains(where: { $0.id != r.id && $0.from == r.to && ($0.bundleID == nil || $0.bundleID == r.bundleID) }) {
            issues.append(.init(.info, [r.id], "\(r.to.display) is also remapped; remaps are not chained."))
        }
        return issues
    }

    /// Reverse-DNS style: letters, digits, "-", "_" separated by "."; 1–255 chars; no empty components.
    public static func isValidBundleID(_ s: String) -> Bool {
        guard (1...255).contains(s.utf8.count) else { return false }
        let parts = s.split(separator: ".", omittingEmptySubsequences: false)
        return parts.allSatisfy { p in
            !p.isEmpty && p.unicodeScalars.allSatisfy { ("a"..."z").contains($0) || ("A"..."Z").contains($0) || ("0"..."9").contains($0) || $0 == "-" || $0 == "_" }
        }
    }
}

// MARK: - Event-tap lookup

/// Precomputed table so the event-tap callback does one dictionary lookup.
/// App-specific remaps win over global ones; disabled/no-op remaps are dropped;
/// for duplicates the first one in the list wins.
public struct ShortcutLookup {
    private var global: [KeyCombo: KeyCombo] = [:]
    private var perApp: [String: [KeyCombo: KeyCombo]] = [:]

    public init(_ remaps: [ShortcutRemap]) {
        for r in remaps where r.enabled && r.from != r.to {
            if let bid = r.bundleID {
                if perApp[bid]?[r.from] == nil { perApp[bid, default: [:]][r.from] = r.to }
            } else if global[r.from] == nil {
                global[r.from] = r.to
            }
        }
    }

    public var isEmpty: Bool { global.isEmpty && perApp.isEmpty }

    public func target(for combo: KeyCombo, bundleID: String?) -> KeyCombo? {
        if let bid = bundleID, let t = perApp[bid]?[combo] { return t }
        return global[combo]
    }
}
