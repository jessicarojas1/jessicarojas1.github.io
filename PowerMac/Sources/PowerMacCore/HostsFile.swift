import Foundation

/// One mapping line of /etc/hosts: `address host1 host2 … # comment`.
/// An inactive entry is the same line commented out with a leading `#`.
public struct HostsEntry: Equatable, Identifiable {
    public var id: UUID
    public var isActive: Bool
    public var address: String
    public var hostnames: [String]
    /// Trailing comment text without the leading `#` (trimmed). Empty when absent.
    public var comment: String

    /// The verbatim source line and the field values it parsed to. While the
    /// fields still equal these values, serialization emits the original text
    /// byte-for-byte, so an untouched file round-trips exactly (tabs, spacing,
    /// CRLF and all).
    fileprivate var origin: Origin?
    fileprivate struct Origin: Equatable {
        let raw: String
        let isActive: Bool
        let address: String
        let hostnames: [String]
        let comment: String
    }

    public init(id: UUID = UUID(), isActive: Bool = true, address: String, hostnames: [String], comment: String = "") {
        self.id = id
        self.isActive = isActive
        self.address = address
        self.hostnames = hostnames
        self.comment = comment
        self.origin = nil
    }

    /// True for the entries macOS needs to boot and resolve itself
    /// (localhost, broadcasthost). The editor locks these by default.
    public var isSystem: Bool {
        hostnames.contains { HostsFile.systemHostnames.contains($0.lowercased()) }
    }

    /// Fields exactly as they will be written (hostnames normalized).
    public var formattedLine: String {
        var s = (isActive ? "" : "# ") + address + "\t" + hostnames.map(HostsFile.normalizeHostname).joined(separator: " ")
        if !comment.isEmpty { s += " # " + comment }
        return s
    }

    /// A copy with a fresh identity and no link to the source line.
    public func duplicated() -> HostsEntry {
        HostsEntry(isActive: isActive, address: address, hostnames: hostnames, comment: comment)
    }

    fileprivate var serialized: String {
        if let o = origin, o.isActive == isActive, o.address == address, o.hostnames == hostnames, o.comment == comment {
            return o.raw
        }
        return formattedLine
    }
}

public enum HostsLine: Equatable {
    case entry(HostsEntry)
    /// Comment, blank, or any line PowerMac cannot safely model. Preserved verbatim.
    case verbatim(String)
}

public struct HostsValidationError: Equatable, CustomStringConvertible {
    public let entryID: UUID?
    public let message: String
    public init(entryID: UUID?, message: String) { self.entryID = entryID; self.message = message }
    public var description: String { message }
}

/// Parser / serializer / validator for the BSD hosts(5) format used by macOS.
public struct HostsFile: Equatable {
    public var lines: [HostsLine]
    /// Whether the source ended with a newline (kept so round-trips are exact).
    public var endsWithNewline: Bool

    public static let systemHostnames: Set<String> = ["localhost", "broadcasthost"]
    /// Refuse to load absurd inputs; ad-block hosts lists are a few MB at most.
    public static let maxBytes = 16 * 1024 * 1024

    public init(lines: [HostsLine] = [], endsWithNewline: Bool = true) {
        self.lines = lines
        self.endsWithNewline = endsWithNewline
    }

    // MARK: Parsing

    public init(parsing text: String) {
        // Split on scalars: "\r\n" is one Character, and components(separatedBy:) does
        // not split inside it on Linux (it does on macOS), which merged CRLF lines.
        var parts = text.unicodeScalars.split(separator: "\n", omittingEmptySubsequences: false).map { String($0) }
        if text.isEmpty {
            parts = []
            endsWithNewline = true
        } else if parts.last == "" {
            parts.removeLast()
            endsWithNewline = true
        } else {
            endsWithNewline = false
        }
        lines = parts.map(HostsFile.parseLine)
    }

