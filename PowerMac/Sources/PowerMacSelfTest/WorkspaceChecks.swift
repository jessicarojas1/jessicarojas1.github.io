import Foundation
import PowerMacCore

func runWorkspaceChecks(_ t: inout Checker) {
    t.suite = "Workspaces"

    // Matching
    let snaps = [
        WindowSnapshot(title: "Inbox", x: 0, y: 0, w: 800, h: 600, index: 0),
        WindowSnapshot(title: "Draft", x: 800, y: 0, w: 400, h: 600, index: 1),
        WindowSnapshot(title: "", x: 0, y: 600, w: 400, h: 300, index: 2),
    ]
    let live = [LiveWindow(title: "Draft", index: 0), LiveWindow(title: "Inbox", index: 1), LiveWindow(title: "Other", index: 2)]
    let m = WorkspaceRules.match(snapshots: snaps, live: live)
    t.equal(m.count, 3, "all three matched")
    t.equal(m.first { $0.snapshot == 0 }, WindowMatch(snapshot: 0, live: 1, reason: .title), "title match wins over index")
    t.equal(m.first { $0.snapshot == 1 }, WindowMatch(snapshot: 1, live: 0, reason: .title), "second title match")
    t.equal(m.first { $0.snapshot == 2 }, WindowMatch(snapshot: 2, live: 2, reason: .index), "untitled falls back to index")

    let renamed = WorkspaceRules.match(snapshots: snaps, live: [LiveWindow(title: "x", index: 5), LiveWindow(title: "y", index: 1)])
    t.equal(renamed.count, 2, "fewer live windows → partial match")
    t.equal(renamed.first { $0.snapshot == 1 }?.reason, .index, "index match when titles differ")
    t.equal(renamed.first { $0.snapshot == 0 }?.reason, .order, "remaining by order")
    t.equal(Set(renamed.map(\.live)).count, renamed.count, "live window used once")

    let dupSnaps = [WindowSnapshot(title: "Untitled", x: 0, y: 0, w: 100, h: 100, index: 0),
                    WindowSnapshot(title: "Untitled", x: 200, y: 0, w: 100, h: 100, index: 1)]
    let dupLive = [LiveWindow(title: "Untitled", index: 0), LiveWindow(title: "Untitled", index: 1)]
    t.equal(WorkspaceRules.match(snapshots: dupSnaps, live: dupLive).map(\.live), [0, 1], "duplicate titles pair in order")
    t.expect(WorkspaceRules.match(snapshots: [], live: live).isEmpty, "no snapshots")
    t.expect(WorkspaceRules.match(snapshots: snaps, live: []).isEmpty, "no live windows")

    // Names
    t.equal(WorkspaceRules.sanitizeName("  Deep\tWork\u{0000} "), "Deep Work", "name sanitized")
    t.equal(WorkspaceRules.sanitizeName(""), "Workspace", "empty name fallback")
    t.equal(WorkspaceRules.sanitizeName(String(repeating: "w", count: 300)).count, WorkspaceRules.maxNameLength, "name capped")
    t.equal(WorkspaceRules.uniqueName("Work", existing: ["work", "Work 2"]), "Work 3", "unique name increments")
    t.equal(WorkspaceRules.uniqueName("Fresh", existing: ["Work"]), "Fresh", "unused name kept")
    t.expect(WorkspaceRules.uniqueName(String(repeating: "a", count: 60), existing: [String(repeating: "a", count: 60)]).count <= WorkspaceRules.maxNameLength, "unique name respects cap")

    // Plausibility + sanitize
    t.expect(snaps[0].isPlausible, "normal frame plausible")
    t.expect(!WindowSnapshot(title: "", x: 0, y: 0, w: 5, h: 600, index: 0).isPlausible, "tiny frame rejected")
    t.expect(!WindowSnapshot(title: "", x: .infinity, y: 0, w: 500, h: 600, index: 0).isPlausible, "infinite frame rejected")
    t.expect(WindowSnapshot(title: "", x: 837, y: 66, w: 53, h: 48, index: 0).isTransientHelper, "small untitled helper window skipped")
    t.expect(!WindowSnapshot(title: "Notes", x: 0, y: 0, w: 53, h: 48, index: 0).isTransientHelper, "small titled window kept")
    t.expect(!WindowSnapshot(title: " ", x: 0, y: 0, w: 400, h: 300, index: 0).isTransientHelper, "normal untitled window kept")
    let ws = Workspace(name: " \n ", apps: [
        WorkspaceApp(bundleID: "  ", appName: "Ghost", appPath: "", windows: []),
        WorkspaceApp(bundleID: "com.example.a", appName: "", appPath: "/Applications/A.app",
                     windows: [snaps[0], WindowSnapshot(title: String(repeating: "t", count: 900), x: 0, y: 0, w: 1, h: 1, index: 1),
                               WindowSnapshot(title: String(repeating: "t", count: 900), x: 0, y: 0, w: 300, h: 300, index: 2)]),
    ]).sanitized()
    t.equal(ws.name, "Workspace", "workspace name fallback")
    t.equal(ws.apps.count, 1, "app without bundle id dropped")
    t.equal(ws.apps.first?.appName, "com.example.a", "empty app name → bundle id")
    t.equal(ws.apps.first?.windows.count, 2, "implausible window dropped")
    t.equal(ws.apps.first?.windows.last?.title.count, WorkspaceRules.maxTitleLength, "title capped")
    t.equal(ws.windowCount, 2, "window count")

    // Codable
    let full = Workspace(name: "Dev", createdAt: Date(timeIntervalSince1970: 1_700_000_000), apps: [
        WorkspaceApp(bundleID: "com.apple.Terminal", appName: "Terminal", appPath: "/System/Applications/Utilities/Terminal.app", windows: snaps),
    ])
    if let d = try? JSONEncoder().encode([full]), let back = try? JSONDecoder().decode([Workspace].self, from: d) {
        t.equal(back, [full], "workspace round-trips")
    } else { t.expect(false, "workspace encode/decode") }

    // Backoff
    let delays = WorkspaceRules.pollDelays()
    t.expect(!delays.isEmpty, "delays produced")
    t.near(delays[0], 0.1, "first delay")
    t.near(delays[1], 0.2, "doubles")
    t.expect(delays.max() ?? 0 <= 1.6 + 1e-9, "capped")
    t.expect(delays.reduce(0, +) <= WorkspaceRules.maxLaunchWait + 1e-9, "total within 10 s")
    t.expect(delays.reduce(0, +) >= WorkspaceRules.maxLaunchWait - 1.6, "uses most of the budget")
    t.expect(WorkspaceRules.pollDelays(total: 0).isEmpty, "zero budget")
    t.expect(WorkspaceRules.pollDelays(total: .infinity).isEmpty, "infinite budget rejected")

    // Fit to screens
    let main = ZRect(x: 0, y: 25, w: 1440, h: 875)
    let side = ZRect(x: 1440, y: 0, w: 1920, h: 1080)
    t.equal(WorkspaceRules.fit(ZRect(x: 100, y: 100, w: 800, h: 600), into: [main, side]), ZRect(x: 100, y: 100, w: 800, h: 600), "on-screen frame unchanged")
    t.equal(WorkspaceRules.fit(ZRect(x: 1500, y: 100, w: 800, h: 600), into: [main, side]), ZRect(x: 1500, y: 100, w: 800, h: 600), "second screen kept")
    t.equal(WorkspaceRules.fit(ZRect(x: 5000, y: 100, w: 800, h: 600), into: [main, side]), ZRect(x: 640, y: 100, w: 800, h: 600), "missing monitor → moved onto main")
    t.equal(WorkspaceRules.fit(ZRect(x: 0, y: 0, w: 3000, h: 2000), into: [main]), main, "oversize shrunk to screen")
    t.expect(WorkspaceRules.fit(main, into: []) == nil, "no screens")
    t.expect(WorkspaceRules.fit(ZRect(x: .nan, y: 0, w: 1, h: 1), into: [main]) == nil, "NaN frame")
}
