import Foundation

/// Minimal assertion collector. XCTest / swift-testing are not available with
/// Command Line Tools alone, so PowerMacCore is verified by this runner instead.
/// `swift run PowerMacSelfTest` exits non-zero if any check fails.
struct Checker {
    private(set) var passed = 0
    private(set) var failed = 0
    var suite = ""

    mutating func expect(_ condition: @autoclosure () -> Bool, _ message: String,
                         file: StaticString = #fileID, line: UInt = #line) {
        if condition() {
            passed += 1
        } else {
            failed += 1
            print("  ✗ [\(suite)] \(message)  (\(file):\(line))")
        }
    }

    mutating func equal<T: Equatable>(_ a: T, _ b: T, _ message: String,
                                      file: StaticString = #fileID, line: UInt = #line) {
        expect(a == b, "\(message) — got \(a), expected \(b)", file: file, line: line)
    }

    mutating func near(_ a: Double, _ b: Double, tol: Double = 1e-6, _ message: String,
                       file: StaticString = #fileID, line: UInt = #line) {
        expect(abs(a - b) <= tol, "\(message) — got \(a), expected \(b)", file: file, line: line)
    }
}
