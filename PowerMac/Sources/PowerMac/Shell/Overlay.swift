import AppKit
import SwiftUI

/// Borderless, transparent, always-on-top panel covering one screen. Used by
/// FancyZones, Screen Ruler, mouse utilities and the Shortcut Guide.
final class OverlayPanel: NSPanel {
    private let allowsKey: Bool

    init(screen: NSScreen, ignoresMouse: Bool, allowsKey: Bool = false, level: NSWindow.Level = .screenSaver) {
        self.allowsKey = allowsKey
        super.init(contentRect: screen.frame, styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        self.level = level
        ignoresMouseEvents = ignoresMouse
        isReleasedWhenClosed = false
        hidesOnDeactivate = false
        collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary, .ignoresCycle]
        setFrame(screen.frame, display: false)
    }

    override var canBecomeKey: Bool { allowsKey }
    override var canBecomeMain: Bool { false }

    func setSwiftUI<V: View>(_ view: V) {
        let host = NSHostingView(rootView: view)
        host.frame = NSRect(origin: .zero, size: frame.size)
        host.autoresizingMask = [.width, .height]
        contentView = host
    }
}

/// Small transient notification ("Copied #FF8800").
@MainActor
enum HUD {
    private static var panel: NSPanel?
    private static var hideWork: DispatchWorkItem?

    static func show(_ text: String, symbol: String = "checkmark.circle.fill", duration: TimeInterval = 1.4) {
        hideWork?.cancel()
        panel?.orderOut(nil)
        guard let screen = NSScreen.main else { return }
        let view = HStack(spacing: 8) {
            Image(systemName: symbol).foregroundStyle(BrandingStore.shared.accentColor)
            Text(text).font(.system(size: 13, weight: .medium)).lineLimit(2)
        }
        .padding(.horizontal, 16).padding(.vertical, 10)
        .background(.regularMaterial, in: Capsule())
        .fixedSize()
        let host = NSHostingView(rootView: view)
        let size = host.fittingSize
        let origin = NSPoint(x: screen.visibleFrame.midX - size.width / 2, y: screen.visibleFrame.minY + 80)
        let p = NSPanel(contentRect: NSRect(origin: origin, size: size), styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        p.isOpaque = false
        p.backgroundColor = .clear
        p.level = .statusBar
        p.ignoresMouseEvents = true
        p.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary]
        p.contentView = host
        p.isReleasedWhenClosed = false
        p.orderFrontRegardless()
        panel = p
        let work = DispatchWorkItem { p.orderOut(nil) }
        hideWork = work
        DispatchQueue.main.asyncAfter(deadline: .now() + duration, execute: work)
    }
}

enum Clipboard {
    static func copy(_ s: String) {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(s, forType: .string)
    }
    static func string() -> String? { NSPasteboard.general.string(forType: .string) }
}

extension NSScreen {
    /// Converts this screen's AppKit frame (bottom-left origin) to the global
    /// top-left coordinate space used by the Accessibility and CGWindow APIs.
    var axFrame: CGRect {
        let primaryHeight = NSScreen.screens.first?.frame.height ?? frame.height
        return CGRect(x: frame.minX, y: primaryHeight - frame.maxY, width: frame.width, height: frame.height)
    }
    var axVisibleFrame: CGRect {
        let primaryHeight = NSScreen.screens.first?.frame.height ?? frame.height
        return CGRect(x: visibleFrame.minX, y: primaryHeight - visibleFrame.maxY, width: visibleFrame.width, height: visibleFrame.height)
    }
    /// Stable-ish per-display key for persisting per-screen settings.
    var persistentID: String {
        if let n = deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber,
           let uuid = CGDisplayCreateUUIDFromDisplayID(CGDirectDisplayID(n.uint32Value))?.takeRetainedValue(),
           let s = CFUUIDCreateString(nil, uuid) as String? {
            return s
        }
        return localizedName
    }
}
