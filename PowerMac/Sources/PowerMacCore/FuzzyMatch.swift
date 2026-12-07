import Foundation

/// Launcher ranking. Case- and diacritic-insensitive.
///
/// Tiers (higher is better; a candidate only gets the best tier it qualifies for):
///   1000          exact match
///   800...900     prefix of the whole candidate (shorter candidates win)
///   600...700     match starting at a word boundary ("code" in "Visual Studio Code")
///   550...599     query equals the word initials, in order ("vsc" → "Visual Studio Code")
///   400...500     substring elsewhere
///   1...399       in-order subsequence (consecutive runs and word starts score higher)
///   nil           no match, or empty query
public enum FuzzyMatch {
    public static func score(query: String, candidate: String) -> Int? {
        let q = units(query.trimmingCharacters(in: .whitespacesAndNewlines))
        let c = units(candidate)
        guard !q.isEmpty, !c.isEmpty, q.count <= c.count else { return nil }
        let starts = wordStarts(candidate, count: c.count)

        if q == c { return 1000 }
        if c.starts(with: q) { return max(800, 900 - (c.count - q.count)) }

        // Earliest substring occurrence, preferring one that starts a word.
        var firstSub: Int?
        var wordSub: Int?
        if q.count <= c.count {
            for i in 0...(c.count - q.count) where c[i] == q[0] && Array(c[i..<(i + q.count)]) == q {
                if firstSub == nil { firstSub = i }
                if starts.contains(i) { wordSub = i; break }
            }
        }
        if let w = wordSub { return max(600, 700 - w) }

        let initials = starts.sorted().map { c[$0] }
        if q.count >= 2, initials.starts(with: q) { return max(550, 599 - (initials.count - q.count)) }

        if let s = firstSub { return max(400, 500 - s) }

        // Subsequence.
        var score = 100
        var ci = 0
        var prev = -2
        for unit in q {
            guard let found = c[ci...].firstIndex(of: unit) else { return nil }
            if found == prev + 1 { score += 15 }      // consecutive run
            if starts.contains(found) { score += 10 } // lands on a word start
            score -= min(found - ci, 10)              // gap penalty
            prev = found
            ci = found + 1
        }
        score -= (c.count - q.count) / 4
        return min(399, max(1, score))
    }

    /// Lowercased, diacritic-folded comparison units (one per Character).
    static func units(_ s: String) -> [String] {
        s.folding(options: [.diacriticInsensitive, .caseInsensitive, .widthInsensitive], locale: nil)
            .map { String($0).lowercased() }
    }

    /// Indices (into `units`) where a word starts: index 0, after a separator,
    /// or at a lower→upper case transition (camelCase) in the original string.
    static func wordStarts(_ s: String, count: Int) -> Set<Int> {
        let folded = Array(s.folding(options: [.diacriticInsensitive, .widthInsensitive], locale: nil))
        guard folded.count == count else { return [0] } // folding changed length; fall back safely
        var out: Set<Int> = [0]
        let separators: Set<Character> = [" ", "-", "_", ".", "/", "(", ")", "[", "]", "&", "+", ":"]
        for i in 1..<max(1, folded.count) {
            let p = folded[i - 1], ch = folded[i]
            if separators.contains(ch) { continue }
            if separators.contains(p) || (p.isLowercase && ch.isUppercase) || (!p.isNumber && ch.isNumber) {
                out.insert(i)
            }
        }
        return out
    }
}