    /// Lines that look like mappings but failed validation (bad IP, bad hostname)
    /// are kept verbatim rather than "fixed", so nothing is ever silently rewritten.
    static func parseLine(_ raw: String) -> HostsLine {
        // Parse without a trailing CR (CRLF files); `raw` keeps it for output.
        var body = Substring(raw)
        if body.hasSuffix("\r") { body = body.dropLast() }
        guard !body.contains("\0") else { return .verbatim(raw) }
        let trimmed = body.drop(while: { $0 == " " || $0 == "\t" })
        var active = true
        var content = trimmed
        if content.first == "#" {
            active = false
            content = content.dropFirst().drop(while: { $0 == " " || $0 == "\t" })
            // "##", "#!" etc. are prose / section markers, never entries.
            guard let f = content.first, f.isHexDigit || f == ":" else { return .verbatim(raw) }
        }
        var comment = ""
        if let hash = content.firstIndex(of: "#") {
            comment = content[content.index(after: hash)...].trimmingCharacters(in: .whitespaces)
            content = content[..<hash]
        }
        let tokens = content.split(whereSeparator: { $0 == " " || $0 == "\t" }).map(String.init)
        guard tokens.count >= 2, isValidAddress(tokens[0]) else { return .verbatim(raw) }
        let hosts = Array(tokens.dropFirst())
        guard hosts.allSatisfy(isValidHostname) else { return .verbatim(raw) }
        var e = HostsEntry(isActive: active, address: tokens[0], hostnames: hosts, comment: comment)
        e.origin = .init(raw: raw, isActive: active, address: tokens[0], hostnames: hosts, comment: comment)
        return .entry(e)
    }

    // MARK: Serialization

    public func serialized() -> String {
        var out = lines.map { line -> String in
            switch line {
            case .entry(let e): return e.serialized
            case .verbatim(let s): return s
            }
        }.joined(separator: "\n")
        if endsWithNewline && !lines.isEmpty { out += "\n" }
        return out
    }

    // MARK: Entry access

    public var entries: [HostsEntry] {
        lines.compactMap { if case .entry(let e) = $0 { return e } else { return nil } }
    }

    public func entry(id: UUID) -> HostsEntry? { entries.first { $0.id == id } }

    /// Replaces the entry with the same id. Returns false if not found.
    @discardableResult
    public mutating func update(_ entry: HostsEntry) -> Bool {
        guard let i = lineIndex(of: entry.id) else { return false }
        lines[i] = .entry(entry)
        return true
    }

    public mutating func append(_ entry: HostsEntry) { lines.append(.entry(entry)) }

    /// Inserts `entry` directly after the entry `afterID` (or appends).
    public mutating func insert(_ entry: HostsEntry, after afterID: UUID) {
        if let i = lineIndex(of: afterID) { lines.insert(.entry(entry), at: i + 1) } else { append(entry) }
    }

    public mutating func remove(ids: Set<UUID>) {
        lines.removeAll { if case .entry(let e) = $0 { return ids.contains(e.id) } else { return false } }
    }

    private func lineIndex(of id: UUID) -> Int? {
        lines.firstIndex { if case .entry(let e) = $0 { return e.id == id } else { return false } }
    }

    /// Lines kept verbatim that look like they were meant as mappings (not
    /// comments or blank). Shown to the user so they know why a line is not editable.
    public var unparsedMappingLines: [String] {
        lines.compactMap {
            guard case .verbatim(let s) = $0 else { return nil }
            let t = s.trimmingCharacters(in: .whitespaces.union(CharacterSet(charactersIn: "\r")))
            return (t.isEmpty || t.hasPrefix("#")) ? nil : s
        }
    }

    // MARK: Validation

    public static func validate(_ e: HostsEntry) -> [HostsValidationError] {
        var errs: [String] = []
        let fields = [e.address, e.comment] + e.hostnames
        if fields.contains(where: containsForbiddenCharacters) {
            errs.append("Fields must not contain line breaks or control characters.")
        }
        if !isValidAddress(e.address) { errs.append("“\(printable(e.address))” is not a valid IPv4 or IPv6 address.") }
        if e.hostnames.isEmpty { errs.append("At least one hostname is required.") }
        for h in e.hostnames where !isValidHostname(h) {
            errs.append("“\(printable(h))” is not a valid hostname (letters, digits and “-”, labels up to 63 characters, 253 total).")
        }
        return errs.map { HostsValidationError(entryID: e.id, message: $0) }
    }

    public func validate() -> [HostsValidationError] { entries.flatMap(HostsFile.validate) }

    /// Hostnames mapped by more than one *active* entry (a warning, not an error:
    /// IPv4 + IPv6 pairs for the same name are normal, so only same-family duplicates count).
    public func duplicateActiveHostnames() -> [String] {
        var seen: [String: Set<Bool>] = [:]
        var dups: Set<String> = []
        for e in entries where e.isActive {
            let v6 = e.address.contains(":")
            for h in e.hostnames.map({ HostsFile.normalizeHostname($0).lowercased() }) {
                if seen[h, default: []].contains(v6) { dups.insert(h) }
                seen[h, default: []].insert(v6)
            }
        }
        return dups.sorted()
    }

