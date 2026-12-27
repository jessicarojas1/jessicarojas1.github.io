import AppKit
import ApplicationServices
import PowerMacCore

/// Thin, failure-explicit wrapper over the Accessibility window API, shared by
/// FancyZones and Workspaces. Coordinates are global top-left points.
/// Not MainActor-bound: Workspaces calls it from a background task so a hung
/// app cannot freeze the UI. Every call uses a short messaging timeout.
enum WindowAX {
    /// Max time a single AX request may block on an unresponsive app.
    static let messagingTimeout: Float = 0.4

    enum SetFrameResult {
        case ok
        /// The app accepted the move but kept a different size (minimum/maximum size, or fixed-size window).
        case adjusted(actual: CGRect)
        /// Size is not settable; the window was only moved.
        case notResizable
        case failed(String)
    }

    static var isTrusted: Bool { AXIsProcessTrusted() }

    static func appElement(pid: pid_t) -> AXUIElement {
        let el = AXUIElementCreateApplication(pid)
        AXUIElementSetMessagingTimeout(el, messagingTimeout)
        return el
    }

    /// The window under a global top-left point, walking up from the hit element.
    static func window(atAXPoint p: CGPoint) -> AXUIElement? {
        let sys = AXUIElementCreateSystemWide()
        AXUIElementSetMessagingTimeout(sys, messagingTimeout)
        var hit: AXUIElement?
        guard AXUIElementCopyElementAtPosition(sys, Float(p.x), Float(p.y), &hit) == .success, let hit else { return nil }
        return enclosingWindow(of: hit)
    }

    static func enclosingWindow(of element: AXUIElement) -> AXUIElement? {
        if role(element) == kAXWindowRole as String { return element }
        if let w: AXUIElement = copy(element, kAXWindowAttribute) { return w }
        var current = element
        for _ in 0..<32 {
            guard let parent: AXUIElement = copy(current, kAXParentAttribute) else { return nil }
            if role(parent) == kAXWindowRole as String { return parent }
            current = parent
        }
        return nil
    }

    static func focusedWindow(pid: pid_t) -> AXUIElement? {
        let app = appElement(pid: pid)
        if let w: AXUIElement = copy(app, kAXFocusedWindowAttribute) { return w }
        return copy(app, kAXMainWindowAttribute)
    }

    /// The app's windows, or the AX error that prevented reading them.
    static func windows(pid: pid_t) -> (windows: [AXUIElement], error: AXError?) {
        var value: CFTypeRef?
        let err = AXUIElementCopyAttributeValue(appElement(pid: pid), kAXWindowsAttribute as CFString, &value)
        guard err == .success else { return ([], err) }
        return ((value as? [AXUIElement]) ?? [], nil)
    }

    static func pid(of element: AXUIElement) -> pid_t? {
        var p: pid_t = 0
        return AXUIElementGetPid(element, &p) == .success ? p : nil
    }

    static func role(_ e: AXUIElement) -> String? { copy(e, kAXRoleAttribute) }
    static func subrole(_ e: AXUIElement) -> String? { copy(e, kAXSubroleAttribute) }
    static func title(_ e: AXUIElement) -> String { copy(e, kAXTitleAttribute) ?? "" }
    static func isMinimized(_ e: AXUIElement) -> Bool { (copy(e, kAXMinimizedAttribute) as Bool?) ?? false }
    static func isFullScreen(_ e: AXUIElement) -> Bool { (copy(e, "AXFullScreen") as Bool?) ?? false }

    static func setMinimized(_ e: AXUIElement, _ on: Bool) {
        _ = AXUIElementSetAttributeValue(e, kAXMinimizedAttribute as CFString, on as CFBoolean)
    }

    static func position(_ e: AXUIElement) -> CGPoint? {
        guard let v: AXValue = copy(e, kAXPositionAttribute) else { return nil }
        var p = CGPoint.zero
        return AXValueGetValue(v, .cgPoint, &p) ? p : nil
    }

    static func size(_ e: AXUIElement) -> CGSize? {
        guard let v: AXValue = copy(e, kAXSizeAttribute) else { return nil }
        var s = CGSize.zero
        return AXValueGetValue(v, .cgSize, &s) ? s : nil
    }

    static func frame(_ e: AXUIElement) -> CGRect? {
        guard let p = position(e), let s = size(e) else { return nil }
        return CGRect(origin: p, size: s)
    }

    static func isSettable(_ e: AXUIElement, _ attr: String) -> Bool {
        var settable: DarwinBoolean = false
        return AXUIElementIsAttributeSettable(e, attr as CFString, &settable) == .success && settable.boolValue
    }

    @discardableResult
    static func setPosition(_ e: AXUIElement, _ p: CGPoint) -> AXError {
        var p = p
        guard let v = AXValueCreate(.cgPoint, &p) else { return .failure }
        return AXUIElementSetAttributeValue(e, kAXPositionAttribute as CFString, v)
    }

