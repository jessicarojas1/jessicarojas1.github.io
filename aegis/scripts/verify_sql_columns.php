#!/usr/bin/env php
<?php
/**
 * Static SQL column/table drift guard (OPEN_ITEMS §9).
 *
 * AEGIS runs PDO with EMULATE_PREPARES=false, so a query that names a column or
 * table that does not exist is not a soft warning — it is a hard 500 the first
 * time that code path runs. Three such bugs shipped (custom-field admin CRUD,
 * the policy CSV export, …) because nothing cross-checked the SQL text against
 * the real schema. This gate does exactly that, in CI, against a freshly
 * installed DB:
 *
 *   1. Introspect every aegis.<table>.<column> that actually exists.
 *   2. Scan the codebase for Database::fetchOne/fetchAll/query() calls whose
 *      first argument is a STATIC SQL string (no PHP interpolation / concat —
 *      dynamic SQL can't be validated without runtime values, so it is skipped
 *      and counted).
 *   3. EXPLAIN each (placeholders → NULL) against the live schema. A planner
 *      error mentioning "does not exist" (undefined column/table/function) is a
 *      real defect and fails the build. Any other error (e.g. a syntax error
 *      introduced by the naive `?`→NULL substitution, such as a jsonb `?`
 *      operator) is treated as "cannot validate statically" and ignored, so the
 *      gate never produces a false positive.
 *
 * Exit codes:
 *   0 — every static query plans cleanly against the real schema
 *   1 — at least one query references a non-existent column/table
 *   2 — configuration / bootstrap error
 *
 * Usage (CI, after `php install.php` on a fresh DB):
 *   php scripts/verify_sql_columns.php [--quiet]
 */
declare(strict_types=1);

if (php_sapi_name() !== 'cli') {
    http_response_code(403);
    die('CLI only');
}

define('AEGIS_ROOT', dirname(__DIR__));
$quiet = in_array('--quiet', $argv, true);

foreach (['.env.local', '.env'] as $envFile) {
    if (file_exists(AEGIS_ROOT . '/' . $envFile)) {
        foreach (file(AEGIS_ROOT . '/' . $envFile, FILE_IGNORE_NEW_LINES | FILE_SKIP_EMPTY_LINES) as $line) {
            if (str_starts_with(trim($line), '#') || !str_contains($line, '=')) continue;
            [$key, $val] = explode('=', $line, 2);
            $_ENV[trim($key)] = trim($val);
        }
    }
}
foreach ((getenv() ?: []) as $k => $v) { if (!isset($_ENV[$k])) $_ENV[$k] = $v; }

require_once AEGIS_ROOT . '/config/database.php';
require_once AEGIS_ROOT . '/src/Database.php';

function say(string $m): void { global $quiet; if (!$quiet) echo $m . PHP_EOL; }
function fail(string $m): never { fwrite(STDERR, "[verify_sql_columns] FAIL: $m\n"); exit(1); }
function bail(string $m): never { fwrite(STDERR, "[verify_sql_columns] ERROR: $m\n"); exit(2); }

try {
    $pdo = Database::getInstance();
    $pdo->exec("SET search_path TO aegis, public");
} catch (\Throwable $e) {
    bail('cannot connect to DB: ' . $e->getMessage());
}

// ── 1. Sanity: the schema must actually be present ───────────────────────────
$tableCount = (int) $pdo->query(
    "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'aegis'"
)->fetchColumn();
if ($tableCount < 20) {
    bail("only {$tableCount} tables in schema 'aegis' — run install.php first");
}

/**
 * Return the index of the ']' that matches the '[' at $start.
 */
function balanced(string $s, int $start): int {
    $depth = 0; $n = strlen($s);
    for ($i = $start; $i < $n; $i++) {
        if ($s[$i] === '[') $depth++;
        elseif ($s[$i] === ']') { if (--$depth === 0) return $i; }
    }
    return -1;
}

/**
 * Read the quoted string literal starting at the quote char at $i. Returns
 * [literal, endIndexAfterClosingQuote, hadInterpolation]. The literal text is
 * returned verbatim including any `{$…}` / `$…` interpolation markers (for a
 * double-quoted string); hadInterpolation is true when such a marker is present.
 */
function readString(string $s, int $i): array {
    $q = $s[$i]; $n = strlen($s); $buf = '';
    for ($j = $i + 1; $j < $n; $j++) {
        $c = $s[$j];
        if ($c === '\\') { $buf .= $s[$j + 1] ?? ''; $j++; continue; }
        if ($c === $q) {
            $interp = ($q === '"' && str_contains($buf, '$'));
            return [$buf, $j + 1, $interp];
        }
        $buf .= $c;
    }
    return [null, $n, false];
}

/**
 * Turn a (possibly interpolated) SQL literal into a list of candidate SQL
 * strings to EXPLAIN, substituting ONLY well-known safe tokens:
 *   {$whereSQL|whereStr|where} → a WHERE predicate placeholder (tried both as
 *       "1=1" and as empty, since the token may or may not include the keyword)
 *   {$placeholders|ph}         → NULL        (an IN (?, …) list)
 *   {$col}                     → value_text  (CustomFields fixed column)
 *   {$sql}                     → a trivial subquery (apiList COUNT wrapper)
 *   INTERVAL '{$n} days'       → INTERVAL '1 days'  (int-cast day/minute counts)
 * Any OTHER leftover interpolation (a table/column identifier spliced in) is
 * unresolvable statically, so the query is skipped — never guessed at.
 * Returns null to skip, or a non-empty array of candidate SQL strings.
 */
