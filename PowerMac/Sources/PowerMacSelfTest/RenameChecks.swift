import Foundation
import PowerMacCore

func runRenameChecks(_ t: inout Checker) {
    t.suite = "Rename"

    func run(_ names: [String], dirs: Set<String> = [], _ configure: (inout RenameOptions) -> Void,
             existing: [String: Set<String>] = [:]) -> [RenameResult] {
        var o = RenameOptions()
        configure(&o)
        let items = names.map { RenameItem(name: $0, isDirectory: dirs.contains($0), directory: "/d") }
        return (try? RenameEngine.preview(items, options: o, existingNames: existing)) ?? []
    }

    // Literal replace
    var r = run(["IMG_001.jpg", "notes.txt"]) { $0.search = "IMG_"; $0.replace = "Photo " }
    t.equal(r.map(\.renamed), ["Photo 001.jpg", "notes.txt"], "literal replace")
    t.equal(r.map(\.status), [.willRename, .unchanged], "statuses")
    r = run(["a.a.a"]) { $0.search = "a"; $0.replace = "b"; $0.matchAll = false }
    t.equal(r.first?.renamed, "b.a.a", "first match only, name scope")
    r = run(["aAa.txt"]) { $0.search = "a"; $0.replace = "x"; $0.caseSensitive = true }
    t.equal(r.first?.renamed, "xAx.txt", "case sensitive")
    r = run(["aAa.txt"]) { $0.search = "a"; $0.replace = "x" }
    t.equal(r.first?.renamed, "xxx.txt", "case insensitive default")
    r = run(["cost.txt"]) { $0.search = "cost"; $0.replace = "$1 \\ (x)" }
    t.equal(r.first?.renamed, "$1 \\ (x).txt", "literal mode replacement is not a template")
    r = run(["a+b.txt"]) { $0.search = "+"; $0.replace = "-" }
    t.equal(r.first?.renamed, "a-b.txt", "literal mode escapes regex metachars")

    // Regex
    r = run(["2024-01-05 report.pdf"]) { $0.useRegex = true; $0.search = #"(\d{4})-(\d{2})-(\d{2})"#; $0.replace = "$3.$2.$1" }
    t.equal(r.first?.renamed, "05.01.2024 report.pdf", "regex groups")
    var o = RenameOptions(); o.useRegex = true; o.search = "([a-"
    do {
        _ = try RenameEngine.preview([RenameItem(name: "x")], options: o)
        t.expect(false, "invalid regex should throw")
    } catch let e as RenameEngineError {
        t.equal(e, .invalidRegex("([a-"), "invalid regex surfaced as error")
    } catch { t.expect(false, "unexpected error type") }

    // Scope
    r = run(["photo.JPEG"]) { $0.search = "jpeg"; $0.replace = "jpg"; $0.scope = .extensionOnly }
    t.equal(r.first?.renamed, "photo.jpg", "extension only")
    r = run(["jpeg.jpeg"]) { $0.search = "jpeg"; $0.replace = "x"; $0.scope = .nameOnly }
    t.equal(r.first?.renamed, "x.jpeg", "name only leaves extension")
    r = run(["a.txt"]) { $0.search = "."; $0.replace = "_"; $0.scope = .both }
    t.equal(r.first?.renamed, "a_txt", "both scope")
    r = run(["folder.v2"], dirs: ["folder.v2"]) { $0.search = "v2"; $0.replace = "v3"; $0.scope = .extensionOnly }
    t.equal(r.first?.status, .unchanged, "folders have no extension")
    t.equal(RenameEngine.splitExtension(".zshrc", isDirectory: false).ext, "", "dotfile no ext")
    t.equal(RenameEngine.splitExtension("a.tar.gz", isDirectory: false).stem, "a.tar", "last dot splits")
    t.equal(RenameEngine.splitExtension("trail.", isDirectory: false).ext, "", "trailing dot no ext")

    // Formatting
    t.equal(RenameEngine.format("the lord OF the rings", .titleCase), "The Lord of the Rings", "title case")
    t.equal(RenameEngine.format("the lord OF the rings", .capitalizeEachWord), "The Lord Of The Rings", "capitalize each")
    t.equal(RenameEngine.format("my_file-name", .capitalizeEachWord), "My_File-Name", "separators preserved")
    r = run(["Hello World.TXT"]) { $0.format = .lowercase }
    t.equal(r.first?.renamed, "hello world.TXT", "format applies to name only")
    r = run(["Hello.txt"]) { $0.format = .uppercase; $0.scope = .both }
    t.equal(r.first?.renamed, "HELLO.TXT", "uppercase both")

    // Enumeration
    r = run(["a.jpg", "b.jpg", "c.jpg"]) { $0.useRegex = true; $0.search = ".*"; $0.replace = "Pic ${n}"; $0.matchAll = false
        $0.enumerate = true; $0.counterStart = 8; $0.counterStep = 2; $0.counterPadding = 3 }
    t.equal(r.map(\.renamed), ["Pic 008.jpg", "Pic 010.jpg", "Pic 012.jpg"], "enumerate padded")
    r = run(["a.jpg"]) { $0.search = "a"; $0.replace = "${n}" }
    t.equal(r.first?.renamed, "${n}.jpg", "token literal when enumerate off")
    r = run(["a", "b"]) { $0.search = "a"; $0.replace = "${n}"; $0.enumerate = true; $0.counterStart = -1; $0.counterPadding = 2 }
    t.equal(r.first?.renamed, "-01", "negative counter padded")
    r = run(["a", "a2"]) { $0.search = "a"; $0.replace = "${n}"; $0.enumerate = true; $0.counterStart = Int.max }
    t.equal(r.last?.status, .invalid("counter overflow"), "counter overflow reported")

    // Validation
    t.equal(RenameEngine.validate("ok.txt"), nil, "valid")
    t.expect(RenameEngine.validate("") != nil, "empty invalid")
    t.expect(RenameEngine.validate("   ") != nil, "whitespace invalid")
    t.expect(RenameEngine.validate(".") != nil && RenameEngine.validate("..") != nil, "dot names invalid")
    t.expect(RenameEngine.validate("a/b") != nil, "slash invalid")
    t.expect(RenameEngine.validate("a:b") != nil, "colon invalid")
    t.expect(RenameEngine.validate("a\u{0}b") != nil, "NUL invalid")
    t.expect(RenameEngine.validate(String(repeating: "x", count: 255)) == nil, "255 bytes ok")
    t.expect(RenameEngine.validate(String(repeating: "é", count: 128)) != nil, "256 UTF-8 bytes invalid")
    r = run(["abc.txt"]) { $0.search = "abc.txt"; $0.replace = ""; $0.scope = .both }
    t.equal(r.first?.status, .invalid("empty name"), "rename to empty invalid")
    r = run(["a.txt"]) { $0.search = "a"; $0.replace = "x/y" }
    t.equal(r.first?.status, .invalid("contains “/”"), "slash in result invalid")

    // Conflicts
    r = run(["a.txt", "b.txt"]) { $0.search = "b"; $0.replace = "a" }
    t.equal(r[1].status, .conflict("another item would get the same name"), "collides with unchanged sibling")
    r = run(["a.txt", "b.txt"]) { $0.useRegex = true; $0.search = "^[ab]$"; $0.replace = "c" }
    t.equal(r.map(\.status), [.conflict("another item would get the same name"), .conflict("another item would get the same name")], "two targets same name")
    r = run(["x.txt", "y.txt"]) { $0.search = "x"; $0.replace = "Y" }
    t.equal(r[0].status, .conflict("another item would get the same name"), "case-insensitive duplicate")
    // Swap via enumeration: "1"->"2", "2"->"1" — targets are freed by the batch.
    r = run(["1", "2"]) { $0.useRegex = true; $0.search = ".+"; $0.replace = "${n}"; $0.matchAll = false
        $0.enumerate = true; $0.counterStart = 2; $0.counterStep = -1 }
    t.equal(r.map(\.renamed), ["2", "1"], "swap targets")
    t.equal(r.map(\.status), [.willRename, .willRename], "swap is not a conflict")
    let pair = [RenameItem(name: "a", directory: "/d"), RenameItem(name: "b", directory: "/d")]
    var po = RenameOptions(); po.useRegex = true; po.search = "^a$"; po.replace = "b"
    t.equal(((try? RenameEngine.preview(pair, options: po)) ?? []).first?.status,
            .conflict("another item would get the same name"), "target held by unchanged sibling")
    po.search = "^(a|b)$"; po.replace = "x"
    t.equal(((try? RenameEngine.preview(pair, options: po)) ?? []).map(\.status),
            [.conflict("another item would get the same name"), .conflict("another item would get the same name")], "two targets same name")
    // Fixed point: "2"->"3" is blocked by "3" on disk, so "2" stays and "1"->"2" is then blocked too.
    r = run(["1", "2"], { $0.useRegex = true; $0.search = ".+"; $0.replace = "${n}"; $0.matchAll = false
        $0.enumerate = true; $0.counterStart = 2 }, existing: ["/d": ["1", "2", "3"]])
    t.equal(r.map(\.status), [.conflict("another item would get the same name"), .conflict("a file with that name already exists")], "conflicts cascade")
    r = run(["Readme.md"]) { $0.search = "Readme"; $0.replace = "README" }
    t.equal(r.first?.status, .willRename, "case-only rename is allowed")
    r = run(["a.txt"], { $0.search = "a"; $0.replace = "b" }, existing: ["/d": ["a.txt", "B.TXT"]])
    t.equal(r.first?.status, .conflict("a file with that name already exists"), "existing file on disk blocks")
    r = run(["a.txt", "b.txt"], { $0.useRegex = true; $0.search = "^b"; $0.replace = "c" }, existing: ["/d": ["a.txt", "b.txt"]])
    t.equal(r[1].status, .willRename, "batch originals are not external conflicts")
    let trio = [RenameItem(name: "a", directory: "/d"), RenameItem(name: "b", directory: "/d"), RenameItem(name: "c", directory: "/d")]
    var tro = RenameOptions(); tro.useRegex = true; tro.search = "^(a|c)$"; tro.replace = "x"
    t.equal(((try? RenameEngine.preview(trio, options: tro)) ?? []).map(\.status),
            [.conflict("another item would get the same name"), .unchanged, .conflict("another item would get the same name")], "non-matching row unaffected")
    // Different directories don't collide
    let multi = [RenameItem(name: "a", directory: "/1"), RenameItem(name: "a", directory: "/2")]
    var mo = RenameOptions(); mo.search = "a"; mo.replace = "b"
    t.equal(((try? RenameEngine.preview(multi, options: mo)) ?? []).map(\.status), [.willRename, .willRename], "per-directory conflicts")

    // Include toggles
    r = run(["dir", "file"], dirs: ["dir"]) { $0.search = "i"; $0.replace = "o"; $0.includeFolders = false }
    t.equal(r.map(\.status), [.excluded, .willRename], "folders excluded")
    r = run(["dir", "file", "file2"], dirs: ["dir"]) { $0.search = "i"; $0.replace = "${n}"; $0.enumerate = true; $0.includeFiles = false; $0.matchAll = false }
    t.equal(r.map(\.renamed), ["d1r", "file", "file2"], "excluded rows don't consume counters")
    // Empty search = no replacement
    r = run(["a.txt"]) { $0.search = ""; $0.replace = "zzz" }
    t.equal(r.first?.status, .unchanged, "empty search is a no-op")
}
