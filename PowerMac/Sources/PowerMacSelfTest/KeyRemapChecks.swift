import Foundation
import PowerMacCore

func runKeyRemapChecks(_ t: inout Checker) {
    t.suite = "KeyRemap"

    // Table integrity
    let codes = KeyTable.all.map(\.keyCode)
    let usages = KeyTable.all.map(\.hidUsage)
    t.equal(Set(codes).count, codes.count, "key codes unique")
    t.equal(Set(usages).count, usages.count, "HID usages unique")
    t.expect(KeyTable.all.count >= 110, "table covers full ANSI + F1–F20 + keypad + modifiers (\(KeyTable.all.count))")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x39), 0x700000039, "Caps Lock → 0x700000039")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x35), 0x700000029, "Escape → 0x700000029")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x00), 0x700000004, "A → 0x700000004")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x36), 0x7000000E7, "Right Command → 0x7000000E7")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x3B), 0x7000000E0, "Left Control → 0x7000000E0")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x5A), 0x70000006F, "F20 → 0x70000006F")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x7E), 0x700000052, "Up Arrow → 0x700000052")
    t.equal(KeyTable.hidUsage(forKeyCode: 0x3F), 0xFF00000003, "Fn → Apple vendor top-case 0xFF00000003")
    t.equal(KeyTable.keyCode(forHIDUsage: 0x700000029), 0x35, "reverse lookup")
    t.expect(KeyTable.hidUsage(forKeyCode: 0xFFFF) == nil, "unknown key code → nil")
    for f in 1...20 { t.expect(KeyTable.all.contains { $0.name == "F\(f)" }, "F\(f) present") }
    for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" { t.expect(KeyTable.all.contains { $0.name == String(ch) }, "\(ch) present") }
    for c in KeyTable.specialKeyCodes { t.expect(KeyTable.info(keyCode: c) != nil, "special key \(c) in table") }

    // hidutil payload
    let caps = KeyRemap(from: 0x39, to: 0x35)
    t.equal(try? HIDUtilPayload.json([caps]),
            #"{"UserKeyMapping":[{"HIDKeyboardModifierMappingDst":30064771113,"HIDKeyboardModifierMappingSrc":30064771129}]}"#,
            "Caps Lock → Escape payload")
    t.equal(try? HIDUtilPayload.json([]), HIDUtilPayload.clearJSON, "empty list == clear payload")
    let disabled = KeyRemap(enabled: false, from: 0x00, to: 0x0B)
    let noop = KeyRemap(from: 0x00, to: 0x00)
    t.equal((try? HIDUtilPayload.userKeyMapping([disabled, noop]))?.count, 0, "disabled and no-op remaps skipped")
    let dupA = KeyRemap(from: 0x39, to: 0x3B)
    t.equal((try? HIDUtilPayload.userKeyMapping([caps, dupA]))?.first?["HIDKeyboardModifierMappingDst"], 0x700000029, "duplicate source keeps first")
    t.expect((try? HIDUtilPayload.json([KeyRemap(from: 0x39, to: 0x999)])) == nil, "unknown destination rejected")
    if let json = try? HIDUtilPayload.json([caps, KeyRemap(from: 0x3F, to: 0x3B)]),
       let obj = try? JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any],
       let arr = obj["UserKeyMapping"] as? [[String: Any]] {
        t.equal(arr.count, 2, "payload parses back as JSON")
    } else { t.expect(false, "payload is valid JSON") }

    // Key validation
    let swapA = KeyRemap(from: 0x00, to: 0x0B), swapB = KeyRemap(from: 0x0B, to: 0x00)
    t.expect(!RemapValidation.keyIssues([swapA, swapB]).contains { $0.severity >= .warning }, "swap is not a conflict")
    t.expect(RemapValidation.keyIssues([caps, dupA]).contains { $0.severity == .error }, "duplicate source is an error")
    t.expect(RemapValidation.keyIssues([noop]).contains { $0.severity == .warning }, "self-map is a warning")
    t.expect(!RemapValidation.keyIssues([caps]).contains { $0.severity >= .warning }, "Caps→Esc clean")
    t.expect(RemapValidation.keyIssues([swapA]).contains { $0.severity == .info }, "printable key lost is noted")
    t.expect(RemapValidation.keyIssues([caps, KeyRemap(enabled: false, from: 0x39, to: 0x3B)]).isEmpty, "disabled duplicates ignored")

    // Shortcut validation
    let ctrlC = KeyCombo(keyCode: 0x08, modifiers: [.control])
    let cmdC = KeyCombo(keyCode: 0x08, modifiers: [.command])
    let cmdV = KeyCombo(keyCode: 0x09, modifiers: [.command])
    let s1 = ShortcutRemap(from: ctrlC, to: cmdC)
    t.equal(ctrlC.display, "⌃C", "combo display")
    t.equal(KeyCombo(keyCode: 0x28, modifiers: [.command, .option, .control, .shift]).display, "⌃⌥⇧⌘K", "modifier order")
    t.expect(RemapValidation.shortcutIssues([s1]).isEmpty, "simple shortcut clean")
    t.expect(RemapValidation.shortcutIssues([s1, ShortcutRemap(from: ctrlC, to: cmdV)]).contains { $0.severity == .error }, "duplicate global shortcut error")
    t.expect(!RemapValidation.shortcutIssues([s1, ShortcutRemap(from: ctrlC, to: cmdV, bundleID: "com.apple.Terminal")]).contains { $0.severity == .error },
             "same source in different scopes allowed")
    t.expect(RemapValidation.shortcutIssues([ShortcutRemap(from: ctrlC, to: ctrlC)]).contains { $0.severity == .warning }, "self shortcut warning")
    t.expect(RemapValidation.shortcutIssues([ShortcutRemap(from: KeyCombo(keyCode: 0x00, modifiers: []), to: cmdC)]).contains { $0.severity == .warning },
             "bare key source warns")
    t.expect(RemapValidation.shortcutIssues([ShortcutRemap(from: ctrlC, to: cmdC, bundleID: "bad id!")]).contains { $0.severity == .error }, "bad bundle id error")
    t.expect(RemapValidation.shortcutIssues([s1], keyRemaps: [KeyRemap(from: 0x08, to: 0x09)]).contains { $0.severity == .warning },
             "shortcut on HID-remapped key warns")
    let pause = KeyCombo(keyCode: 0x28, modifiers: [.control, .option, .command])
    t.expect(RemapValidation.shortcutIssues([ShortcutRemap(from: pause, to: cmdC)], pauseHotkey: pause).contains { $0.severity == .error },
             "remapping the pause hotkey is an error")
    t.expect(RemapValidation.shortcutIssues([s1, ShortcutRemap(from: cmdC, to: cmdV)]).contains { $0.severity == .info }, "chain noted")
    t.expect(RemapValidation.isValidBundleID("com.apple.Safari"), "bundle id ok")
    t.expect(RemapValidation.isValidBundleID("org.mozilla.firefox"), "bundle id ok 2")
    t.expect(!RemapValidation.isValidBundleID("com..x"), "empty component rejected")
    t.expect(!RemapValidation.isValidBundleID(""), "empty bundle id rejected")
    t.expect(!RemapValidation.isValidBundleID("com.x\n"), "newline rejected")

    // Lookup
    let term = ShortcutRemap(from: ctrlC, to: cmdV, bundleID: "com.apple.Terminal")
    let lookup = ShortcutLookup([s1, term, ShortcutRemap(enabled: false, from: cmdV, to: cmdC)])
    t.equal(lookup.target(for: ctrlC, bundleID: "com.apple.Safari"), cmdC, "global remap applies")
    t.equal(lookup.target(for: ctrlC, bundleID: "com.apple.Terminal"), cmdV, "app-specific wins")
    t.equal(lookup.target(for: ctrlC, bundleID: nil), cmdC, "unknown frontmost app uses global")
    t.expect(lookup.target(for: cmdV, bundleID: nil) == nil, "disabled remap not in lookup")
    t.expect(lookup.target(for: KeyCombo(keyCode: 0x08, modifiers: [.control, .shift]), bundleID: nil) == nil, "modifiers must match exactly")
    t.expect(ShortcutLookup([]).isEmpty, "empty lookup")
    t.expect(ShortcutLookup([ShortcutRemap(from: ctrlC, to: ctrlC)]).isEmpty, "no-op remaps dropped")
    t.equal(ShortcutLookup([s1, ShortcutRemap(from: ctrlC, to: cmdV)]).target(for: ctrlC, bundleID: nil), cmdC, "first duplicate wins")

    // Codable round-trip
    if let d = try? JSONEncoder().encode([s1, term]), let back = try? JSONDecoder().decode([ShortcutRemap].self, from: d) {
        t.equal(back, [s1, term], "shortcut remaps Codable round-trip")
    } else { t.expect(false, "shortcut remaps encode") }
}
