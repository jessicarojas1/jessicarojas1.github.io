import Foundation

/// A process holding one or more of the queried paths open.
public struct LockingProcess: Equatable, Hashable, Identifiable, Sendable {
    public var pid: Int32
    public var command: String
    /// Login name ("L" field), or the numeric uid when the login name is unknown.
    public var user: String
    public var uid: Int?
    /// Unique open paths, in first-seen order.
    public var paths: [String]

    public var id: Int32 { pid }

    public init(pid: Int32, command: String, user: String, uid: Int?, paths: [String]) {
        self.pid = pid
        self.command = command
        self.user = user
        self.uid = uid
        self.paths = paths
    }
}

/// Builds `lsof` arguments and parses its `-F pcuLn` field output.
///
/// Field output is one field per line, the first character naming the field:
/// `p` pid (starts a process set), `c` command, `u` uid, `L` login, `f` fd
/// (starts a file set), `n` name. Anything else is ignored.
public enum LsofParser {
    public static let executablePath = "/usr/sbin/lsof"
    /// Cap so a pathological folder scan cannot exhaust memory in the table.
    public static let maxPathsPerProcess = 5_000

    /// Arguments for `/usr/sbin/lsof`. Returns nil unless `path` is absolute and NUL-free.
    /// Files use `--` so no path can be read as an option; folders use `+D <dir>`
    /// (an absolute path always starts with "/", so it cannot be read as an option).
    public static func arguments(path: String, isDirectory: Bool) -> [String]? {
        guard path.hasPrefix("/"), !path.unicodeScalars.contains("\u{0}") else { return nil }
        if isDirectory { return ["-F", "pcuLn", "-w", "+D", path] }
        return ["-F", "pcuLn", "-w", "--", path]
    }

    /// Parses lsof field output. Robust to truncated output, blank lines, CRLF,
    /// unknown fields and garbage: malformed records are skipped, never trapped on.
    /// Processes are returned in first-seen order; a pid appearing twice is merged.
    public static func parse(_ output: String) -> [LockingProcess] {
        var order: [Int32] = []
        var byPid: [Int32: LockingProcess] = [:]
        var seenPaths: [Int32: Set<String>] = [:]
        var current: Int32?

        for rawLine in output.split(omittingEmptySubsequences: true, whereSeparator: { $0 == "\n" || $0 == "\r\n" }) {
            var line = Substring(rawLine)
            if line.hasSuffix("\r") { line = line.dropLast() }
            guard let tag = line.first else { continue }
            let value = String(line.dropFirst())
            switch tag {
            case "p":
                guard let pid = Int32(value), pid > 0 else { current = nil; continue }
                current = pid
                if byPid[pid] == nil {
                    byPid[pid] = LockingProcess(pid: pid, command: "", user: "", uid: nil, paths: [])
                    order.append(pid)
                }
            case "c":
                guard let pid = current, !value.isEmpty else { continue }
                byPid[pid]?.command = value
            case "u":
                guard let pid = current, let uid = Int(value), uid >= 0 else { continue }
                byPid[pid]?.uid = uid
            case "L":
                guard let pid = current, !value.isEmpty else { continue }
                byPid[pid]?.user = value
            case "n":
                guard let pid = current, !value.isEmpty else { continue }
                if seenPaths[pid, default: []].contains(value) { continue }
                guard (byPid[pid]?.paths.count ?? 0) < maxPathsPerProcess else { continue }
                seenPaths[pid, default: []].insert(value)
                byPid[pid]?.paths.append(value)
            default:
                continue  // 'f' and any unknown/garbage line
            }
        }

        return order.compactMap { pid in
            guard var p = byPid[pid] else { return nil }
            if p.command.isEmpty { p.command = "PID \(pid)" }
            if p.user.isEmpty { p.user = p.uid.map(String.init) ?? "?" }
            return p
        }
    }

    /// Interprets lsof's exit status. lsof exits 1 both when nothing has the path
    /// open and on real errors; the difference is whether it wrote to stderr.
    public enum Outcome: Equatable, Sendable {
        case found([LockingProcess])
        case nothingOpen
        case failed(String)
    }

    public static func outcome(status: Int32, stdout: String, stderr: String) -> Outcome {
        let procs = parse(stdout)
        if !procs.isEmpty { return .found(procs) }
        let err = stderr.trimmingCharacters(in: .whitespacesAndNewlines)
        if status == 0 || (status == 1 && err.isEmpty) { return .nothingOpen }
        let firstLine = err.split(separator: "\n").first.map(String.init) ?? "lsof exited with status \(status)"
        return .failed(firstLine)
    }
}