    static func containsForbiddenCharacters(_ s: String) -> Bool {
        s.unicodeScalars.contains { $0.value < 0x20 && $0 != "\t" || $0.value == 0x7F || $0 == "\u{2028}" || $0 == "\u{2029}" }
    }

    private static func printable(_ s: String) -> String {
        String(s.unicodeScalars.map { $0.value < 0x20 ? "?" : Character($0) }.prefix(80))
    }

    /// Splits the editor's space-separated hostnames field.
    public static func splitHostnames(_ s: String) -> [String] {
        s.split(whereSeparator: { $0 == " " || $0 == "\t" || $0 == "," }).map(String.init)
    }

    /// Removes one trailing dot ("example.com." → "example.com").
    public static func normalizeHostname(_ h: String) -> String {
        h.hasSuffix(".") && h.count > 1 ? String(h.dropLast()) : h
    }

    /// RFC 1123 hostname: labels of 1–63 [A-Za-z0-9-], not starting or ending
    /// with "-", total ≤ 253 after removing one optional trailing dot.
    public static func isValidHostname(_ raw: String) -> Bool {
        let h = normalizeHostname(raw)
        guard !h.isEmpty, h.utf8.count <= 253, !h.hasSuffix(".") else { return false }
        let labels = h.split(separator: ".", omittingEmptySubsequences: false)
        for l in labels {
            guard (1...63).contains(l.utf8.count), l.first != "-", l.last != "-" else { return false }
            guard l.utf8.allSatisfy({ ($0 >= 0x30 && $0 <= 0x39) || ($0 >= 0x41 && $0 <= 0x5A) || ($0 >= 0x61 && $0 <= 0x7A) || $0 == 0x2D })
            else { return false }
        }
        // An all-numeric dotted name would be read as an address by resolvers.
        if labels.allSatisfy({ $0.allSatisfy(\.isASCIIDigit) }) { return false }
        return true
    }

    public static func isValidAddress(_ s: String) -> Bool { isValidIPv4(s) || isValidIPv6(s) }

    /// Strict dotted-quad: exactly four 0–255 decimal parts, no leading zeros
    /// (which some resolvers read as octal), no whitespace or signs.
    public static func isValidIPv4(_ s: String) -> Bool {
        let parts = s.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return false }
        for p in parts {
            guard (1...3).contains(p.utf8.count), p.allSatisfy(\.isASCIIDigit) else { return false }
            if p.count > 1 && p.first == "0" { return false }
            guard let v = Int(p), v <= 255 else { return false }
        }
        return true
    }

    /// RFC 4291 text forms: full, "::"-compressed, embedded IPv4 tail, optional
    /// RFC 4007 zone id ("fe80::1%lo0").
    public static func isValidIPv6(_ s: String) -> Bool {
        var addr = Substring(s)
        if let pct = addr.firstIndex(of: "%") {
            let zone = addr[addr.index(after: pct)...]
            guard !zone.isEmpty, zone.utf8.count <= 64,
                  zone.allSatisfy({ $0.isASCII && ($0.isLetter || $0.isNumber || $0 == "_" || $0 == "-" || $0 == ".") })
            else { return false }
            addr = addr[..<pct]
        }
        guard !addr.isEmpty, addr.utf8.count <= 45 else { return false }
        let halves = addr.components(separatedBy: "::")
        guard halves.count <= 2 else { return false }

        func groups(_ part: String, allowV4Tail: Bool) -> Int? {
            if part.isEmpty { return 0 }
            let gs = part.split(separator: ":", omittingEmptySubsequences: false)
            var count = 0
            for (i, g) in gs.enumerated() {
                if allowV4Tail && i == gs.count - 1 && g.contains(".") {
                    guard isValidIPv4(String(g)) else { return nil }
                    count += 2
                } else {
                    guard (1...4).contains(g.utf8.count), g.allSatisfy(\.isHexDigit), g.allSatisfy(\.isASCII) else { return nil }
                    count += 1
                }
            }
            return count
        }

        if halves.count == 1 {
            return groups(halves[0], allowV4Tail: true) == 8
        }
        guard let l = groups(halves[0], allowV4Tail: false), let r = groups(halves[1], allowV4Tail: true) else { return false }
        return l + r <= 7
    }
}

private extension Character {
    var isASCIIDigit: Bool { ("0"..."9").contains(self) }
}
