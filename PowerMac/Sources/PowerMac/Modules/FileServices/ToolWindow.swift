import AppKit
import SwiftUI

/// A regular titled window hosting a SwiftUI tool UI (Image Resizer, PowerRename,
/// File Locksmith). Shared by the three file-management modules so window
/// lifetime is handled identically: created lazily, reused, and fully released
/// by `close()` (called from each module's `stop()`).
@MainActor
final class ToolWindow: NSObject, NSWindowDelegate {
    private(set) var window: NSWindow?
    /// Called after the user closes the window (not when `close()` is called).
    var onUserClose: (() -> Void)?
    private var closingProgrammatically = false

    var isVisible: Bool { window?.isVisible ?? false }

    func show<V: View>(title: String, size: NSSize, autosaveName: String, @ViewBuilder content: () -> V) {
        if window == nil {
            let w = NSWindow(contentRect: NSRect(origin: .zero, size: size),
                             styleMask: [.titled, .closable, .miniaturizable, .resizable],
                             backing: .buffered, defer: false)
            w.contentView = NSHostingView(rootView: content())
            w.minSize = NSSize(width: min(size.width, 560), height: min(size.height, 420))
            w.isReleasedWhenClosed = false
            w.delegate = self
            w.center()
            w.setFrameAutosaveName(autosaveName)
            window = w
        }
        window?.title = title
        window?.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
    }

    /// Closes and releases the window and its SwiftUI hierarchy.
    func close() {
        guard let w = window else { return }
        closingProgrammatically = true
        w.delegate = nil
        w.orderOut(nil)
        w.contentView = nil
        w.close()
        window = nil
        closingProgrammatically = false
    }

    func windowWillClose(_ notification: Notification) {
        guard !closingProgrammatically else { return }
        onUserClose?()
    }
}

/// Small helpers shared by the file tools.
@MainActor
enum FileToolSupport {
    /// Confirmation alert; returns true when the user chose `confirm`.
    static func confirm(title: String, message: String, confirm: String, destructive: Bool = true,
                        in window: NSWindow?) -> Bool {
        let alert = NSAlert()
        alert.messageText = title
        alert.informativeText = message
        alert.alertStyle = destructive ? .critical : .warning
        let ok = alert.addButton(withTitle: confirm)
        if destructive { ok.hasDestructiveAction = true }
        alert.addButton(withTitle: "Cancel")
        // Cancel is the default (Return) so a stray key press never confirms.
        ok.keyEquivalent = ""
        alert.buttons.last?.keyEquivalent = "\r"
        return alert.runModal() == .alertFirstButtonReturn
    }

    /// Reads file URLs (files and folders) from a pasteboard, standardized and de-duplicated.
    static func fileURLs(from pboard: NSPasteboard) -> [URL] {
        let objs = pboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) ?? []
        var seen = Set<String>()
        return objs.compactMap { ($0 as? URL)?.standardizedFileURL }.filter { seen.insert($0.path).inserted }
    }

    static func isDirectory(_ url: URL) -> Bool {
        (try? url.resourceValues(forKeys: [.isDirectoryKey]).isDirectory) ?? false
    }
}
