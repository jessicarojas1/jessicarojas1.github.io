import Foundation

/// The only HTTP client PowerMac uses (logo URL, optional Ollama).
/// - Never follows redirects: a 3xx from the configured host could otherwise
///   re-send a POST body (clipboard text) to a different host.
/// - Streams the body and aborts once `maxBytes` is exceeded, so a huge or
///   slow-drip response can't exhaust memory; the session's resource timeout
///   bounds total time.
enum SafeHTTP {
    enum Failure: LocalizedError {
        case tooLarge(Int), redirected(Int)
        var errorDescription: String? {
            switch self {
            case .tooLarge(let n): return "Response exceeded \(n / 1024) KB."
            case .redirected(let s): return "Server answered with a redirect (HTTP \(s)); redirects are not followed."
            }
        }
    }

    private final class NoRedirect: NSObject, URLSessionTaskDelegate {
        func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                        newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
            completionHandler(nil)
        }
    }

    static func makeSession(timeout: TimeInterval) -> URLSession {
        let cfg = URLSessionConfiguration.ephemeral
        cfg.timeoutIntervalForRequest = timeout
        cfg.timeoutIntervalForResource = timeout
        cfg.urlCache = nil
        cfg.httpCookieStorage = nil
        return URLSession(configuration: cfg)
    }

    static func data(_ request: URLRequest, session: URLSession, maxBytes: Int) async throws -> (Data, HTTPURLResponse?) {
        let (bytes, resp) = try await session.bytes(for: request, delegate: NoRedirect())
        let http = resp as? HTTPURLResponse
        if let s = http?.statusCode, (300..<400).contains(s) { throw Failure.redirected(s) }
        if let expected = http?.expectedContentLength, expected > Int64(maxBytes) { throw Failure.tooLarge(maxBytes) }
        var data = Data()
        data.reserveCapacity(min(maxBytes, 256 * 1024))
        for try await byte in bytes {
            data.append(byte)
            if data.count > maxBytes { throw Failure.tooLarge(maxBytes) }
        }
        return (data, http)
    }
}
