import Foundation
import PowerMacCore

func runHostsChecks(_ t: inout Checker) {
    t.suite = "Hosts"

    // IPv4
    t.expect(HostsFile.isValidIPv4("127.0.0.1"), "ipv4 loopback")
    t.expect(HostsFile.isValidIPv4("0.0.0.0"), "ipv4 zeros")
    t.expect(HostsFile.isValidIPv4("255.255.255.255"), "ipv4 broadcast")
    t.expect(!HostsFile.isValidIPv4("256.1.1.1"), "ipv4 octet > 255 rejected")
    t.expect(!HostsFile.isValidIPv4("010.0.0.1"), "ipv4 leading zero rejected")
    t.expect(!HostsFile.isValidIPv4("1.2.3"), "ipv4 three parts rejected")
    t.expect(!HostsFile.isValidIPv4("1.2.3.4.5"), "ipv4 five parts rejected")
    t.expect(!HostsFile.isValidIPv4("1..3.4"), "ipv4 empty part rejected")
    t.expect(!HostsFile.isValidIPv4("1.2.3.4 "), "ipv4 trailing space rejected")
    t.expect(!HostsFile.isValidIPv4("+1.2.3.4"), "ipv4 sign rejected")
    t.expect(!HostsFile.isValidIPv4("١.2.3.4"), "ipv4 non-ASCII digit rejected")
    t.expect(!HostsFile.isValidIPv4(""), "ipv4 empty rejected")

    // IPv6
    for ok in ["::1", "::", "fe80::1%lo0", "2001:db8::1", "2001:0db8:0000:0000:0000:ff00:0042:8329",
               "::ffff:192.168.1.1", "1::", "1:2:3:4:5:6:7::", "::2:3:4:5:6:7:8", "64:ff9b::1.2.3.4"] {
        t.expect(HostsFile.isValidIPv6(ok), "ipv6 valid \(ok)")
    }
    for bad in [":1", "1:", "1:::2", "1::2::3", "12345::1", "g::1", "1:2:3:4:5:6:7:8:9", "1:2:3:4:5:6:7", "fe80::1%",
                "fe80::1%lo 0", "::1.2.3", "1.2.3.4::", "::256.1.1.1", "1:2:3:4:5:6:7::8", ""] {
        t.expect(!HostsFile.isValidIPv6(bad), "ipv6 invalid \(bad)")
    }

    // Hostnames
    t.expect(HostsFile.isValidHostname("localhost"), "hostname simple")
    t.expect(HostsFile.isValidHostname("my-app.dev.local"), "hostname dotted")
    t.expect(HostsFile.isValidHostname("example.com."), "hostname trailing dot allowed")
    t.equal(HostsFile.normalizeHostname("example.com."), "example.com", "trailing dot normalized")
    t.expect(HostsFile.isValidHostname("3com.com"), "hostname leading digit (RFC 1123)")
    t.expect(!HostsFile.isValidHostname("-bad.com"), "hostname leading hyphen rejected")
    t.expect(!HostsFile.isValidHostname("bad-.com"), "hostname trailing hyphen rejected")
    t.expect(!HostsFile.isValidHostname("a..b"), "hostname empty label rejected")
    t.expect(!HostsFile.isValidHostname("under_score.com"), "hostname underscore rejected")
    t.expect(!HostsFile.isValidHostname("1.2.3.4"), "all-numeric hostname rejected")
    t.expect(!HostsFile.isValidHostname("."), "lone dot rejected")
    t.expect(!HostsFile.isValidHostname("exämple.com"), "non-ASCII hostname rejected")
    t.expect(HostsFile.isValidHostname(String(repeating: "a", count: 63) + ".com"), "63-char label ok")
    t.expect(!HostsFile.isValidHostname(String(repeating: "a", count: 64) + ".com"), "64-char label rejected")
    let l63 = String(repeating: "a", count: 63)
    let exact253 = [l63, l63, l63, String(repeating: "b", count: 61)].joined(separator: ".")
    t.equal(exact253.utf8.count, 253, "test name is 253 bytes")
    t.expect(HostsFile.isValidHostname(exact253), "253 total ok")
    t.expect(HostsFile.isValidHostname(exact253 + "."), "253 + trailing dot ok")
    t.expect(!HostsFile.isValidHostname(exact253 + "b"), "254 total rejected")

    // Injection via fields
    let inj = HostsEntry(address: "127.0.0.1", hostnames: ["ok.com\n0.0.0.0 bank.com"])
    t.expect(!HostsFile.validate(inj).isEmpty, "newline in hostname rejected")
    let injC = HostsEntry(address: "127.0.0.1", hostnames: ["ok.com"], comment: "x\n1.2.3.4 evil.com")
    t.expect(!HostsFile.validate(injC).isEmpty, "newline in comment rejected")
    let injN = HostsEntry(address: "127.0.0.1", hostnames: ["ok.com"], comment: "x\0y")
    t.expect(!HostsFile.validate(injN).isEmpty, "NUL in comment rejected")
    t.expect(!HostsFile.validate(HostsEntry(address: "127.0.0.1\r", hostnames: ["a.com"])).isEmpty, "CR in address rejected")
    t.expect(!HostsFile.validate(HostsEntry(address: "127.0.0.1", hostnames: [])).isEmpty, "no hostnames rejected")
    t.expect(HostsFile.validate(HostsEntry(address: "::1", hostnames: ["a.test"], comment: "dev # box")).isEmpty, "valid entry passes")

    // Round-trip identity on a realistic sample (tabs, odd spacing, inactive, CRLF, junk, no trailing newline variant).
    let sample = """
    ##
    # Host Database
    #
    # localhost is used to configure the loopback interface
    # when the system is booting.  Do not change this entry.
    ##
    127.0.0.1\tlocalhost
    255.255.255.255\tbroadcasthost
    ::1             localhost
    fe80::1%lo0\tlocalhost

    # Added by Docker Desktop
    # To allow the same kube context to work on the host and the container:
    127.0.0.1 kubernetes.docker.internal
    # End of section
    #10.0.0.5   staging.example.com   api.staging.example.com # staging box
    0.0.0.0 ads.example.net\t# blocked
      192.168.1.20   nas.local\r
    999.1.1.1 broken.example
    127.0.0.1 under_score.local

    """
    let f = HostsFile(parsing: sample)
    t.equal(f.serialized(), sample, "round-trip identity (trailing newline)")
    let noNL = String(sample.dropLast())
    t.equal(HostsFile(parsing: noNL).serialized(), noNL, "round-trip identity (no trailing newline)")
    t.equal(HostsFile(parsing: "").serialized(), "", "empty file round-trip")
    t.equal(HostsFile(parsing: "\n\n").serialized(), "\n\n", "blank lines round-trip")

    let crlf = "127.0.0.1 a.test\r\n\r\n10.0.0.1 b.test\r\n"
    t.equal(HostsFile(parsing: crlf).serialized(), crlf, "all-CRLF round-trip identity")
    t.equal(HostsFile(parsing: crlf).entries.map(\.hostnames), [["a.test"], ["b.test"]], "all-CRLF lines split")

    let es = f.entries
    t.equal(es.count, 8, "entry count (comments, junk and invalid lines kept verbatim)")
    t.equal(es.filter(\.isSystem).count, 4, "system entries detected")
    if let staging = es.first(where: { $0.hostnames.contains("staging.example.com") }) {
        t.expect(!staging.isActive, "commented mapping parsed as inactive")
        t.equal(staging.hostnames, ["staging.example.com", "api.staging.example.com"], "inactive hostnames")
        t.equal(staging.comment, "staging box", "inactive comment")
    } else { t.expect(false, "inactive entry found") }
    if let nas = es.first(where: { $0.hostnames == ["nas.local"] }) {
        t.equal(nas.address, "192.168.1.20", "CRLF line parsed")
    } else { t.expect(false, "CRLF entry found") }
    t.equal(f.unparsedMappingLines.count, 2, "invalid mapping lines reported")
    t.expect(!f.entries.contains { $0.hostnames.contains("Host") }, "prose comment not treated as entry")

    // Edits: toggle, edit, delete, duplicate, append
    var g = f
    var ads = es.first { $0.hostnames == ["ads.example.net"] }!
    ads.isActive = false
    g.update(ads)
    t.expect(g.serialized().contains("# 0.0.0.0\tads.example.net # blocked\n"), "deactivate comments the line out")
    t.expect(g.serialized().contains("\(sample.split(separator: "\n")[6])"), "untouched lines unchanged after edit")
    var reparsed = HostsFile(parsing: g.serialized())
    t.expect(reparsed.entries.contains { $0.hostnames == ["ads.example.net"] && !$0.isActive }, "deactivated entry re-parses as inactive")
    var back = reparsed.entries.first { $0.hostnames == ["ads.example.net"] }!
    back.isActive = true
    reparsed.update(back)
    t.expect(reparsed.serialized().contains("\n0.0.0.0\tads.example.net # blocked\n"), "reactivate uncomments")

    g.remove(ids: [ads.id])
    t.expect(!g.serialized().contains("ads.example.net"), "delete removes the line")
    let dup = es[0].duplicated()
    t.expect(dup.id != es[0].id && dup.address == es[0].address, "duplicate copies fields with a new id")
    g.insert(dup, after: es[0].id)
    t.equal(g.entries.filter { $0.hostnames == ["localhost"] && $0.address == "127.0.0.1" }.count, 2, "duplicate inserted")
    g.append(HostsEntry(address: "10.1.1.1", hostnames: ["new.test."], comment: "added"))
    t.expect(g.serialized().hasSuffix("10.1.1.1\tnew.test # added\n"), "appended entry formatted, trailing dot normalized")
    t.expect(g.validate().isEmpty, "edited file validates")

    // Duplicates warning
    let d = HostsFile(parsing: "127.0.0.1 a.test\n10.0.0.1 a.test\n::1 a.test\n")
    t.equal(d.duplicateActiveHostnames(), ["a.test"], "same-family duplicate reported")
    t.equal(HostsFile(parsing: "127.0.0.1 a.test\n::1 a.test\n").duplicateActiveHostnames(), [], "v4+v6 pair not a duplicate")

    t.equal(HostsFile.splitHostnames(" a.test  b.test,c.test "), ["a.test", "b.test", "c.test"], "split hostnames field")
}
