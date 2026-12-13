import Foundation

// Workspaces: saved sets of apps + window frames. Pure model + matching logic
// (Foundation only). Frames are global top-left points (Accessibility space).

public struct WindowSnapshot: Codable, Equatable, Hashable {
    public var title: String
    public var x: Double
    public var y: Double
    public var w: Double
    public var h: Double
    /// Position in the app's AX window list at capture time (front-most = 0).
    public var index: Int

    public init(title: String, x: Double, y: Double, w: Double, h: Double, index: Int) {
        self.title = title; self.x = x; self.y = y; self.w = w; self.h = h; self.index = index
    }

    public var frame: ZRect { ZRect(x: x, y: y, w: w, h: h) }

    /// Finite, non-degenerate and not absurdly large.
    public var isPlausible: Bool {
        frame.isFinite && w >= WorkspaceRules.minWindowSide && h >= WorkspaceRules.minWindowSide
            && w <= WorkspaceRules.maxCoordinate && h <= WorkspaceRules.maxCoordinate
            && abs(x) <= WorkspaceRules.maxCoordinate && abs(y) <= WorkspaceRules.maxCoordinate
    }

    /// Untitled and small: a drag image, popover or other helper window an app
    /// briefly exposes as an AXWindow. Restoring one is impossible (it is gone by
    /// launch time) and only produces a "window not open" warning, so capture skips it.
    public var isTransientHelper: Bool {
        title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && (w < WorkspaceRules.minUntitledWindowSide || h < WorkspaceRules.minUntitledWindowSide)
    }
}

public struct WorkspaceApp: Codable, Equatable, Hashable {
    public var bundleID: String
    public var appName: String
    /// Path of the .app bundle at capture time; fallback when the bundle ID lookup fails.
    public var appPath: String
    public var windows: [WindowSnapshot]

    public init(bundleID: String, appName: String, appPath: String, windows: [WindowSnapshot]) {
        self.bundleID = bundleID; self.appName = appName; self.appPath = appPath; self.windows = windows
    }
}

public struct Workspace: Codable, Equatable, Hashable, Identifiable {
    public var id: UUID
    public var name: String
    public var createdAt: Date
    public var apps: [WorkspaceApp]

    public init(id: UUID = UUID(), name: String, createdAt: Date = Date(), apps: [WorkspaceApp]) {
        self.id = id; self.name = name; self.createdAt = createdAt; self.apps = apps
    }

    public var windowCount: Int { apps.reduce(0) { $0 + $1.windows.count } }

    /// Copy safe to persist: sanitized name, capped counts, implausible frames
    /// and apps without a bundle ID removed, titles capped, indices kept.
    public func sanitized() -> Workspace {
        var w = self
        w.name = WorkspaceRules.sanitizeName(name)
        w.apps = apps.prefix(WorkspaceRules.maxApps).compactMap { app in
            let bid = app.bundleID.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !bid.isEmpty, bid.count <= 255 else { return nil }
            var a = app
            a.bundleID = bid
            a.appName = WorkspaceRules.sanitizeName(app.appName, fallback: bid, maxLength: 80)
            a.appPath = app.appPath.count <= 1024 ? app.appPath : ""
            a.windows = app.windows.filter(\.isPlausible).prefix(WorkspaceRules.maxWindowsPerApp).map { s in
                var s = s
                s.title = String(s.title.prefix(WorkspaceRules.maxTitleLength))
                return s
            }
            return a
        }
        return w
    }
}

/// A live window, reduced to what matching needs.
public struct LiveWindow: Equatable {
    public var title: String
    public var index: Int
    public init(title: String, index: Int) { self.title = title; self.index = index }
}

public struct WindowMatch: Equatable {
    public enum Reason: String { case title, index, order }
    public var snapshot: Int
    public var live: Int
    public var reason: Reason
    public init(snapshot: Int, live: Int, reason: Reason) {
        self.snapshot = snapshot; self.live = live; self.reason = reason
    }
}

public enum WorkspaceRules {
    public static let maxNameLength = 60
    public static let maxApps = 100
    public static let maxWindowsPerApp = 50
    public static let maxTitleLength = 512
    public static let minWindowSide = 20.0
    /// Untitled windows smaller than this (either side) are treated as transient helpers.
    public static let minUntitledWindowSide = 100.0
    public static let maxCoordinate = 100_000.0
    public static let maxLaunchWait = 10.0

