import AppKit
import ApplicationServices
import Combine
import SwiftUI

enum PermissionKind: String, CaseIterable, Identifiable {
    /// Needed to move/resize other apps' windows (FancyZones, Workspaces) and
    /// for keyboard event taps (Keyboard Manager).
    case accessibility
    /// Needed to read other apps' pixels (Text Extractor region capture, Zoom & Draw's zoom).
    case screenRecording

    var id: String { rawValue }

    var title: String {
        switch self {
        case .accessibility: return "Accessibility"
        case .screenRecording: return "Screen Recording"
        }
    }

    var why: String {
        switch self {
        case .accessibility: return "Lets PowerMac move and resize windows and remap keys."
        case .screenRecording: return "Lets PowerMac read text from the part of the screen you select, and zoom into a still image of the screen."
        }
    }

    private var settingsURL: URL? {
        switch self {
        case .accessibility: return URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility")
        case .screenRecording: return URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture")
        }
    }

    var isGranted: Bool {
        switch self {
        case .accessibility: return AXIsProcessTrusted()
        case .screenRecording: return CGPreflightScreenCaptureAccess()
        }
    }

    /// Shows the system prompt (first time) and opens the right Settings pane.
    /// The user grants the permission themselves; PowerMac cannot.
    func request() {
        switch self {
        case .accessibility:
            let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
            _ = AXIsProcessTrustedWithOptions([key: true] as CFDictionary)
        case .screenRecording:
            _ = CGRequestScreenCaptureAccess()
        }
        if let settingsURL { NSWorkspace.shared.open(settingsURL) }
    }
}

/// Shown on a module page when one of its permissions is missing. Polls so the
/// banner disappears as soon as the user flips the switch in System Settings.
struct PermissionBanner: View {
    let kind: PermissionKind
    @State private var granted = false
    private let timer = Timer.publish(every: 2, on: .main, in: .common).autoconnect()

    var body: some View {
        Group {
            if !granted {
                HStack(alignment: .top, spacing: 10) {
                    Image(systemName: "lock.shield").foregroundStyle(.orange).font(.title3)
                    VStack(alignment: .leading, spacing: 4) {
                        Text("\(kind.title) permission required").font(.headline)
                        Text(kind.why).font(.callout).foregroundStyle(.secondary)
                        Text("If PowerMac is already listed but still not working, remove it with “–” and add it again (needed after each unsigned rebuild).")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                    Spacer()
                    Button("Open Settings") { kind.request() }
                }
                .padding(12)
                .background(RoundedRectangle(cornerRadius: 10).fill(Color.orange.opacity(0.12)))
            }
        }
        .onAppear { granted = kind.isGranted }
        .onReceive(timer) { _ in granted = kind.isGranted }
    }
}
