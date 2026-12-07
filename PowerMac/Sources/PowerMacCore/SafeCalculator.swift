import Foundation

/// Hand-written recursive-descent arithmetic evaluator used by PowerMac Run.
///
/// It deliberately does NOT use NSExpression, JavaScriptCore or any other
/// general-purpose evaluator: NSExpression accepts function calls and key paths
/// and raises Objective-C exceptions on bad input. This parser only understands
/// the grammar below and rejects everything else.
///
///     expr    := term (('+' | '-') term)*
///     term    := unary (('*' | '/' | '%') unary)*
///     unary   := ('-' | '+') unary | power
///     power   := primary ('^' unary)?          // right-associative; -2^2 == -4, 2^-1 == 0.5
///     primary := number | constant | function '(' expr ')' | '(' expr ')'
///
/// Numbers: decimals (`.5`, `2.`, `1.25`) and scientific notation (`1e3`, `2.5E-4`).
/// Functions: sqrt sin cos tan log (base 10) ln abs round floor ceil. Trig uses radians.
/// Constants: pi, e. `×` and `÷` are accepted as `*` and `/`. `%` is the remainder operator.
public enum SafeCalculator {
    public static let maxInputLength = 256
    public static let maxDepth = 32

    public enum CalcError: Error, Equatable, CustomStringConvertible {
        case empty
        case tooLong
        case tooDeep
        case unexpectedCharacter(Character)
        case unexpectedToken(String)
        case unexpectedEnd
        case unknownIdentifier(String)
        case invalidNumber(String)
        case divisionByZero
        case nonFinite

        public var description: String {
            switch self {
            case .empty: return "Empty expression"
            case .tooLong: return "Expression is too long (max \(SafeCalculator.maxInputLength) characters)"
            case .tooDeep: return "Expression is nested too deeply"
            case .unexpectedCharacter(let c): return "Unexpected character “\(c)”"
            case .unexpectedToken(let t): return "Unexpected “\(t)”"
            case .unexpectedEnd: return "Incomplete expression"
            case .unknownIdentifier(let s): return "Unknown name “\(s)”"
            case .invalidNumber(let s): return "Invalid number “\(s)”"
            case .divisionByZero: return "Division by zero"
            case .nonFinite: return "Result is not a finite number"
            }
        }
    }

    static let functions: [String: (Double) -> Double] = [
        "sqrt": { $0.squareRoot() },
        "sin": { sin($0) }, "cos": { cos($0) }, "tan": { tan($0) },
        "log": { log10($0) }, "ln": { log($0) },
        "abs": { Swift.abs($0) },
        "round": { $0.rounded(.toNearestOrAwayFromZero) },
        "floor": { $0.rounded(.down) }, "ceil": { $0.rounded(.up) },
    ]
    static let constants: [String: Double] = ["pi": Double.pi, "e": exp(1.0)]

    public static func evaluate(_ input: String) -> Result<Double, CalcError> {
        guard input.count <= maxInputLength else { return .failure(.tooLong) }
        do {
            let tokens = try tokenize(input)
            guard !tokens.isEmpty else { return .failure(.empty) }
            var p = Parser(tokens: tokens)
            let v = try p.parseExpression()
            if p.index < tokens.count { throw CalcError.unexpectedToken(tokens[p.index].text) }
            guard v.isFinite else { throw CalcError.nonFinite }
            return .success(v == 0 ? 0 : v) // normalise -0
        } catch let e as CalcError {
            return .failure(e)
        } catch {
            return .failure(.unexpectedEnd)
        }
    }

    /// Decides whether a launcher query is meant for the calculator and returns
    /// the expression to evaluate, or nil.
    /// - `=…` is always a calculator query (functions and constants allowed).
    /// - Otherwise the query must consist only of digits, operators, parentheses,
    ///   `.` and spaces and contain at least one operator or parenthesis, so that
    ///   app names and plain numbers are not hijacked.
    public static func calculatorExpression(from query: String) -> String? {
        let q = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if q.hasPrefix("=") {
            let rest = String(q.dropFirst()).trimmingCharacters(in: .whitespaces)
            return rest.isEmpty ? nil : rest
        }
        let allowed = Set("0123456789.+-*/%^() ×÷")
        guard !q.isEmpty, q.allSatisfy({ allowed.contains($0) }),
              q.contains(where: { $0.isNumber }),
              q.contains(where: { "+-*/%^()×÷".contains($0) }) else { return nil }
        return q
    }

    /// Formats a result for display/copy: integers without a fraction, other
    /// values with up to 12 significant digits.
    public static func format(_ v: Double) -> String {
        guard v.isFinite else { return "—" }
        if v == v.rounded(), Swift.abs(v) < 1e15 { return String(Int64(v)) }
        return String(format: "%.12g", v)
    }

    // MARK: - Lexer

    struct Token: Equatable {
        enum Kind: Equatable { case number(Double), ident(String), op(Character), lparen, rparen }
        let kind: Kind
        let text: String
    }

