import Foundation

// Portable PowerRename engine: computes the new name for each item and
// classifies it. It never touches the file system; the app performs the
// renames for rows whose status is `.willRename`.

public enum RenameScope: String, Codable, CaseIterable, Identifiable, Sendable {
    case nameOnly, extensionOnly, both
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .nameOnly: return "Name only"
        case .extensionOnly: return "Extension only"
        case .both: return "Name and extension"
        }
    }
}

public enum RenameTextFormat: String, Codable, CaseIterable, Identifiable, Sendable {
    case none, lowercase, uppercase, titleCase, capitalizeEachWord
    public var id: String { rawValue }
    public var label: String {
        switch self {
        case .none: return "None"
        case .lowercase: return "lowercase"
        case .uppercase: return "UPPERCASE"
        case .titleCase: return "Title Case"
        case .capitalizeEachWord: return "Capitalize Each Word"
        }
    }
}

public struct RenameOptions: Codable, Equatable, Sendable {
    public var search: String = ""
    public var replace: String = ""
    public var useRegex = false
    public var caseSensitive = false
    public var matchAll = true
    public var scope: RenameScope = .nameOnly
    public var format: RenameTextFormat = .none
    /// When on, `${n}` in the replacement is substituted with the item's counter.
    public var enumerate = false
    public var counterStart = 1
    public var counterStep = 1
    /// Minimum digits; the counter is zero-padded to this width (0 = no padding).
    public var counterPadding = 0
    public var includeFiles = true
    public var includeFolders = true

    public init() {}

    public static let counterToken = "${n}"
    public static let maxPadding = 12
}

/// One entry to rename. `directory` groups items for conflict detection:
/// names only collide within the same parent directory.
public struct RenameItem: Equatable, Sendable {
    public var name: String
    public var isDirectory: Bool
    public var directory: String

    public init(name: String, isDirectory: Bool = false, directory: String = "") {
        self.name = name
        self.isDirectory = isDirectory
        self.directory = directory
    }
}

public enum RenameStatus: Equatable, Sendable {
    /// The computed name equals the original.
    case unchanged
    /// Filtered out by "include files" / "include folders".
    case excluded
    case willRename
    case invalid(String)
    case conflict(String)

    public var label: String {
        switch self {
        case .unchanged: return "Unchanged"
        case .excluded: return "Excluded"
        case .willRename: return "Will rename"
        case .invalid(let r): return "Invalid: \(r)"
        case .conflict(let r): return "Conflict: \(r)"
        }
    }
}

public struct RenameResult: Equatable, Sendable {
    public var original: String
    public var renamed: String
    public var status: RenameStatus

    public init(original: String, renamed: String, status: RenameStatus) {
        self.original = original
        self.renamed = renamed
        self.status = status
    }
}

public enum RenameEngineError: Error, Equatable, CustomStringConvertible {
    case invalidRegex(String)
    public var description: String {
        switch self { case .invalidRegex(let m): return "Invalid regular expression: \(m)" }
    }
}

public enum RenameEngine {
    public static let maxNameBytes = 255

