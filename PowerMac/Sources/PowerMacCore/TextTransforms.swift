import Foundation

/// Every clipboard transform Advanced Paste offers, in panel order.
public enum TextTransformKind: String, CaseIterable, Codable, Identifiable {
    case plainText, markdown, jsonPretty, jsonMinify, csvToJSON
    case uppercase, lowercase, titleCase, trimWhitespace, removeLineBreaks
    case sortLines, removeDuplicateLines, urlEncode, urlDecode, base64Encode, base64Decode, jsonEscape

    public var id: String { rawValue }

    public var label: String {
        switch self {
        case .plainText: return "Plain text"
        case .markdown: return "Markdown"
        case .jsonPretty: return "JSON — pretty-print"
        case .jsonMinify: return "JSON — minify"
        case .csvToJSON: return "CSV / TSV → JSON array"
        case .uppercase: return "UPPERCASE"
        case .lowercase: return "lowercase"
        case .titleCase: return "Title Case"
        case .trimWhitespace: return "Trim whitespace"
        case .removeLineBreaks: return "Remove line breaks"
        case .sortLines: return "Sort lines"
        case .removeDuplicateLines: return "Remove duplicate lines"
        case .urlEncode: return "URL encode"
        case .urlDecode: return "URL decode"
        case .base64Encode: return "Base64 encode"
        case .base64Decode: return "Base64 decode"
        case .jsonEscape: return "Escape for JSON string"
        }
    }

    public var symbol: String {
        switch self {
        case .plainText: return "textformat"
        case .markdown: return "number"
        case .jsonPretty, .jsonMinify, .csvToJSON, .jsonEscape: return "curlybraces"
        case .uppercase, .lowercase, .titleCase: return "textformat.size"
        case .trimWhitespace, .removeLineBreaks: return "scissors"
        case .sortLines, .removeDuplicateLines: return "arrow.up.arrow.down"
        case .urlEncode, .urlDecode: return "link"
        case .base64Encode, .base64Decode: return "lock.doc"
        }
    }
}

public enum TextTransformError: Error, Equatable, CustomStringConvertible {
    case empty
    case tooLarge(limit: Int)
    case invalidJSON(String)
    case invalidCSV(String)
    case invalidPercentEncoding
    case invalidBase64
    case notUTF8

    public var description: String {
        switch self {
        case .empty: return "The clipboard text is empty."
        case .tooLarge(let n): return "Text is too large (limit \(n) characters)."
        case .invalidJSON(let m): return "Not valid JSON: \(m)"
        case .invalidCSV(let m): return "Not valid CSV: \(m)"
        case .invalidPercentEncoding: return "Not valid URL (percent) encoding."
        case .invalidBase64: return "Not valid Base64."
        case .notUTF8: return "Decoded bytes are not UTF-8 text."
        }
    }
}

public enum TextTransforms {
    /// Upper bound for local transforms (UTF-8 bytes) so the panel never stalls.
    public static let maxInputBytes = 4 * 1024 * 1024

    /// Applies `kind` to `text`. `html` is the pasteboard's HTML flavor, if any
    /// (used by Markdown).
    public static func apply(_ kind: TextTransformKind, text: String, html: String? = nil) throws -> String {
        guard text.utf8.count <= maxInputBytes, (html?.utf8.count ?? 0) <= maxInputBytes else {
            throw TextTransformError.tooLarge(limit: maxInputBytes)
        }
        if text.isEmpty && (html ?? "").isEmpty { throw TextTransformError.empty }
        switch kind {
        case .plainText: return text.isEmpty ? htmlToPlainText(html ?? "") : text
        case .markdown:
            if let html, !html.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty { return htmlToMarkdown(html) }
            return text
        case .jsonPretty: return try formatJSON(text, pretty: true)
        case .jsonMinify: return try formatJSON(text, pretty: false)
        case .csvToJSON: return try csvToJSON(text)
        case .uppercase: return text.uppercased()
        case .lowercase: return text.lowercased()
        case .titleCase: return titleCase(text)
        case .trimWhitespace: return trimWhitespace(text)
        case .removeLineBreaks: return removeLineBreaks(text)
        case .sortLines: return sortLines(text)
        case .removeDuplicateLines: return removeDuplicateLines(text)
        case .urlEncode: return urlEncode(text)
        case .urlDecode: return try urlDecode(text)
        case .base64Encode: return Data(text.utf8).base64EncodedString()
        case .base64Decode: return try base64Decode(text)
        case .jsonEscape: return jsonEscape(text)
        }
    }

