import Foundation
import PowerMacCore

func runLsofChecks(_ t: inout Checker) {
    t.suite = "Lsof"

    let sample = """
    p412
    cloginwindow
    u501
    Ljane
    ftxt
    n/usr/lib/dyld
    f3
    n/Users/jane/a.txt
    f4
    n/Users/jane/a.txt
    p599
    cdistnoted
    u501
    f5
    n/Users/jane/b.txt

    """
    let procs = LsofParser.parse(sample)
    t.equal(procs.count, 2, "two processes")
    t.equal(procs.first?.pid, 412, "pid")
    t.equal(procs.first?.command, "loginwindow", "command")
    t.equal(procs.first?.user, "jane", "login name")
    t.equal(procs.first?.uid, 501, "uid")
    t.equal(procs.first?.paths, ["/usr/lib/dyld", "/Users/jane/a.txt"], "paths de-duplicated, ordered")
    t.equal(procs.last?.user, "501", "uid used when no login name")

    // Garbage, truncation, CRLF
    let messy = "garbage line\nn/before/any/process\np\npabc\np-5\np77\r\ncfoo\r\nuNaN\nzunknown\nn/x\np88\ncbar\nn"
    let m = LsofParser.parse(messy)
    t.equal(m.map(\.pid), [77, 88], "invalid pids skipped, valid kept")
    t.equal(m.first?.command, "foo", "CRLF stripped")
    t.equal(m.first?.user, "?", "unknown user placeholder")
    t.equal(m.first?.paths, ["/x"], "fields before first p ignored")
    t.equal(m.last?.paths, [], "truncated empty n ignored")
    t.equal(LsofParser.parse("p9\nn/tmp/y").first?.command, "PID 9", "missing command placeholder")
    t.equal(LsofParser.parse("p9\nn/tmp/y").first?.paths, ["/tmp/y"], "last line without newline")
    t.equal(LsofParser.parse("").count, 0, "empty output")
    t.equal(LsofParser.parse("p1\nn/a\np2\nn/b\np1\nn/c").map(\.pid), [1, 2], "repeated pid merged")
    t.equal(LsofParser.parse("p1\nn/a\np2\nn/b\np1\nn/c").first?.paths, ["/a", "/c"], "merged paths")
    t.equal(LsofParser.parse("p99999999999\ncx").count, 0, "pid overflow rejected")
    let many = "p5\n" + (0..<(LsofParser.maxPathsPerProcess + 10)).map { "n/f\($0)" }.joined(separator: "\n")
    t.equal(LsofParser.parse(many).first?.paths.count, LsofParser.maxPathsPerProcess, "paths capped")

    // Arguments
    t.equal(LsofParser.arguments(path: "/a b/c", isDirectory: false) ?? [], ["-F", "pcuLn", "-w", "--", "/a b/c"], "file args")
    t.equal(LsofParser.arguments(path: "/dir", isDirectory: true) ?? [], ["-F", "pcuLn", "-w", "+D", "/dir"], "dir args")
    t.expect(LsofParser.arguments(path: "-c foo", isDirectory: false) == nil, "relative/option-like path rejected")
    t.expect(LsofParser.arguments(path: "/a\u{0}b", isDirectory: false) == nil, "NUL rejected")

    // Exit status interpretation
    t.equal(LsofParser.outcome(status: 1, stdout: "", stderr: ""), .nothingOpen, "exit 1 silent = nothing open")
    t.equal(LsofParser.outcome(status: 1, stdout: "", stderr: "lsof: status error on /x: No such file\nlsof 4.91\n"),
            .failed("lsof: status error on /x: No such file"), "exit 1 with stderr = failure")
    if case .found(let p) = LsofParser.outcome(status: 1, stdout: "p3\nn/a", stderr: "warning") { t.equal(p.count, 1, "results win over status") }
    else { t.expect(false, "results win over status") }
    t.equal(LsofParser.outcome(status: 0, stdout: "", stderr: ""), .nothingOpen, "exit 0 empty")
}