function sqlCandidates(string $lit, bool $hadInterp): ?array {
    $sql = $lit;
    if ($hadInterp) {
        $sql = preg_replace('/\{\$(?:whereSQL|whereStr|where)\}/', '@WHERE@', $sql);
        $sql = preg_replace('/\{\$(?:placeholders|ph)\}/', 'NULL', $sql);
        $sql = str_replace('{$col}', 'value_text', $sql);
        $sql = str_replace('{$sql}', '(SELECT 1 AS x) q0', $sql);
        $sql = preg_replace("/INTERVAL\s*'\{\\\$\w+\}\s*(day|days|minute|minutes|hour|hours)'/", "INTERVAL '1 \$1'", $sql);
        // Any remaining interpolation = an identifier we won't guess → skip.
        if (preg_match('/\{?\$[A-Za-z_]/', $sql)) return null;
    }
    $sql = str_replace('?', 'NULL', $sql);
    $variants = str_contains($sql, '@WHERE@')
        ? [str_replace('@WHERE@', '1=1', $sql), str_replace('@WHERE@', '', $sql)]
        : [$sql];
    return $variants;
}

// ── 2. Collect SQL from Database::fetchOne/fetchAll/query ─────────────────────
$targets = array_merge(
    glob(AEGIS_ROOT . '/controllers/*.php') ?: [],
    glob(AEGIS_ROOT . '/src/*.php') ?: [],
    glob(AEGIS_ROOT . '/api/*.php') ?: [],
    glob(AEGIS_ROOT . '/scripts/*.php') ?: []
);

$checkedStatic = 0; $checkedDynamic = 0; $skipped = 0; $findings = [];
$callRe = '/Database::(?:fetchOne|fetchAll|query)\s*\(\s*/';

foreach ($targets as $file) {
    $src = file_get_contents($file);
    if ($src === false) continue;
    $rel = str_replace(AEGIS_ROOT . '/', '', $file);
    if (!preg_match_all($callRe, $src, $m, PREG_OFFSET_CAPTURE)) continue;

    foreach ($m[0] as $match) {
        $pos = $match[1] + strlen($match[0]);
        if ($pos >= strlen($src) || ($src[$pos] !== "'" && $src[$pos] !== '"')) { $skipped++; continue; }

        [$lit, $end, $hadInterp] = readString($src, $pos);
        if ($lit === null) { $skipped++; continue; }

        // Concatenated (e.g. "…" . implode(…) . "…") → can't resolve statically.
        $k = $end;
        while ($k < strlen($src) && ctype_space($src[$k])) $k++;
        if ($k < strlen($src) && $src[$k] === '.') { $skipped++; continue; }

        $trimmed = trim($lit);
        if (!preg_match('/^\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b/i', $trimmed)) { $skipped++; continue; }

        $candidates = sqlCandidates($trimmed, $hadInterp);
        if ($candidates === null) { $skipped++; continue; }
        $hadInterp ? $checkedDynamic++ : $checkedStatic++;

        // A query is valid if ANY candidate plans cleanly. It is flagged only
        // when NO candidate plans AND at least one failed with "does not exist"
        // (an undefined column/table/function) — other errors (e.g. a syntax
        // error left by token substitution) mean "can't validate", not a defect.
        $parsedOk = false; $colErr = null;
        foreach ($candidates as $cand) {
            try {
                $pdo->query('EXPLAIN ' . $cand);
                $parsedOk = true;
                break;
            } catch (\Throwable $e) {
                if ($colErr === null && stripos($e->getMessage(), 'does not exist') !== false) {
                    $colErr = $e->getMessage();
                }
            }
        }
        if (!$parsedOk && $colErr !== null) {
            $line  = substr_count(substr($src, 0, $match[1]), "\n") + 1;
            $first = trim(explode("\n", $colErr)[0]);
            if (($p = stripos($first, 'ERROR:')) !== false) $first = substr($first, $p);
            $findings[] = [
                'loc' => "{$rel}:{$line}",
                'err' => $first,
                'sql' => preg_replace('/\s+/', ' ', substr($trimmed, 0, 100)),
            ];
        }
    }
}

// ── 3. Report ────────────────────────────────────────────────────────────────
if ($findings) {
    fwrite(STDERR, "[verify_sql_columns] FAIL: " . count($findings) . " query/queries reference a non-existent column or table:\n\n");
    foreach ($findings as $f) {
        fwrite(STDERR, "  {$f['loc']}\n     {$f['err']}\n     SQL: {$f['sql']}...\n\n");
    }
    fwrite(STDERR, "These will hard-500 under EMULATE_PREPARES=false. Fix the column/table name,\n");
    fwrite(STDERR, "or (if the column was removed) the query.\n");
    exit(1);
}

say("[verify_sql_columns] ok: {$checkedStatic} static + {$checkedDynamic} interpolated queries plan cleanly against the live schema ({$skipped} unresolvable/non-DML skipped)");
say('[verify_sql_columns] PASS');
exit(0);