    static func tokenize(_ s: String) throws -> [Token] {
        let chars = Array(s)
        var out: [Token] = []
        var i = 0
        while i < chars.count {
            let c = chars[i]
            if c == " " || c == "\t" { i += 1; continue }
            if c.isASCII && (c.isNumber || c == ".") {
                let start = i
                while i < chars.count, chars[i].isASCII, chars[i].isNumber || chars[i] == "." { i += 1 }
                // Optional exponent, only when followed by digits (so `2e` is "2" then the constant e).
                if i < chars.count, chars[i] == "e" || chars[i] == "E" {
                    var j = i + 1
                    if j < chars.count, chars[j] == "+" || chars[j] == "-" { j += 1 }
                    if j < chars.count, chars[j].isASCII, chars[j].isNumber {
                        while j < chars.count, chars[j].isASCII, chars[j].isNumber { j += 1 }
                        i = j
                    }
                }
                let text = String(chars[start..<i])
                guard text.filter({ $0 == "." }).count <= 1, text != ".", let v = Double(text) else {
                    throw CalcError.invalidNumber(text)
                }
                out.append(Token(kind: .number(v), text: text))
                continue
            }
            if c.isASCII && c.isLetter {
                let start = i
                while i < chars.count, chars[i].isASCII, chars[i].isLetter { i += 1 }
                let text = String(chars[start..<i])
                out.append(Token(kind: .ident(text.lowercased()), text: text))
                continue
            }
            switch c {
            case "+", "-", "*", "/", "%", "^": out.append(Token(kind: .op(c), text: String(c)))
            case "×": out.append(Token(kind: .op("*"), text: "×"))
            case "÷": out.append(Token(kind: .op("/"), text: "÷"))
            case "(": out.append(Token(kind: .lparen, text: "("))
            case ")": out.append(Token(kind: .rparen, text: ")"))
            default: throw CalcError.unexpectedCharacter(c)
            }
            i += 1
        }
        return out
    }

    // MARK: - Parser

    struct Parser {
        let tokens: [Token]
        var index = 0
        var depth = 0

        init(tokens: [Token]) { self.tokens = tokens }

        private var current: Token? { index < tokens.count ? tokens[index] : nil }

        private func isOp(_ c: Character) -> Bool {
            if case .op(let o)? = current?.kind { return o == c }
            return false
        }

        private mutating func enter() throws {
            depth += 1
            if depth > SafeCalculator.maxDepth { throw CalcError.tooDeep }
        }

        private static func checked(_ v: Double) throws -> Double {
            guard v.isFinite else { throw CalcError.nonFinite }
            return v
        }

        mutating func parseExpression() throws -> Double {
            var v = try parseTerm()
            while isOp("+") || isOp("-") {
                let plus = isOp("+")
                index += 1
                let r = try parseTerm()
                v = try Parser.checked(plus ? v + r : v - r)
            }
            return v
        }

        mutating func parseTerm() throws -> Double {
            var v = try parseUnary()
            while isOp("*") || isOp("/") || isOp("%") {
                guard case .op(let o)? = current?.kind else { break }
                index += 1
                let r = try parseUnary()
                switch o {
                case "*": v = try Parser.checked(v * r)
                case "/":
                    guard r != 0 else { throw CalcError.divisionByZero }
                    v = try Parser.checked(v / r)
                default:
                    guard r != 0 else { throw CalcError.divisionByZero }
                    v = try Parser.checked(v.truncatingRemainder(dividingBy: r))
                }
            }
            return v
        }

        mutating func parseUnary() throws -> Double {
            try enter()
            defer { depth -= 1 }
            if isOp("-") { index += 1; return -(try parseUnary()) }
            if isOp("+") { index += 1; return try parseUnary() }
            return try parsePower()
        }

        mutating func parsePower() throws -> Double {
            let base = try parsePrimary()
            guard isOp("^") else { return base }
            index += 1
            let exponent = try parseUnary() // recursion gives right-associativity
            return try Parser.checked(pow(base, exponent))
        }

        mutating func parsePrimary() throws -> Double {
            guard let t = current else { throw CalcError.unexpectedEnd }
            switch t.kind {
            case .number(let v):
                index += 1
                return v
            case .lparen:
                index += 1
                try enter()
                defer { depth -= 1 }
                let v = try parseExpression()
                try expectRParen()
                return v
            case .ident(let name):
                index += 1
                if let f = SafeCalculator.functions[name] {
                    guard case .lparen? = current?.kind else {
                        if let c = current { throw CalcError.unexpectedToken(c.text) }
                        throw CalcError.unexpectedEnd
                    }
                    index += 1
                    try enter()
                    defer { depth -= 1 }
                    let arg = try parseExpression()
                    try expectRParen()
                    return try Parser.checked(f(arg))
                }
                if let c = SafeCalculator.constants[name] { return c }
                throw CalcError.unknownIdentifier(t.text)
            case .op, .rparen:
                throw CalcError.unexpectedToken(t.text)
            }
        }

        private mutating func expectRParen() throws {
            guard let t = current else { throw CalcError.unexpectedEnd }
            guard case .rparen = t.kind else { throw CalcError.unexpectedToken(t.text) }
            index += 1
        }
    }
}