    public static func sanitizeName(_ raw: String, fallback: String = "Workspace", maxLength: Int = maxNameLength) -> String {
        let chars = raw.unicodeScalars.map { CharacterSet.controlCharacters.contains($0) ? " " : Character($0) }
        let collapsed = String(chars).split(whereSeparator: { $0.isWhitespace }).joined(separator: " ")
        let capped = String(collapsed.prefix(max(1, maxLength))).trimmingCharacters(in: .whitespaces)
        return capped.isEmpty ? fallback : capped
    }

    /// `base` if unused, else "base 2", "base 3", … (case-insensitive comparison).
    public static func uniqueName(_ base: String, existing: [String]) -> String {
        let clean = sanitizeName(base)
        let taken = Set(existing.map { $0.lowercased() })
        guard taken.contains(clean.lowercased()) else { return clean }
        var n = 2
        while true {
            let suffix = " \(n)"
            let candidate = String(clean.prefix(maxNameLength - suffix.count)) + suffix
            if !taken.contains(candidate.lowercased()) { return candidate }
            n += 1
        }
    }

    /// Matches captured snapshots to live windows. Each live window is used at most once.
    ///  1. exact, non-empty title (duplicates pair up in index order);
    ///  2. same AX index among the remaining windows;
    ///  3. any remaining windows, in index order.
    /// Snapshots left over (more snapshots than live windows) are not matched.
    public static func match(snapshots: [WindowSnapshot], live: [LiveWindow]) -> [WindowMatch] {
        var usedLive = Set<Int>()
        var matchedSnap = Set<Int>()
        var result: [WindowMatch] = []
        let snapOrder = snapshots.indices.sorted { snapshots[$0].index < snapshots[$1].index }
        let liveOrder = live.indices.sorted { live[$0].index < live[$1].index }

        for s in snapOrder where !snapshots[s].title.isEmpty {
            if let l = liveOrder.first(where: { !usedLive.contains($0) && live[$0].title == snapshots[s].title }) {
                usedLive.insert(l); matchedSnap.insert(s)
                result.append(WindowMatch(snapshot: s, live: l, reason: .title))
            }
        }
        for s in snapOrder where !matchedSnap.contains(s) {
            if let l = liveOrder.first(where: { !usedLive.contains($0) && live[$0].index == snapshots[s].index }) {
                usedLive.insert(l); matchedSnap.insert(s)
                result.append(WindowMatch(snapshot: s, live: l, reason: .index))
            }
        }
        for s in snapOrder where !matchedSnap.contains(s) {
            guard let l = liveOrder.first(where: { !usedLive.contains($0) }) else { break }
            usedLive.insert(l); matchedSnap.insert(s)
            result.append(WindowMatch(snapshot: s, live: l, reason: .order))
        }
        return result.sorted { $0.snapshot < $1.snapshot }
    }

    /// Exponential backoff delays (seconds) starting at `initial`, doubling up
    /// to `cap`, whose sum never exceeds `total`.
    public static func pollDelays(total: Double = maxLaunchWait, initial: Double = 0.1, cap: Double = 1.6) -> [Double] {
        guard total > 0, initial > 0, cap > 0, total.isFinite else { return [] }
        var out: [Double] = []
        var d = min(initial, cap)
        var sum = 0.0
        while sum + d <= total + 1e-9 {
            out.append(d)
            sum += d
            d = min(d * 2, cap)
            if out.count > 1000 { break }
        }
        return out
    }

    /// Fits a saved frame onto the current displays: the screen it overlaps
    /// most (or the first screen if it overlaps none), shrunk to fit and shifted
    /// inside. Returns nil when there are no screens.
    public static func fit(_ frame: ZRect, into screens: [ZRect]) -> ZRect? {
        guard let first = screens.first, frame.isFinite else { return nil }
        func overlap(_ r: ZRect) -> Double { r.intersection(frame)?.area ?? 0 }
        let best = screens.max { overlap($0) < overlap($1) } ?? first
        let s = overlap(best) > 0 ? best : first
        let w = min(max(frame.w, minWindowSide), s.w)
        let h = min(max(frame.h, minWindowSide), s.h)
        let x = min(max(frame.x, s.minX), s.maxX - w)
        let y = min(max(frame.y, s.minY), s.maxY - h)
        return ZRect(x: x, y: y, w: w, h: h)
    }
}
