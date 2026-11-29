import AppKit
import Carbon.HIToolbox
import SwiftUI

/// Click to record a shortcut. Esc cancels, ⌫ clears. At least one of ⌘ ⌥ ⌃ is
/// required (or an F-key) so a bare letter can never hijack typing system-wide.
struct HotkeyRecorder: View {
    @Binding var hotkey: Hotkey?
    @State private var recording = false
    @State private var monitor: Any?
    @State private var warning: String?

    var body: some View {
        HStack(spacing: 6) {
            Button(action: toggle) {
                Text(recording ? "Type shortcut…" : (hotkey?.display ?? "Not set"))
                    .frame(minWidth: 110)
                    .foregroundStyle(recording ? Color.accentColor : .primary)
            }
            .help("Click, then press the new key combination. Esc cancels, Delete clears.")
            if hotkey != nil && !recording {
                Button { hotkey = nil } label: { Image(systemName: "xmark.circle.fill") }
                    .buttonStyle(.borderless)
                    .help("Clear shortcut")
            }
            if let warning { Text(warning).font(.caption).foregroundStyle(.orange) }
        }
        .onDisappear(perform: stopRecording)
    }

    private func toggle() { recording ? stopRecording() : startRecording() }

    private func startRecording() {
        warning = nil
        recording = true
        HotkeyManager.shared.isSuspended = true
        monitor = NSEvent.addLocalMonitorForEvents(matching: .keyDown) { event in
            handle(event)
            return nil
        }
    }

    private func stopRecording() {
        if let monitor { NSEvent.removeMonitor(monitor) }
        monitor = nil
        recording = false
        HotkeyManager.shared.isSuspended = false
    }

    private func handle(_ event: NSEvent) {
        let code = Int(event.keyCode)
        let mods = event.modifierFlags.intersection([.command, .option, .control, .shift])
        if code == kVK_Escape && mods.isEmpty { stopRecording(); return }
        if (code == kVK_Delete || code == kVK_ForwardDelete) && mods.isEmpty { hotkey = nil; stopRecording(); return }
        let isFKey = [kVK_F13, kVK_F14, kVK_F15, kVK_F16, kVK_F17, kVK_F18, kVK_F19, kVK_F20, kVK_F1, kVK_F2, kVK_F3, kVK_F4, kVK_F5, kVK_F6, kVK_F7, kVK_F8, kVK_F9, kVK_F10, kVK_F11, kVK_F12].contains(code)
        guard isFKey || !mods.intersection([.command, .option, .control]).isEmpty else {
            warning = "Add ⌘, ⌥ or ⌃"
            return
        }
        hotkey = Hotkey(keyCode: code, mods)
        stopRecording()
    }
}