    /// Computes results for `items`, in order.
    ///
    /// - Parameter existingNames: per-directory listing of names already present on disk
    ///   (keyed by `RenameItem.directory`). Names belonging to batch items are handled
    ///   automatically; other names block a rename to the same (case-insensitive) name.
    /// - Throws: `RenameEngineError.invalidRegex` when `useRegex` is on and the pattern
    ///   does not compile. Never traps on user input.
    public static func preview(_ items: [RenameItem], options o: RenameOptions,
                               existingNames: [String: Set<String>] = [:]) throws -> [RenameResult] {
        let regex = try makeRegex(o)
        var results: [RenameResult] = []
        results.reserveCapacity(items.count)

        var counterIndex = 0
        for item in items {
            let included = item.isDirectory ? o.includeFolders : o.includeFiles
            guard included else {
                results.append(RenameResult(original: item.name, renamed: item.name, status: .excluded))
                continue
            }
            let counter: String?
            if o.enumerate {
                counter = counterString(index: counterIndex, options: o)
                if counter == nil {
                    results.append(RenameResult(original: item.name, renamed: item.name, status: .invalid("counter overflow")))
                    counterIndex += 1
                    continue
                }
            } else {
                counter = nil
            }
            counterIndex += 1
            let newName = transform(item, regex: regex, counter: counter, options: o)
            if newName == item.name {
                results.append(RenameResult(original: item.name, renamed: newName, status: .unchanged))
            } else if let problem = validate(newName) {
                results.append(RenameResult(original: item.name, renamed: newName, status: .invalid(problem)))
            } else {
                results.append(RenameResult(original: item.name, renamed: newName, status: .willRename))
            }
        }
        resolveConflicts(items, &results, existingNames: existingNames)
        return results
    }

    /// Returns nil when `name` is a valid macOS file name, otherwise the reason.
    public static func validate(_ name: String) -> String? {
        if name.isEmpty || name.trimmingCharacters(in: .whitespaces).isEmpty { return "empty name" }
        if name == "." || name == ".." { return "reserved name" }
        if name.contains("/") { return "contains “/”" }
        if name.contains(":") { return "contains “:”" }
        if name.unicodeScalars.contains("\u{0}") { return "contains NUL" }
        if name.utf8.count > maxNameBytes { return "longer than \(maxNameBytes) bytes" }
        return nil
    }

    /// Splits "photo.tar.gz" into ("photo.tar", "gz"). Dot-files (".zshrc"), names ending
    /// in "." and directories have no extension.
    public static func splitExtension(_ name: String, isDirectory: Bool) -> (stem: String, ext: String) {
        guard !isDirectory, let dot = name.lastIndex(of: "."), dot != name.startIndex,
              name.index(after: dot) != name.endIndex else { return (name, "") }
        return (String(name[..<dot]), String(name[name.index(after: dot)...]))
    }

    /// Case- and Unicode-normalization-insensitive comparison key (APFS default).
    public static func foldName(_ s: String) -> String {
        s.precomposedStringWithCanonicalMapping.lowercased()
    }

    // MARK: Internals

    static func makeRegex(_ o: RenameOptions) throws -> NSRegularExpression? {
        guard !o.search.isEmpty else { return nil }
        let pattern = o.useRegex ? o.search : NSRegularExpression.escapedPattern(for: o.search)
        do {
            return try NSRegularExpression(pattern: pattern, options: o.caseSensitive ? [] : [.caseInsensitive])
        } catch {
            throw RenameEngineError.invalidRegex(o.search)
        }
    }

    static func counterString(index: Int, options o: RenameOptions) -> String? {
        let (mul, o1) = index.multipliedReportingOverflow(by: o.counterStep)
        guard !o1 else { return nil }
        let (value, o2) = o.counterStart.addingReportingOverflow(mul)
        guard !o2, value != Int.min else { return nil }
        let pad = min(max(o.counterPadding, 0), RenameOptions.maxPadding)
        var digits = String(abs(value))
        if digits.count < pad { digits = String(repeating: "0", count: pad - digits.count) + digits }
        return value < 0 ? "-" + digits : digits
    }

