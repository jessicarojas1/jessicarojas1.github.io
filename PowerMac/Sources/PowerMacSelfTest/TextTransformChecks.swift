import Foundation
import PowerMacCore

func runTextTransformChecks(_ t: inout Checker) {
    t.suite = "TextTransforms"
    func ap(_ k: TextTransformKind, _ s: String, html: String? = nil) -> String? { try? TextTransforms.apply(k, text: s, html: html) }
    func fails(_ k: TextTransformKind, _ s: String) -> Bool { (try? TextTransforms.apply(k, text: s)) == nil }

    // Case
    t.equal(ap(.uppercase, "abc ß"), "ABC SS", "uppercase")
    t.equal(ap(.lowercase, "ÀBC"), "àbc", "lowercase")
    t.equal(ap(.titleCase, "hello wORLD, don't stop-me now"), "Hello World, Don't Stop-Me Now", "title case")
    t.equal(ap(.titleCase, "(quoted) \"text\""), "(Quoted) \"Text\"", "title case after punctuation")

    // Lines
    t.equal(ap(.trimWhitespace, "  \n  a  \n\tb\t\n\n"), "a\n\tb", "trim whitespace keeps inner indentation")
    t.equal(ap(.removeLineBreaks, "one\r\ntwo\n\n  three \rfour"), "one two three four", "remove line breaks (CRLF/CR/blank)")
    t.equal(ap(.sortLines, "b\nA\nfile10\nfile2\na\n"), "A\na\nb\nfile2\nfile10\n", "sort lines (case-insensitive, numeric, stable, trailing NL)")
    t.equal(ap(.removeDuplicateLines, "x\ny\nx\nz\ny"), "x\ny\nz", "remove duplicate lines keeps first order")

    // URL
    t.equal(ap(.urlEncode, "a b&c=d/é"), "a%20b%26c%3Dd%2F%C3%A9", "url encode")
    t.equal(ap(.urlDecode, "a%20b%26c%3Dd%2F%C3%A9"), "a b&c=d/é", "url decode")
    t.equal(ap(.urlDecode, "a+b"), "a+b", "url decode leaves +")
    t.expect(fails(.urlDecode, "%E0%A4%A"), "url decode malformed rejected")

    // Base64
    t.equal(ap(.base64Encode, "hello ✓"), "aGVsbG8g4pyT", "base64 encode utf8")
    t.equal(ap(.base64Decode, "aGVsbG8g4pyT"), "hello ✓", "base64 decode")
    t.equal(ap(.base64Decode, "aGk"), "hi", "base64 missing padding")
    t.equal(ap(.base64Decode, "aG\nk="), "hi", "base64 with whitespace")
    t.equal(ap(.base64Decode, "-_8"), nil, "url-safe alphabet decoded bytes not utf8 → error")
    t.equal(ap(.base64Decode, Data("??>".utf8).base64EncodedString().replacingOccurrences(of: "/", with: "_")), "??>", "url-safe alphabet")
    t.expect(fails(.base64Decode, "a"), "base64 impossible length rejected")
    t.expect(fails(.base64Decode, "!!!!"), "base64 bad chars rejected")
    t.expect(fails(.base64Decode, "/w=="), "base64 non-UTF-8 rejected")

    // JSON escape
    t.equal(ap(.jsonEscape, "a\"b\\c\nd\te\u{01}\u{2028}/"), "a\\\"b\\\\c\\nd\\te\\u0001\\u2028/", "json escape")

    // JSON format
    t.equal(ap(.jsonMinify, "{ \"b\" : 1 ,\n \"a\" : [ 1, 2 ], \"s\": \"x , y\" }"), "{\"b\":1,\"a\":[1,2],\"s\":\"x , y\"}", "minify preserves key order and string spaces")
    t.equal(ap(.jsonPretty, "{\"b\":1,\"a\":[],\"o\":{},\"n\":[1,{\"k\":\"v\\\"}\"}]}"),
            "{\n  \"b\": 1,\n  \"a\": [],\n  \"o\": {},\n  \"n\": [\n    1,\n    {\n      \"k\": \"v\\\"}\"\n    }\n  ]\n}", "pretty-print")
    t.equal(ap(.jsonMinify, "1.50e10"), "1.50e10", "number literal preserved")
    t.expect(fails(.jsonPretty, "{\"a\":}"), "invalid json rejected")
    t.expect(fails(.jsonPretty, "{'a':1}"), "single-quoted json rejected")
    t.expect(fails(.jsonPretty, "   "), "blank json rejected")

    // CSV
    let rows = try? TextTransforms.parseCSV("a,\"b,c\",\"d \"\"q\"\"\"\r\n1,\"multi\nline\",3\n")
    t.equal(rows ?? [], [["a", "b,c", "d \"q\""], ["1", "multi\nline", "3"]], "csv quotes, escaped quotes, CRLF, embedded newline")
    t.equal((try? TextTransforms.parseCSV("a,b\n\n1,2")) ?? [], [["a", "b"], ["1", "2"]], "csv blank line skipped")
    t.equal((try? TextTransforms.parseCSV("a,,\n")) ?? [], [["a", "", ""]], "csv empty trailing fields")
    t.expect((try? TextTransforms.parseCSV("a,\"b")) == nil, "csv unterminated quote rejected")
    t.expect((try? TextTransforms.parseCSV("a,\"b\"x")) == nil, "csv text after quote rejected")
    t.expect((try? TextTransforms.parseCSV("a,b\"c")) == nil, "csv stray quote rejected")
    t.equal(ap(.csvToJSON, "name,age\nAda,36\n"), "[\n  {\n    \"name\": \"Ada\",\n    \"age\": \"36\"\n  }\n]", "csv → json")
    t.equal(ap(.csvToJSON, "x\ty\n1\t2"), "[\n  {\n    \"x\": \"1\",\n    \"y\": \"2\"\n  }\n]", "tsv detected")
    t.equal(ap(.csvToJSON, "a,a,\n1,2,3,4\n5"),
            "[\n  {\n    \"a\": \"1\",\n    \"a_2\": \"2\",\n    \"column3\": \"3\",\n    \"column4\": \"4\"\n  },\n  {\n    \"a\": \"5\",\n    \"a_2\": \"\",\n    \"column3\": \"\",\n    \"column4\": \"\"\n  }\n]",
            "csv duplicate/empty headers, ragged rows")
    t.equal(ap(.csvToJSON, "h1,h2"), "[]", "header-only csv → []")
    if let j = ap(.csvToJSON, "q\n\"say \"\"hi\"\"\n\""), let d = j.data(using: .utf8) {
        t.expect((try? JSONSerialization.jsonObject(with: d)) != nil, "csv → json output is valid JSON with escapes")
    } else { t.expect(false, "csv with quotes converted") }

    // HTML → Markdown
    let html = """
    <html><head><title>T</title><style>p{color:red}</style></head><body>
    <h1>Title &amp; more</h1><p>Hello <b>bold</b> and <i>it</i>, <a href="https://x.test/a b">link</a>.</p>
    <script>alert('x')</script>
    <ul><li>one</li><li>two<ul><li>nested</li></ul></li></ul>
    <ol start="3"><li>three</li><li>four</li></ol>
    <p>Use <code>ls -la</code></p><pre>line1
      line2 &lt;x&gt;</pre>
    <a href="javascript:alert(1)">bad</a><br>
    <img src="https://x.test/i.png" alt="pic"><hr><blockquote>quoted</blockquote>
    <p>&#169; &#x2014; &nbsp;&unknown; &lt;</p>
    </body></html>
    """
    let md = TextTransforms.htmlToMarkdown(html)
    t.expect(md.hasPrefix("# Title & more"), "md heading + entity")
    t.expect(md.contains("Hello **bold** and *it*, [link](https://x.test/a%20b)."), "md inline formatting + link")
    t.expect(!md.contains("alert") && !md.contains("color:red") && !md.contains("T\n"), "md drops script/style/title")
    t.expect(md.contains("- one\n- two\n   - nested"), "md nested unordered list")
    t.expect(md.contains("3. three\n4. four"), "md ordered list with start")
    t.expect(md.contains("Use `ls -la`"), "md inline code")
    t.expect(md.contains("```\nline1\n  line2 <x>\n```"), "md pre block keeps whitespace")
    t.expect(md.contains("bad") && !md.contains("javascript"), "md javascript link dropped, text kept")
    t.expect(md.contains("![pic](https://x.test/i.png)"), "md image")
    t.expect(md.contains("---") && md.contains("> quoted"), "md hr + blockquote")
    t.expect(md.contains("© — ") && md.contains("&unknown;") && md.hasSuffix("<"), "md entity decoding (numeric, unknown kept)")
    t.expect(!md.contains("\n\n\n"), "md no triple newlines")
    t.equal(ap(.markdown, "plain *text*"), "plain *text*", "markdown without html returns text")
    t.equal(ap(.markdown, "fallback", html: "<p>A</p><p>B</p>"), "A\n\nB", "markdown prefers html")
    t.equal(TextTransforms.htmlToPlainText("<p>a&amp;b</p><script>x</script><div>c   d</div>"), "a&b\n\nc d", "html → plain text (blocks separated by one blank line)")
    t.equal(ap(.plainText, "", html: "<b>x</b>"), "x", "plain text from html-only clipboard")
    t.equal(TextTransforms.htmlToMarkdown("<p>unclosed <b>bold"), "unclosed **bold", "malformed html tolerated")
    t.equal(TextTransforms.htmlToMarkdown("a < b and 1<2"), "a < b and 1<2", "lone < kept as text")
    t.equal(TextTransforms.decodeEntities("&#0;&#x110000;&amp"), "&#0;&#x110000;&amp", "invalid code points kept")

    // Limits
    t.expect(fails(.uppercase, ""), "empty input rejected")
    t.expect(fails(.uppercase, String(repeating: "a", count: TextTransforms.maxInputBytes + 1)), "oversized input rejected")

    // Every transform terminates on odd input without crashing
    for k in TextTransformKind.allCases { _ = ap(k, "\u{0}\"<>&\r\n,\t%") }
    t.expect(true, "all transforms survive control characters")

    // Ollama rules
    t.suite = "Ollama"
    t.equal((try? OllamaRules.generateURL(endpoint: "http://localhost:11434"))?.absoluteString, "http://localhost:11434/api/generate", "endpoint → generate URL")
    t.equal((try? OllamaRules.generateURL(endpoint: "http://127.0.0.1:11434/"))?.absoluteString, "http://127.0.0.1:11434/api/generate", "trailing slash ok")
    t.equal((try? OllamaRules.generateURL(endpoint: "http://[::1]:11434"))?.absoluteString, "http://[::1]:11434/api/generate", "ipv6 endpoint")
    t.expect((try? OllamaRules.generateURL(endpoint: "file:///etc/passwd")) == nil, "file scheme rejected")
    t.expect((try? OllamaRules.generateURL(endpoint: "http://u:p@localhost:11434")) == nil, "credentials rejected")
    t.expect((try? OllamaRules.generateURL(endpoint: "http://localhost:11434/x?y")) == nil, "path/query rejected")
    t.expect((try? OllamaRules.generateURL(endpoint: "localhost:11434")) == nil, "missing scheme rejected")
    t.expect(OllamaRules.isLoopback(endpoint: "http://localhost:11434"), "localhost is loopback")
    t.expect(OllamaRules.isLoopback(endpoint: "http://127.0.0.1:1"), "127.0.0.1 is loopback")
    t.expect(OllamaRules.isLoopback(endpoint: "http://[::1]:11434"), "::1 is loopback")
    t.expect(!OllamaRules.isLoopback(endpoint: "http://gpu.lan:11434"), "LAN host not loopback")
    t.expect(!OllamaRules.isLoopback(endpoint: "http://localhost.evil.com"), "localhost.evil.com not loopback")
    t.expect(!OllamaRules.isLoopback(endpoint: "http://127.0.0.1.nip.io"), "127.0.0.1.nip.io not loopback")
    t.expect(OllamaRules.isValidModelName("llama3.1:8b-instruct"), "model with tag")
    t.expect(OllamaRules.isValidModelName("library/qwen2.5"), "model with namespace")
    t.expect(!OllamaRules.isValidModelName("bad model"), "model with space rejected")
    t.expect(!OllamaRules.isValidModelName(""), "empty model rejected")
    if let body = try? OllamaRules.requestBody(model: "llama3.1", instruction: "fix typos", text: "teh \"cat\""),
       let obj = try? JSONSerialization.jsonObject(with: body) as? [String: Any] {
        t.equal(obj["model"] as? String, "llama3.1", "body model")
        t.equal(obj["stream"] as? Bool, false, "body stream false")
        t.expect((obj["prompt"] as? String)?.contains("teh \"cat\"") ?? false, "body prompt contains text")
    } else { t.expect(false, "request body built") }
    t.expect((try? OllamaRules.requestBody(model: "m", instruction: "x", text: String(repeating: "a", count: 20_001))) == nil, "input over 20,000 chars refused")
    t.expect((try? OllamaRules.requestBody(model: "m", instruction: "x", text: String(repeating: "a", count: 20_000))) != nil, "input of exactly 20,000 chars ok")
    t.expect((try? OllamaRules.requestBody(model: "m", instruction: "  ", text: "a")) == nil, "blank instruction refused")
    t.equal(try? OllamaRules.parseResponse(Data("{\"response\":\" hi \\n\",\"done\":true}".utf8)), "hi", "parse response")
    t.expect((try? OllamaRules.parseResponse(Data("{\"error\":\"model not found\"}".utf8))) == nil, "error response surfaced")
    t.expect((try? OllamaRules.parseResponse(Data("<html>".utf8))) == nil, "non-json response rejected")
    t.expect((try? OllamaRules.parseResponse(Data("{\"response\":\"  \"}".utf8))) == nil, "empty response rejected")
}