    // MARK: Case

    /// Capitalizes the first letter of each word and lowercases the rest.
    /// Word starts: beginning of text, after whitespace, or after ( [ { " / -.
    /// Apostrophes do not start words ("don't" → "Don't").
    public static func titleCase(_ s: String) -> String {
        var out = ""
        out.reserveCapacity(s.count)
        var atWordStart = true
        for ch in s {
            if ch.isLetter || ch.isNumber {
                out += atWordStart ? ch.uppercased() : ch.lowercased()
                atWordStart = false
            } else {
                out.append(ch)
                if ch.isWhitespace || "([{\"/-–—".contains(ch) { atWordStart = true }
            }
        }
        return out
    }

    // MARK: Lines

    private static func splitLines(_ s: String) -> (lines: [String], trailingNewline: Bool) {
        let normalized = s.replacingOccurrences(of: "\r\n", with: "\n").replacingOccurrences(of: "\r", with: "\n")
        var lines = normalized.components(separatedBy: "\n")
        let trailing = normalized.hasSuffix("\n")
        if trailing { lines.removeLast() }
        return (lines, trailing)
    }

    /// Trims the whole text and trailing whitespace on every line. Leading
    /// indentation inside the text is kept (it is often meaningful, e.g. code).
    public static func trimWhitespace(_ s: String) -> String {
        let (lines, _) = splitLines(s)
        let trimmedLines = lines.map { line -> String in
            var l = Substring(line)
            while let last = l.last, last.isWhitespace { l = l.dropLast() }
            return String(l)
        }
        return trimmedLines.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// Joins lines with single spaces (reflows text copied from PDFs/terminals).
    public static func removeLineBreaks(_ s: String) -> String {
        let (lines, _) = splitLines(s.replacingOccurrences(of: "\u{2028}", with: "\n").replacingOccurrences(of: "\u{2029}", with: "\n"))
        return lines.map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// Case-insensitive, number-aware ("file2" < "file10"), stable sort.
    public static func sortLines(_ s: String) -> String {
        let (lines, trailing) = splitLines(s)
        let sorted = lines.enumerated().sorted { a, b in
            let r = a.element.compare(b.element, options: [.caseInsensitive, .numeric])
            if r == .orderedSame { return a.offset < b.offset }
            return r == .orderedAscending
        }.map(\.element)
        return sorted.joined(separator: "\n") + (trailing ? "\n" : "")
    }

    /// Keeps the first occurrence of each exact line, in order.
    public static func removeDuplicateLines(_ s: String) -> String {
        let (lines, trailing) = splitLines(s)
        var seen = Set<String>()
        let kept = lines.filter { seen.insert($0).inserted }
        return kept.joined(separator: "\n") + (trailing ? "\n" : "")
    }

    // MARK: Encoding

    /// RFC 3986 component encoding: everything except unreserved characters.
    public static func urlEncode(_ s: String) -> String {
        var allowed = CharacterSet()
        allowed.insert(charactersIn: "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
        return s.addingPercentEncoding(withAllowedCharacters: allowed) ?? s
    }

    /// Decodes percent escapes. "+" is left as-is (it is only a space in form bodies).
    public static func urlDecode(_ s: String) throws -> String {
        guard let d = s.removingPercentEncoding else { throw TextTransformError.invalidPercentEncoding }
        return d
    }

    /// Accepts standard and URL-safe alphabets, missing padding, and embedded whitespace.
    public static func base64Decode(_ s: String) throws -> String {
        var b = s.filter { !$0.isWhitespace }
        b = b.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        guard !b.isEmpty else { throw TextTransformError.invalidBase64 }
        let rem = b.utf8.count % 4
        if rem == 1 { throw TextTransformError.invalidBase64 }
        if rem > 0 { b += String(repeating: "=", count: 4 - rem) }
        guard let data = Data(base64Encoded: b) else { throw TextTransformError.invalidBase64 }
        guard let str = String(data: data, encoding: .utf8) else { throw TextTransformError.notUTF8 }
        return str
    }

    /// Escapes text for use *inside* a JSON string literal (no surrounding quotes).
    /// U+2028/2029 are escaped too so the result is also safe in JavaScript source.
    public static func jsonEscape(_ s: String) -> String {
        var out = ""
        out.reserveCapacity(s.utf8.count + 8)
        for u in s.unicodeScalars {
            switch u {
            case "\"": out += "\\\""
            case "\\": out += "\\\\"
            case "\n": out += "\\n"
            case "\r": out += "\\r"
            case "\t": out += "\\t"
            case "\u{08}": out += "\\b"
            case "\u{0C}": out += "\\f"
            case "\u{2028}": out += "\\u2028"
            case "\u{2029}": out += "\\u2029"
            default:
                if u.value < 0x20 || u.value == 0x7F {
                    out += String(format: "\\u%04x", u.value)
                } else {
                    out.unicodeScalars.append(u)
                }
            }
        }
        return out
    }

    // MARK: JSON

    /// Validates with JSONSerialization, then re-emits the original tokens so key
    /// order and number spelling are preserved exactly (JSONSerialization would
    /// reorder keys and may reformat numbers).
    public static func formatJSON(_ s: String, pretty: Bool) throws -> String {
        let src = s.trimmingCharacters(in: .whitespacesAndNewlines.union(CharacterSet(charactersIn: "\u{FEFF}")))
        guard !src.isEmpty else { throw TextTransformError.empty }
        do {
            _ = try JSONSerialization.jsonObject(with: Data(src.utf8), options: [.fragmentsAllowed])
        } catch {
            let ns = error as NSError
            let detail = (ns.userInfo["NSDebugDescription"] as? String) ?? ns.localizedDescription
            throw TextTransformError.invalidJSON(detail)
        }
        var out = ""
        out.reserveCapacity(src.utf8.count + (pretty ? src.utf8.count / 2 : 0))
        var depth = 0
        var inString = false
        var escaped = false
        let scalars = Array(src.unicodeScalars)
        var i = 0
        func newline() { out += "\n" + String(repeating: "  ", count: depth) }
        func nextNonSpace(_ from: Int) -> Unicode.Scalar? {
            var j = from
            while j < scalars.count {
                let c = scalars[j]
                if c != " " && c != "\n" && c != "\r" && c != "\t" { return c }
                j += 1
            }
            return nil
        }
        while i < scalars.count {
            let c = scalars[i]
            if inString {
                out.unicodeScalars.append(c)
                if escaped { escaped = false } else if c == "\\" { escaped = true } else if c == "\"" { inString = false }
                i += 1
                continue
            }
            switch c {
            case " ", "\n", "\r", "\t":
                break
            case "\"":
                inString = true
                out.unicodeScalars.append(c)
            case "{", "[":
                out.unicodeScalars.append(c)
                let close: Unicode.Scalar = c == "{" ? "}" : "]"
                if nextNonSpace(i + 1) == close {
                    // Keep empty containers compact: {} and [].
                    var j = i + 1
                    while scalars[j] != close { j += 1 }
                    out.unicodeScalars.append(close)
                    i = j
                } else {
                    depth += 1
                    if pretty { newline() }
                }
            case "}", "]":
                depth -= 1
                if pretty { newline() }
                out.unicodeScalars.append(c)
            case ",":
                out += ","
                if pretty { newline() }
            case ":":
                out += pretty ? ": " : ":"
            default:
                out.unicodeScalars.append(c)
            }
            i += 1
        }
        return out
    }

    /// Encodes a Swift string as a JSON string literal (with quotes).
    public static func jsonStringLiteral(_ s: String) -> String { "\"" + jsonEscape(s) + "\"" }

    // MARK: CSV

    /// RFC 4180 parser: `delimiter` separated fields, double-quoted fields may
    /// contain delimiters, line breaks and "" (escaped quote). CRLF, LF and CR
    /// all end a record. A trailing newline does not produce an empty record;
    /// blank lines are skipped.
    public static func parseCSV(_ s: String, delimiter: Character = ",") throws -> [[String]] {
        var rows: [[String]] = []
        var row: [String] = []
        var field = ""
        var inQuotes = false
        var afterQuote = false   // just closed a quoted field
        var fieldStarted = false
        var line = 1
        var chars = Array(s)
        if chars.first == "\u{FEFF}" { chars.removeFirst() }
        var i = 0

        func endRecord() {
            row.append(field)
            if !(row.count == 1 && row[0].isEmpty && !fieldStarted) { rows.append(row) }
            row = []
            field = ""
            fieldStarted = false
            afterQuote = false
        }

        while i < chars.count {
            let c = chars[i]
            if inQuotes {
                if c == "\"" {
                    if i + 1 < chars.count && chars[i + 1] == "\"" {
                        field.append("\""); i += 2; continue
                    }
                    inQuotes = false
                    afterQuote = true
                } else {
                    if c == "\n" || c == "\r\n" || c == "\r" { line += 1 }
                    field.append(c)
                }
                i += 1
                continue
            }
            switch c {
            case "\"":
                guard field.isEmpty && !afterQuote else {
                    throw TextTransformError.invalidCSV("unexpected quote on line \(line)")
                }
                inQuotes = true
                fieldStarted = true
            case delimiter:
                row.append(field)
                field = ""
                fieldStarted = true
                afterQuote = false
            case "\r\n", "\n", "\r":
                endRecord()
                line += 1
            default:
                if afterQuote {
                    throw TextTransformError.invalidCSV("text after closing quote on line \(line)")
                }
                field.append(c)
                fieldStarted = true
            }
            i += 1
        }
        if inQuotes { throw TextTransformError.invalidCSV("unterminated quoted field starting before line \(line)") }
        if fieldStarted || !field.isEmpty || !row.isEmpty { endRecord() }
        return rows
    }

    /// Picks the delimiter from the first line: more tabs than commas → TSV,
    /// more semicolons than commas → ";" (European CSV), otherwise ",".
    public static func detectDelimiter(_ s: String) -> Character {
        let firstLine = s.prefix { $0 != "\n" && $0 != "\r" && $0 != "\r\n" }
        let tabs = firstLine.filter { $0 == "\t" }.count
        let commas = firstLine.filter { $0 == "," }.count
        let semis = firstLine.filter { $0 == ";" }.count
        if tabs > commas && tabs >= semis { return "\t" }
        if semis > commas { return ";" }
        return ","
    }

    /// First record = headers. Empty headers become "columnN"; duplicates get
    /// "_2", "_3"…; extra cells get "columnN" keys; missing cells are "".
    public static func csvToJSON(_ s: String) throws -> String {
        let rows = try parseCSV(s, delimiter: detectDelimiter(s))
        guard let header = rows.first else { throw TextTransformError.invalidCSV("no rows") }
        var keys: [String] = []
        var used = Set<String>()
        func uniqueKey(_ base: String) -> String {
            var k = base, n = 2
            while used.contains(k) { k = "\(base)_\(n)"; n += 1 }
            used.insert(k)
            return k
        }
        for (i, h) in header.enumerated() {
            let t = h.trimmingCharacters(in: .whitespaces)
            keys.append(uniqueKey(t.isEmpty ? "column\(i + 1)" : t))
        }
        let body = rows.dropFirst()
        if body.isEmpty { return "[]" }
        var out = "[\n"
        for (ri, r) in body.enumerated() {
            while keys.count < r.count { keys.append(uniqueKey("column\(keys.count + 1)")) }
            out += "  {\n"
            let pairs = keys.indices.map { ki -> String in
                let v = ki < r.count ? r[ki] : ""
                return "    " + jsonStringLiteral(keys[ki]) + ": " + jsonStringLiteral(v)
            }
            out += pairs.joined(separator: ",\n") + "\n  }" + (ri == body.count - 1 ? "\n" : ",\n")
        }
        return out + "]"
    }

    // MARK: HTML

    private enum HTMLToken {
        case text(String)
        case open(name: String, attrs: [String: String], selfClosing: Bool)
        case close(String)
    }

    /// Content of these elements is dropped entirely.
    private static let skippedElements: Set<String> = ["script", "style", "head", "title", "noscript", "template", "svg", "iframe", "object"]

    private static func tokenize(_ html: String) -> [HTMLToken] {
        var tokens: [HTMLToken] = []
        let c = Array(html.unicodeScalars)
        var i = 0
        var text = String.UnicodeScalarView()
        func flush() {
            if !text.isEmpty { tokens.append(.text(String(text))); text = String.UnicodeScalarView() }
        }
        func lower(_ s: String) -> String { s.lowercased() }
        while i < c.count {
            if c[i] != "<" { text.append(c[i]); i += 1; continue }
            // Comment / doctype / CDATA
            if i + 3 < c.count && c[i + 1] == "!" && c[i + 2] == "-" && c[i + 3] == "-" {
                flush()
                var j = i + 4
                while j + 2 < c.count && !(c[j] == "-" && c[j + 1] == "-" && c[j + 2] == ">") { j += 1 }
                i = min(c.count, j + 3)
                continue
            }
            if i + 1 < c.count && (c[i + 1] == "!" || c[i + 1] == "?") {
                flush()
                var j = i + 1
                while j < c.count && c[j] != ">" { j += 1 }
                i = j + 1
                continue
            }
            let isClose = i + 1 < c.count && c[i + 1] == "/"
            var j = i + (isClose ? 2 : 1)
            guard j < c.count, c[j].properties.isAlphabetic else { text.append(c[i]); i += 1; continue }
            flush()
            var name = String.UnicodeScalarView()
            while j < c.count, c[j].properties.isAlphabetic || ("0"..."9").contains(c[j]) || c[j] == "-" || c[j] == ":" {
                name.append(c[j]); j += 1
            }
            let tagName = lower(String(name))
            var attrs: [String: String] = [:]
            var selfClosing = false
            // Attributes
            while j < c.count && c[j] != ">" {
                if c[j] == "/" { selfClosing = true; j += 1; continue }
                if c[j] == " " || c[j] == "\n" || c[j] == "\t" || c[j] == "\r" { j += 1; continue }
                var an = String.UnicodeScalarView()
                while j < c.count, c[j] != "=", c[j] != ">", c[j] != " ", c[j] != "\n", c[j] != "\t", c[j] != "/" {
                    an.append(c[j]); j += 1
                }
                if an.isEmpty { j += 1; continue }
                var value = ""
                while j < c.count && (c[j] == " " || c[j] == "\n" || c[j] == "\t") { j += 1 }
                if j < c.count && c[j] == "=" {
                    j += 1
                    while j < c.count && (c[j] == " " || c[j] == "\n" || c[j] == "\t") { j += 1 }
                    var v = String.UnicodeScalarView()
                    if j < c.count && (c[j] == "\"" || c[j] == "'") {
                        let q = c[j]; j += 1
                        while j < c.count && c[j] != q { v.append(c[j]); j += 1 }
                        j += 1
                    } else {
                        while j < c.count, c[j] != " ", c[j] != ">", c[j] != "\n", c[j] != "\t" { v.append(c[j]); j += 1 }
                    }
                    value = decodeEntities(String(v))
                }
                selfClosing = false
                attrs[lower(String(an))] = value
            }
            i = j + 1
            if isClose {
                tokens.append(.close(tagName))
            } else {
                tokens.append(.open(name: tagName, attrs: attrs, selfClosing: selfClosing))
                if skippedElements.contains(tagName) && !selfClosing {
                    // Skip raw content up to the matching close tag.
                    let closeTag = Array("</\(tagName)".unicodeScalars)
                    var k = i
                    search: while k < c.count {
                        if c[k] == "<" && k + closeTag.count <= c.count {
                            var match = true
                            for (o, s) in closeTag.enumerated() where String(c[k + o]).lowercased() != String(s) { match = false; break }
                            if match { break search }
                        }
                        k += 1
                    }
                    var e = k
                    while e < c.count && c[e] != ">" { e += 1 }
                    tokens.append(.close(tagName))
                    i = e + 1
                }
            }
        }
        flush()
        return tokens
    }

    private static let namedEntities: [String: String] = [
        "amp": "&", "lt": "<", "gt": ">", "quot": "\"", "apos": "'", "nbsp": "\u{00A0}",
        "mdash": "—", "ndash": "–", "hellip": "…", "copy": "©", "reg": "®", "trade": "™",
        "lsquo": "‘", "rsquo": "’", "ldquo": "“", "rdquo": "”", "bull": "•", "middot": "·",
        "laquo": "«", "raquo": "»", "times": "×", "divide": "÷", "deg": "°", "euro": "€",
        "pound": "£", "yen": "¥", "cent": "¢", "sect": "§", "para": "¶", "shy": "\u{00AD}",
        "larr": "←", "rarr": "→", "uarr": "↑", "darr": "↓", "zwj": "\u{200D}", "zwnj": "\u{200C}",
    ]

    /// Decodes named (common set), decimal and hex character references.
    /// Unknown or malformed references are left as written.
    public static func decodeEntities(_ s: String) -> String {
        guard s.contains("&") else { return s }
        var out = ""
        var i = s.startIndex
        while i < s.endIndex {
            let ch = s[i]
            guard ch == "&", let semi = s[i...].prefix(12).firstIndex(of: ";") else {
                out.append(ch); i = s.index(after: i); continue
            }
            let name = s[s.index(after: i)..<semi]
            var decoded: String?
            if name.hasPrefix("#x") || name.hasPrefix("#X") {
                if let v = UInt32(name.dropFirst(2), radix: 16), let u = Unicode.Scalar(v), v != 0 { decoded = String(Character(u)) }
            } else if name.hasPrefix("#") {
                if let v = UInt32(name.dropFirst()), let u = Unicode.Scalar(v), v != 0 { decoded = String(Character(u)) }
            } else {
                decoded = namedEntities[String(name)]
            }
            if let decoded {
                out += decoded
                i = s.index(after: semi)
            } else {
                out.append(ch); i = s.index(after: i)
            }
        }
        return out
    }

    private static let blockElements: Set<String> = [
        "p", "div", "section", "article", "header", "footer", "main", "aside", "nav", "table", "tr",
        "blockquote", "figure", "figcaption", "form", "fieldset", "address", "dl", "dt", "dd",
    ]

    /// Basic HTML → Markdown: headings, paragraphs, bold/italic, links, images,
    /// ordered/unordered (nested) lists, inline code, <pre> blocks, <hr>, <br>,
    /// blockquotes, entity decoding. Script/style/head content is dropped.
    /// `javascript:` / `data:` link targets are dropped (text kept).
    public static func htmlToMarkdown(_ html: String) -> String {
        var out = ""
        var listStack: [(ordered: Bool, counter: Int)] = []
        var linkStack: [String?] = []
        var preDepth = 0
        var skipDepth = 0
        var quoteDepth = 0
        var pendingSpace = false

        func lastChar() -> Character? { out.last }
        func ensureBlankLine() {
            while out.hasSuffix(" ") { out.removeLast() }
            if out.isEmpty { return }
            if out.hasSuffix("\n\n") { return }
            out += out.hasSuffix("\n") ? "\n" : "\n\n"
            pendingSpace = false
        }
        func ensureNewline() {
            while out.hasSuffix(" ") { out.removeLast() }
            if !out.isEmpty && !out.hasSuffix("\n") { out += "\n" }
            pendingSpace = false
        }
        func linePrefix() -> String { String(repeating: "> ", count: quoteDepth) }
        func emitText(_ t: String) {
            if out.isEmpty || out.hasSuffix("\n") {
                if quoteDepth > 0 { out += linePrefix() }
            } else if pendingSpace {
                out += " "
            }
            pendingSpace = false
            out += t
        }
        func safeURL(_ u: String?) -> String? {
            guard let u = u?.trimmingCharacters(in: .whitespacesAndNewlines), !u.isEmpty else { return nil }
            let l = u.lowercased()
            if l.hasPrefix("javascript:") || l.hasPrefix("data:") || l.hasPrefix("vbscript:") { return nil }
            return u.replacingOccurrences(of: " ", with: "%20").replacingOccurrences(of: ")", with: "%29")
        }

        for tok in tokenize(html) {
            switch tok {
            case .text(let raw):
                if skipDepth > 0 { continue }
                let decoded = decodeEntities(raw)
                if preDepth > 0 { out += decoded; continue }
                // Collapse whitespace like a browser does.
                let leading = decoded.first.map { $0.isWhitespace } ?? false
                let trailing = decoded.last.map { $0.isWhitespace } ?? false
                let words = decoded.split(whereSeparator: { $0.isWhitespace && $0 != "\u{00A0}" })
                if words.isEmpty {
                    if !decoded.isEmpty, !out.isEmpty, !out.hasSuffix("\n") { pendingSpace = true }
                    continue
                }
                if leading && !out.isEmpty && !out.hasSuffix("\n") { pendingSpace = true }
                emitText(words.joined(separator: " ").replacingOccurrences(of: "\u{00A0}", with: " "))
                if trailing { pendingSpace = true }
            case .open(let name, let attrs, let selfClosing):
                if skippedElements.contains(name) { if !selfClosing { skipDepth += 1 }; continue }
                if skipDepth > 0 { continue }
                switch name {
                case "h1", "h2", "h3", "h4", "h5", "h6":
                    ensureBlankLine()
                    emitText(String(repeating: "#", count: Int(String(name.last!)) ?? 1))
                    pendingSpace = true
                case "br":
                    if preDepth > 0 { out += "\n" } else { out += "  \n"; pendingSpace = false }
                case "hr":
                    ensureBlankLine(); out += "---"; ensureBlankLine()
                case "strong", "b":
                    emitText("**")
                case "em", "i":
                    emitText("*")
                case "code", "kbd", "samp", "tt":
                    if preDepth == 0 { emitText("`") }
                case "pre":
                    ensureBlankLine(); out += "```\n"; preDepth += 1
                case "a":
                    linkStack.append(safeURL(attrs["href"]))
                    if linkStack.last! != nil { emitText("[") }
                case "img":
                    if let src = safeURL(attrs["src"]) {
                        emitText("![\(attrs["alt"] ?? "")](\(src))")
                    }
                case "ul", "ol":
                    if listStack.isEmpty { ensureBlankLine() } else { ensureNewline() }
                    listStack.append((name == "ol", Int(attrs["start"] ?? "") ?? 1))
                case "li":
                    ensureNewline()
                    let indent = String(repeating: "   ", count: max(0, listStack.count - 1))
                    if var top = listStack.popLast() {
                        let marker = top.ordered ? "\(top.counter). " : "- "
                        top.counter += 1
                        listStack.append(top)
                        out += linePrefix() + indent + marker
                    } else {
                        out += linePrefix() + "- "
                    }
                case "blockquote":
                    ensureBlankLine(); quoteDepth += 1
                case "td", "th":
                    if !out.isEmpty && !out.hasSuffix("\n") { out += " | " }
                default:
                    if blockElements.contains(name) { ensureBlankLine() }
                }
            case .close(let name):
                if skippedElements.contains(name) { skipDepth = max(0, skipDepth - 1); continue }
                if skipDepth > 0 { continue }
                switch name {
                case "h1", "h2", "h3", "h4", "h5", "h6": ensureBlankLine()
                case "strong", "b": out += "**"
                case "em", "i": out += "*"
                case "code", "kbd", "samp", "tt": if preDepth == 0 { out += "`" }
                case "pre":
                    if preDepth > 0 {
                        preDepth -= 1
                        if !out.hasSuffix("\n") { out += "\n" }
                        out += "```"
                        ensureBlankLine()
                    }
                case "a":
                    if let href = linkStack.popLast(), let href { out += "](\(href))" }
                case "ul", "ol":
                    _ = listStack.popLast()
                    if listStack.isEmpty { ensureBlankLine() } else { ensureNewline() }
                case "li": ensureNewline()
                case "blockquote": quoteDepth = max(0, quoteDepth - 1); ensureBlankLine()
                default:
                    if blockElements.contains(name) { ensureBlankLine() }
                }
            }
        }
        // Tidy: no runs of 3+ newlines, no trailing spaces except Markdown hard breaks.
        var result = out
        while result.contains("\n\n\n") { result = result.replacingOccurrences(of: "\n\n\n", with: "\n\n") }
        return result.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    /// Visible text only: tags removed, entities decoded, block breaks kept.
    public static func htmlToPlainText(_ html: String) -> String {
        var out = ""
        var skip = 0
        for tok in tokenize(html) {
            switch tok {
            case .text(let t): if skip == 0 { out += decodeEntities(t) }
            case .open(let n, _, let sc):
                if skippedElements.contains(n) { if !sc { skip += 1 } }
                else if n == "br" || n == "li" || blockElements.contains(n) || n.hasPrefix("h") { out += "\n" }
            case .close(let n):
                if skippedElements.contains(n) { skip = max(0, skip - 1) }
                else if blockElements.contains(n) || n == "li" { out += "\n" }
            }
        }
        let lines = out.components(separatedBy: "\n").map {
            $0.split(whereSeparator: { $0 == " " || $0 == "\t" }).joined(separator: " ")
        }
        var collapsed: [String] = []
        for l in lines where !(l.isEmpty && (collapsed.last?.isEmpty ?? true)) { collapsed.append(l) }
        return collapsed.joined(separator: "\n").trimmingCharacters(in: .whitespacesAndNewlines)
    }
}

// MARK: - Local AI (Ollama) rules

/// Pure helpers for the optional Ollama transform. Network I/O lives in the app.
public enum OllamaRules {
    public static let defaultEndpoint = "http://localhost:11434"
    public static let defaultModel = "llama3.1"
    public static let defaultTimeout: Double = 30
    public static let timeoutRange: ClosedRange<Double> = 5...300
    /// Maximum clipboard characters sent to the model.
    public static let maxInputCharacters = 20_000
    public static let maxInstructionCharacters = 2_000

    public enum EndpointError: Error, Equatable, CustomStringConvertible {
        case invalid, unsupportedScheme, hasCredentials, hasPathOrQuery
        public var description: String {
            switch self {
            case .invalid: return "Enter a URL like http://localhost:11434."
            case .unsupportedScheme: return "Only http:// and https:// endpoints are allowed."
            case .hasCredentials: return "Credentials in the URL are not allowed."
            case .hasPathOrQuery: return "Enter only scheme, host and port (no path, query or fragment)."
            }
        }
    }

    /// Validates an endpoint and returns the /api/generate URL.
    public static func generateURL(endpoint raw: String) throws -> URL {
        let s = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let comps = URLComponents(string: s), let scheme = comps.scheme?.lowercased(),
              let host = comps.host, !host.isEmpty else { throw EndpointError.invalid }
        guard scheme == "http" || scheme == "https" else { throw EndpointError.unsupportedScheme }
        guard comps.user == nil, comps.password == nil else { throw EndpointError.hasCredentials }
        guard comps.path.isEmpty || comps.path == "/", comps.query == nil, comps.fragment == nil else { throw EndpointError.hasPathOrQuery }
        if let p = comps.port, !(1...65535).contains(p) { throw EndpointError.invalid }
        var out = comps
        out.scheme = scheme
        out.path = "/api/generate"
        guard let url = out.url else { throw EndpointError.invalid }
        return url
    }

    /// True when the endpoint host is this machine (clipboard text stays local).
    public static func isLoopback(endpoint raw: String) -> Bool {
        guard let host = URLComponents(string: raw.trimmingCharacters(in: .whitespacesAndNewlines))?.host?.lowercased() else { return false }
        let h = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        if h == "localhost" || h == "::1" || h == "0:0:0:0:0:0:0:1" { return true }
        // Whole 127.0.0.0/8 is loopback.
        if HostsFile.isValidIPv4(h), h.hasPrefix("127.") { return true }
        return false
    }

    /// Ollama model names: "name", "name:tag", "namespace/name:tag".
    public static func isValidModelName(_ s: String) -> Bool {
        guard (1...200).contains(s.utf8.count) else { return false }
        return s.unicodeScalars.allSatisfy {
            ("a"..."z").contains($0) || ("A"..."Z").contains($0) || ("0"..."9").contains($0) || "._:/-".unicodeScalars.contains($0)
        }
    }

    /// The prompt sent to the model. Text is fenced so the instruction and the
    /// data are clearly separated.
    public static func prompt(instruction: String, text: String) -> String {
        """
        You transform clipboard text. Follow the instruction exactly and reply with only the transformed text — no preamble, no explanations, no code fences unless the instruction asks for them.

        Instruction: \(instruction.trimmingCharacters(in: .whitespacesAndNewlines))

        Text (between the markers):
        <<<CLIPBOARD
        \(text)
        CLIPBOARD>>>
        """
    }

    public enum RequestError: Error, Equatable, CustomStringConvertible {
        case emptyInstruction, instructionTooLong(Int), inputTooLong(Int), invalidModel, emptyInput
        public var description: String {
            switch self {
            case .emptyInstruction: return "Type an instruction first."
            case .instructionTooLong(let n): return "Instruction is too long (max \(n) characters)."
            case .inputTooLong(let n): return "Clipboard text is longer than \(n) characters; AI transform refused."
            case .invalidModel: return "Model name may only contain letters, digits and . _ : / -"
            case .emptyInput: return "The clipboard text is empty."
            }
        }
    }

    /// Validates and builds the JSON body for POST /api/generate.
    public static func requestBody(model: String, instruction: String, text: String) throws -> Data {
        let instr = instruction.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !instr.isEmpty else { throw RequestError.emptyInstruction }
        guard instr.count <= maxInstructionCharacters else { throw RequestError.instructionTooLong(maxInstructionCharacters) }
        guard !text.isEmpty else { throw RequestError.emptyInput }
        guard text.count <= maxInputCharacters else { throw RequestError.inputTooLong(maxInputCharacters) }
        guard isValidModelName(model) else { throw RequestError.invalidModel }
        let obj: [String: Any] = ["model": model, "prompt": prompt(instruction: instr, text: text), "stream": false]
        return try JSONSerialization.data(withJSONObject: obj, options: [])
    }

    public enum ResponseError: Error, Equatable, CustomStringConvertible {
        case server(String), malformed, empty
        public var description: String {
            switch self {
            case .server(let m): return "Ollama error: \(m)"
            case .malformed: return "Unexpected response from the server."
            case .empty: return "The model returned an empty result."
            }
        }
    }

    /// Parses a non-streaming /api/generate response.
    public static func parseResponse(_ data: Data) throws -> String {
        guard let obj = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any] else { throw ResponseError.malformed }
        if let err = obj["error"] as? String { throw ResponseError.server(String(err.prefix(300))) }
        guard let r = obj["response"] as? String else { throw ResponseError.malformed }
        let trimmed = r.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { throw ResponseError.empty }
        return trimmed
    }
}