    static func transform(_ item: RenameItem, regex: NSRegularExpression?, counter: String?, options o: RenameOptions) -> String {
        let (stem, ext) = splitExtension(item.name, isDirectory: item.isDirectory)
        func apply(_ part: String) -> String {
            var s = part
            if let regex {
                var template = o.replace
                if let counter { template = template.replacingOccurrences(of: RenameOptions.counterToken, with: counter) }
                // Literal mode: the replacement is plain text, so "$1" or "\" are not special.
                if !o.useRegex { template = NSRegularExpression.escapedTemplate(for: template) }
                let ns = s as NSString
                let full = NSRange(location: 0, length: ns.length)
                if o.matchAll {
                    s = regex.stringByReplacingMatches(in: s, options: [], range: full, withTemplate: template)
                } else if let m = regex.firstMatch(in: s, options: [], range: full) {
                    let rep = regex.replacementString(for: m, in: s, offset: 0, template: template)
                    s = ns.replacingCharacters(in: m.range, with: rep)
                }
            }
            return format(s, o.format)
        }
        switch o.scope {
        case .both:
            return apply(item.name)
        case .nameOnly:
            let newStem = apply(stem)
            return ext.isEmpty ? newStem : "\(newStem).\(ext)"
        case .extensionOnly:
            // Directories never get an extension.
            if item.isDirectory { return item.name }
            let newExt = apply(ext)
            return newExt.isEmpty ? stem : "\(stem).\(newExt)"
        }
    }

    /// Words of a title that stay lowercase unless first or last (Title Case only).
    static let minorWords: Set<String> = ["a", "an", "and", "as", "at", "but", "by", "for", "in", "nor",
                                          "of", "on", "or", "the", "to", "vs", "via", "with"]

    public static func format(_ s: String, _ f: RenameTextFormat) -> String {
        switch f {
        case .none: return s
        case .lowercase: return s.lowercased()
        case .uppercase: return s.uppercased()
        case .titleCase, .capitalizeEachWord:
            // Tokenize into alternating word / separator runs so separators are preserved.
            var tokens: [(text: String, isWord: Bool)] = []
            for ch in s {
                let isWord = ch.isLetter || ch.isNumber || ch == "'" || ch == "’"
                if let last = tokens.last, last.isWord == isWord {
                    tokens[tokens.count - 1].text.append(ch)
                } else {
                    tokens.append((String(ch), isWord))
                }
            }
            let wordIdx = tokens.indices.filter { tokens[$0].isWord }
            var out = ""
            for (i, tok) in tokens.enumerated() {
                guard tok.isWord else { out += tok.text; continue }
                let lower = tok.text.lowercased()
                let isEdge = i == wordIdx.first || i == wordIdx.last
                if f == .titleCase, !isEdge, minorWords.contains(lower) {
                    out += lower
                } else {
                    out += lower.prefix(1).uppercased() + lower.dropFirst()
                }
            }
            return out
        }
    }

    /// Marks `.willRename` rows whose target collides (case-insensitively, within the
    /// same directory) with another row's final name or with an untouched file on disk.
    /// Iterates to a fixed point: a row that is demoted keeps its original name, which
    /// can in turn block another row.
    static func resolveConflicts(_ items: [RenameItem], _ results: inout [RenameResult],
                                 existingNames: [String: Set<String>]) {
        // Names on disk that do not belong to any batch item, per directory.
        var outside: [String: Set<String>] = [:]
        var batchOriginals: [String: Set<String>] = [:]
        for item in items { batchOriginals[item.directory, default: []].insert(foldName(item.name)) }
        for (dir, names) in existingNames {
            let originals = batchOriginals[dir] ?? []
            outside[dir] = Set(names.map(foldName)).subtracting(originals)
        }

        var changed = true
        var guardCount = 0
        while changed, guardCount <= items.count {
            changed = false
            guardCount += 1
            var counts: [String: Int] = [:]
            for (i, item) in items.enumerated() {
                let final = results[i].status == .willRename ? results[i].renamed : results[i].original
                counts[item.directory + "\u{0}" + foldName(final), default: 0] += 1
            }
            for (i, item) in items.enumerated() where results[i].status == .willRename {
                let key = foldName(results[i].renamed)
                if outside[item.directory]?.contains(key) == true {
                    results[i].status = .conflict("a file with that name already exists")
                    changed = true
                } else if (counts[item.directory + "\u{0}" + key] ?? 0) > 1 {
                    results[i].status = .conflict("another item would get the same name")
                    changed = true
                }
            }
        }
    }
}
