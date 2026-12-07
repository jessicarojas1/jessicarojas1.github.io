import Foundation
import PowerMacCore

func runRunChecks(_ t: inout Checker) {
    t.suite = "SafeCalculator"
    func ok(_ s: String) -> Double? { if case .success(let v) = SafeCalculator.evaluate(s) { return v }; return nil }
    func err(_ s: String) -> SafeCalculator.CalcError? { if case .failure(let e) = SafeCalculator.evaluate(s) { return e }; return nil }

    // Precedence and associativity
    t.equal(ok("2+2*3"), 8, "* binds tighter than +")
    t.equal(ok("(2+2)*3"), 12, "parentheses")
    t.equal(ok("10-4-3"), 3, "- is left-associative")
    t.equal(ok("64/4/2"), 8, "/ is left-associative")
    t.equal(ok("2^3^2"), 512, "^ is right-associative")
    t.equal(ok("2*3^2"), 18, "^ binds tighter than *")
    t.equal(ok("10 % 4"), 2, "remainder")
    t.equal(ok("7 % -3"), 1, "remainder sign follows dividend")
    // Unary minus
    t.equal(ok("-2^2"), -4, "unary minus is below ^")
    t.equal(ok("2^-1"), 0.5, "negative exponent")
    t.equal(ok("--3"), 3, "double negation")
    t.equal(ok("3*-2"), -6, "unary after operator")
    t.equal(ok("-(2+3)"), -5, "unary on group")
    t.equal(ok("+4"), 4, "unary plus")
    // Numbers
    t.equal(ok(".5+.5"), 1, "leading-dot decimals")
    t.equal(ok("1.5e3"), 1500, "scientific notation")
    t.equal(ok("2.5E-1"), 0.25, "scientific with negative exponent")
    t.equal(ok("6×7÷2"), 21, "× and ÷ accepted")
    t.equal(ok("0*-1"), 0, "negative zero normalised")
    // Functions and constants
    t.equal(ok("sqrt(16)"), 4, "sqrt")
    t.near(ok("sin(pi/2)") ?? .nan, 1, "sin(pi/2)")
    t.near(ok("cos(0)") ?? .nan, 1, "cos")
    t.near(ok("tan(0)") ?? .nan, 0, "tan")
    t.near(ok("log(1000)") ?? .nan, 3, "log is base 10")
    t.near(ok("ln(e)") ?? .nan, 1, "ln(e)")
    t.equal(ok("abs(-3.5)"), 3.5, "abs")
    t.equal(ok("round(2.5)"), 3, "round half away from zero")
    t.equal(ok("round(-2.5)"), -3, "round negative half")
    t.equal(ok("floor(-1.2)"), -2, "floor")
    t.equal(ok("ceil(1.2)"), 2, "ceil")
    t.equal(ok("SQRT(9)"), 3, "case-insensitive names")
    t.near(ok("2*pi") ?? .nan, 2 * Double.pi, "pi constant")
    // Errors
    t.equal(err(""), .empty, "empty input")
    t.equal(err("   "), .empty, "whitespace only")
    t.equal(err("1/0"), .divisionByZero, "division by zero")
    t.equal(err("5 % 0"), .divisionByZero, "remainder by zero")
    t.equal(err("sqrt(-1)"), .nonFinite, "sqrt of negative")
    t.equal(err("ln(0)"), .nonFinite, "ln(0) is -inf")
    t.equal(err("10^400"), .nonFinite, "overflow")
    t.equal(err("1e999"), .nonFinite, "literal overflow")
    t.equal(err("2+"), .unexpectedEnd, "trailing operator")
    t.equal(err("(2+3"), .unexpectedEnd, "unclosed paren")
    t.equal(err("2+3)"), .unexpectedToken(")"), "stray close paren")
    t.equal(err("2 3"), .unexpectedToken("3"), "implicit multiplication rejected")
    t.equal(err("1..2"), .invalidNumber("1..2"), "malformed number")
    t.equal(err("."), .invalidNumber("."), "lone dot")
    t.equal(err("foo(2)"), .unknownIdentifier("foo"), "unknown function")
    t.equal(err("sqrt 4"), .unexpectedToken("4"), "function without parens")
    t.equal(err("2; rm -rf"), .unexpectedCharacter(";"), "shell metacharacters rejected")
    t.equal(err("2 = 2"), .unexpectedCharacter("="), "= rejected inside expression")
    t.equal(err("１+1"), .unexpectedCharacter("１"), "non-ASCII digits rejected")
    t.equal(err("*2"), .unexpectedToken("*"), "leading binary operator")
    // Limits
    t.equal(err(String(repeating: "1+", count: 200) + "1"), .tooLong, "input length limit")
    t.equal(err(String(repeating: "(", count: 40) + "1" + String(repeating: ")", count: 40)), .tooDeep, "nesting limit")
    t.equal(err(String(repeating: "-", count: 40) + "1"), .tooDeep, "unary chain limit")
    t.equal(ok(String(repeating: "(", count: 10) + "1" + String(repeating: ")", count: 10)), 1, "moderate nesting allowed")
    t.equal(ok(String(repeating: "1+", count: 100) + "1"), 101, "long flat expression is not 'deep'")

    // Query routing and formatting
    t.equal(SafeCalculator.calculatorExpression(from: "2+2*3"), "2+2*3", "implicit expression detected")
    t.equal(SafeCalculator.calculatorExpression(from: "=sqrt(16)"), "sqrt(16)", "= prefix strips")
    t.equal(SafeCalculator.calculatorExpression(from: "42"), nil, "plain number not hijacked")
    t.equal(SafeCalculator.calculatorExpression(from: "safari"), nil, "words not hijacked")
    t.equal(SafeCalculator.calculatorExpression(from: "1Password"), nil, "app names with digits not hijacked")
    t.equal(SafeCalculator.calculatorExpression(from: "="), nil, "bare = ignored")
    t.equal(SafeCalculator.format(14), "14", "integer format")
    t.equal(SafeCalculator.format(0.1 + 0.2), "0.3", "12 significant digits hides float noise")
    t.equal(SafeCalculator.format(1e20), "1e+20", "large values use exponent")

    t.suite = "FuzzyMatch"
    func s(_ q: String, _ c: String) -> Int { FuzzyMatch.score(query: q, candidate: c) ?? -1 }
    t.expect(s("safari", "Safari") == 1000, "exact, case-insensitive")
    t.expect(s("saf", "Safari") > s("fari", "Safari"), "prefix beats substring")
    t.expect(s("code", "Visual Studio Code") > s("ode", "Visual Studio Code"), "word-start beats mid-word substring")
    t.expect(s("vsc", "Visual Studio Code") > 0, "initials match")
    t.expect(s("vsc", "Visual Studio Code") > s("vsc", "Activity Monitor vs Console") || s("vsc", "Activity Monitor vs Console") == -1,
             "initials beat scattered subsequence")
    t.expect(s("stu", "Visual Studio Code") > s("sdc", "Visual Studio Code"), "word-start beats subsequence")
    t.expect(s("term", "Terminal") > s("term", "Microsoft Teams Remote") , "prefix beats subsequence")
    t.expect(s("cafe", "Café Menu") >= 800, "diacritic-insensitive prefix")
    t.expect(s("CAFÉ", "cafe") == 1000, "diacritics ignored in query too")
    t.expect(s("mail", "Mail") > s("mail", "Mailplane"), "shorter prefix match ranks higher")
    t.expect(s("xyz", "Safari") == -1, "non-match is nil")
    t.expect(s("", "Safari") == -1, "empty query is nil")
    t.expect(s("safari browser", "Safari") == -1, "longer query than candidate is nil")
    t.expect(s("pt", "PowerToys") > 0, "camelCase word starts")
    t.expect(s("tml", "Terminal") > 0 && s("tml", "Terminal") < 400, "subsequence tier")
    t.expect(s("sfr", "Safari") > s("sfr", "System Information Folder Report"), "tighter subsequence ranks higher")
}
