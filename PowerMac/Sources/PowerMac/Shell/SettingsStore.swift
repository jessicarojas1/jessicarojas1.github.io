import Foundation
import os

/// JSON-in-UserDefaults persistence. All keys are namespaced `powermac.`.
/// Settings are per-user and local; PowerMac has no backend.
enum SettingsStore {
    private static let defaults = UserDefaults.standard
    private static let prefix = "powermac."

    static func load<T: Decodable>(_ type: T.Type, key: String) -> T? {
        guard let data = defaults.data(forKey: prefix + key) else { return nil }
        do {
            return try JSONDecoder().decode(T.self, from: data)
        } catch {
            // A schema change or corrupt value must not crash the app; fall back to defaults.
            Log.errorPublic("settings decode failed for \(key)")
            return nil
        }
    }

    static func save<T: Encodable>(_ value: T, key: String) {
        do {
            defaults.set(try JSONEncoder().encode(value), forKey: prefix + key)
        } catch {
            Log.errorPublic("settings encode failed for \(key)")
        }
    }

    static func remove(key: String) { defaults.removeObject(forKey: prefix + key) }

    /// Removes every PowerMac key (used by "Reset all settings").
    static func resetAll() {
        for k in defaults.dictionaryRepresentation().keys where k.hasPrefix(prefix) {
            defaults.removeObject(forKey: k)
        }
    }
}

/// Unified logging. View with: `log stream --predicate 'subsystem == "com.powermac.app"' --info`
///
/// `info` / `error` are PRIVATE by default (shown as `<private>` to other users and
/// in sysdiagnoses) because messages may contain file names, app names or paths.
/// Use `infoPublic` / `errorPublic` only for fixed operational text (module ids,
/// hotkey display strings, OSStatus codes) that can never contain user data.
enum Log {
    private static let logger = Logger(subsystem: "com.powermac.app", category: "app")
    static func info(_ s: String) { logger.info("\(s, privacy: .private)") }
    static func error(_ s: String) { logger.error("\(s, privacy: .private)") }
    static func infoPublic(_ s: String) { logger.notice("\(s, privacy: .public)") }  // notice: kept on disk; .info is memory-only and soon lost
    static func errorPublic(_ s: String) { logger.error("\(s, privacy: .public)") }
}
