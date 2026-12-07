import Foundation

/// Performs a batch of same-directory renames safely.
///
/// Two-phase: every source is first moved to a unique temporary name in its own
/// directory, then each temporary is moved to its final name. This makes swaps
/// (a→b, b→a) and case-only renames on case-insensitive APFS work. `moveItem`
/// never overwrites, so an unexpected file at the destination aborts the batch.
/// On any failure every completed step is undone in reverse order.
struct RenameExecutor {
    struct Move: Equatable { var from: URL; var to: URL }

    enum Failure: Error, CustomStringConvertible {
        /// The batch failed and was rolled back completely.
        case rolledBack(String)
        /// The batch failed and rollback also failed; `stranded` lists items left at a
        /// temporary or new name so the user can fix them by hand.
        case partial(String, stranded: [String])

        var description: String {
            switch self {
            case .rolledBack(let m): return "\(m) Nothing was renamed."
            case .partial(let m, let s): return "\(m) Some items could not be restored: \(s.joined(separator: ", "))"
            }
        }
    }

    private let fm = FileManager()

    private static func trimmed(_ error: Error) -> String {
        var s = error.localizedDescription.trimmingCharacters(in: .whitespaces)
        if !s.hasSuffix(".") { s += "." }
        return s
    }

    /// - Parameter deepestFirst: process directories with more path components first.
    ///   Use true when applying (children are renamed before their parent folder) and
    ///   false when undoing (the parent is restored before children, so the children's
    ///   recorded paths become valid again).
    func perform(_ moves: [Move], deepestFirst: Bool) throws {
        let groups = Dictionary(grouping: moves) { $0.from.deletingLastPathComponent().path }
        let orderedDirs = groups.keys.sorted { a, b in
            let da = a.split(separator: "/").count, db = b.split(separator: "/").count
            return da == db ? a < b : (deepestFirst ? da > db : da < db)
        }
        // Completed physical steps (from → to), for rollback.
        var done: [Move] = []

        func rollback(_ reason: String) -> Failure {
            var stranded: [String] = []
            for step in done.reversed() {
                do { try fm.moveItem(at: step.to, to: step.from) }
                catch { stranded.append("\(step.to.lastPathComponent) (should be \(step.from.lastPathComponent))") }
            }
            return stranded.isEmpty ? .rolledBack(reason) : .partial(reason, stranded: stranded)
        }

        for dir in orderedDirs {
            let group = groups[dir] ?? []
            var temps: [(temp: URL, final: URL)] = []
            for m in group {
                let temp = m.from.deletingLastPathComponent()
                    .appendingPathComponent(".powermac-rename-\(UUID().uuidString)")
                do {
                    try fm.moveItem(at: m.from, to: temp)
                } catch {
                    throw rollback("Could not rename “\(m.from.lastPathComponent)”: \(Self.trimmed(error))")
                }
                done.append(Move(from: m.from, to: temp))
                temps.append((temp, m.to))
            }
            for t in temps {
                do {
                    try fm.moveItem(at: t.temp, to: t.final)
                } catch {
                    throw rollback("Could not rename to “\(t.final.lastPathComponent)”: \(Self.trimmed(error))")
                }
                done.append(Move(from: t.temp, to: t.final))
            }
        }
    }
}
