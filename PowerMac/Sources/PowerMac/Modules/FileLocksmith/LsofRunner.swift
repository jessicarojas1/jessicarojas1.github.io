import Foundation
import PowerMacCore

/// Runs `/usr/sbin/lsof` for one path with a hard timeout. stdout and stderr are
/// drained concurrently on background queues so a large result can never fill
/// the pipe buffer and deadlock the child.
final class LsofRunner: @unchecked Sendable {
    enum RunError: Error, CustomStringConvertible {
        case badPath
        case launch(String)
        case timedOut(Int)
        case cancelled
        case outputTooLarge
        var description: String {
            switch self {
            case .badPath: return "Only absolute paths can be checked."
            case .launch(let m): return "Could not run lsof: \(m)"
            case .timedOut(let s): return "lsof did not finish within \(s) seconds and was stopped. Try a smaller folder."
            case .cancelled: return "Cancelled."
            case .outputTooLarge: return "lsof produced too much output; try a smaller folder."
            }
        }
    }

    static let timeoutSeconds = 20
    static let maxOutputBytes = 64 * 1024 * 1024

    private let lock = NSLock()
    private var process: Process?
    private var cancelled = false

    /// Terminates the running lsof, if any. Safe from any thread.
    func cancel() {
        lock.lock()
        cancelled = true
        let p = process
        lock.unlock()
        if let p, p.isRunning { p.terminate() }
    }

    /// Blocking; call from a background thread.
    func run(path: String, isDirectory: Bool) throws -> LsofParser.Outcome {
        guard let args = LsofParser.arguments(path: path, isDirectory: isDirectory) else { throw RunError.badPath }
        let p = Process()
        p.executableURL = URL(fileURLWithPath: LsofParser.executablePath)
        p.arguments = args
        p.standardInput = FileHandle.nullDevice
        let out = Pipe(), err = Pipe()
        p.standardOutput = out
        p.standardError = err

        lock.lock()
        if cancelled { lock.unlock(); throw RunError.cancelled }
        process = p
        lock.unlock()
        defer { lock.lock(); process = nil; lock.unlock() }

        do { try p.run() } catch { throw RunError.launch(error.localizedDescription) }

        let group = DispatchGroup()
        let ioQueue = DispatchQueue(label: "com.powermac.lsof.io", attributes: .concurrent)
        let outBuf = Buffer(), errBuf = Buffer()
        var tooLarge = false
        let tooLargeLock = NSLock()
        for (handle, buf, cap) in [(out.fileHandleForReading, outBuf, Self.maxOutputBytes), (err.fileHandleForReading, errBuf, 64 * 1024)] {
            group.enter()
            ioQueue.async {
                defer { group.leave() }
                while true {
                    let chunk = handle.availableData  // blocks until data or EOF
                    if chunk.isEmpty { break }
                    if buf.append(chunk, cap: cap) == false, cap == Self.maxOutputBytes {
                        tooLargeLock.lock(); tooLarge = true; tooLargeLock.unlock()
                        if p.isRunning { p.terminate() }
                    }
                }
            }
        }

        // Watchdog: SIGTERM at the deadline, SIGKILL two seconds later if still alive.
        let timedOut = Flag()
        let watchdog = DispatchWorkItem {
            guard p.isRunning else { return }
            timedOut.set()
            p.terminate()
            DispatchQueue.global().asyncAfter(deadline: .now() + 2) {
                if p.isRunning { kill(p.processIdentifier, SIGKILL) }
            }
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + .seconds(Self.timeoutSeconds), execute: watchdog)

        group.wait()          // both pipes reached EOF (child exited or was killed)
        p.waitUntilExit()
        watchdog.cancel()

        lock.lock(); let wasCancelled = cancelled; lock.unlock()
        if wasCancelled { throw RunError.cancelled }
        if timedOut.isSet { throw RunError.timedOut(Self.timeoutSeconds) }
        tooLargeLock.lock(); let big = tooLarge; tooLargeLock.unlock()
        if big { throw RunError.outputTooLarge }

        let stdout = String(decoding: outBuf.data, as: UTF8.self)
        let stderr = String(decoding: errBuf.data, as: UTF8.self)
        return LsofParser.outcome(status: p.terminationStatus, stdout: stdout, stderr: stderr)
    }

    private final class Buffer: @unchecked Sendable {
        private let lock = NSLock()
        private var storage = Data()
        /// Returns false once `cap` is exceeded (further data is dropped).
        func append(_ d: Data, cap: Int) -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard storage.count + d.count <= cap else { return false }
            storage.append(d)
            return true
        }
        var data: Data { lock.lock(); defer { lock.unlock() }; return storage }
    }

    private final class Flag: @unchecked Sendable {
        private let lock = NSLock()
        private var value = false
        func set() { lock.lock(); value = true; lock.unlock() }
        var isSet: Bool { lock.lock(); defer { lock.unlock() }; return value }
    }
}