    @discardableResult
    static func setSize(_ e: AXUIElement, _ s: CGSize) -> AXError {
        var s = s
        guard let v = AXValueCreate(.cgSize, &s) else { return .failure }
        return AXUIElementSetAttributeValue(e, kAXSizeAttribute as CFString, v)
    }

    /// Position, then size, then position again: many apps clamp the size to the
    /// screen the window is currently on, and some shift the origin when resized.
    static func setFrame(_ e: AXUIElement, _ target: CGRect) -> SetFrameResult {
        let resizable = isSettable(e, kAXSizeAttribute)
        let first = setPosition(e, target.origin)
        if first != .success && first != .cannotComplete {
            return .failed("move refused (\(describe(first)))")
        }
        if resizable { setSize(e, target.size) }
        setPosition(e, target.origin)
        guard let actual = frame(e) else { return .failed("window stopped responding") }
        if !resizable { return .notResizable }
        let tol: CGFloat = 2
        if abs(actual.width - target.width) > tol || abs(actual.height - target.height) > tol
            || abs(actual.minX - target.minX) > tol || abs(actual.minY - target.minY) > tol {
            return .adjusted(actual: actual)
        }
        return .ok
    }

    static func describe(_ err: AXError) -> String {
        switch err {
        case .success: return "success"
        case .apiDisabled: return "Accessibility permission not granted"
        case .cannotComplete: return "app did not respond"
        case .attributeUnsupported: return "not supported by this app"
        case .illegalArgument: return "illegal argument"
        case .invalidUIElement: return "window no longer exists"
        case .notImplemented: return "app does not implement Accessibility"
        case .noValue: return "no value"
        default: return "AX error \(err.rawValue)"
        }
    }

    private static func copy<T>(_ e: AXUIElement, _ attr: String) -> T? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(e, attr as CFString, &value) == .success, let value else { return nil }
        if T.self == AXUIElement.self {
            guard CFGetTypeID(value) == AXUIElementGetTypeID() else { return nil }
            return (value as! T)
        }
        if T.self == AXValue.self {
            guard CFGetTypeID(value) == AXValueGetTypeID() else { return nil }
            return (value as! T)
        }
        return value as? T
    }
}

extension CGRect {
    init(_ r: ZRect) { self.init(x: r.x, y: r.y, width: r.w, height: r.h) }
    var zRect: ZRect { ZRect(x: minX, y: minY, w: width, h: height) }
}

extension WindowAX {
    /// Screen containing a global top-left point (falls back to the nearest one).
    @MainActor static func screen(containing p: CGPoint) -> NSScreen? {
        if let s = NSScreen.screens.first(where: { $0.axFrame.contains(p) }) { return s }
        return NSScreen.screens.min { dist($0.axFrame, p) < dist($1.axFrame, p) }
    }

    /// Screen that holds most of a global top-left rect.
    @MainActor static func screen(for r: CGRect) -> NSScreen? {
        var best: NSScreen?
        var bestArea: CGFloat = 0
        for s in NSScreen.screens {
            let i = s.axFrame.intersection(r)
            if !i.isNull, i.width * i.height > bestArea { best = s; bestArea = i.width * i.height }
        }
        return best ?? screen(containing: CGPoint(x: r.midX, y: r.midY))
    }

    private static func dist(_ r: CGRect, _ p: CGPoint) -> CGFloat {
        let dx = max(r.minX - p.x, 0, p.x - r.maxX), dy = max(r.minY - p.y, 0, p.y - r.maxY)
        return dx * dx + dy * dy
    }

    /// Window-server ID of the frontmost layer-0 on-screen window owned by `pid`
    /// containing `p` (global top-left points). Needs no permission.
    static func windowServerID(at p: CGPoint, pid: pid_t) -> CGWindowID? {
        guard let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID)
                as? [[String: Any]] else { return nil }
        for info in list {
            guard (info[kCGWindowLayer as String] as? Int) == 0,
                  (info[kCGWindowOwnerPID as String] as? pid_t) == pid,
                  let id = info[kCGWindowNumber as String] as? CGWindowID,
                  let b = bounds(info), b.contains(p) else { continue }
            return id
        }
        return nil
    }

    /// Live window-server frame. Unlike the app's AX position, this follows the
    /// cursor during a title-bar drag (apps may report their new AX position only
    /// after the drag ends).
    static func windowServerBounds(_ id: CGWindowID) -> CGRect? {
        guard let list = CGWindowListCopyWindowInfo(.optionIncludingWindow, id) as? [[String: Any]],
              let info = list.first else { return nil }
        return bounds(info)
    }

    private static func bounds(_ info: [String: Any]) -> CGRect? {
        guard let d = info[kCGWindowBounds as String] as? NSDictionary else { return nil }
        return CGRect(dictionaryRepresentation: d as CFDictionary)
    }

    /// Global top-left cursor position.
    @MainActor static var mouseLocation: CGPoint {
        let m = NSEvent.mouseLocation
        let primaryHeight = NSScreen.screens.first?.frame.height ?? 0
        return CGPoint(x: m.x, y: primaryHeight - m.y)
    }
}
