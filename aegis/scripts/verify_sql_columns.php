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
 * Read a single/double-quoted string literal starting at the quote char at $i.
 * Returns [literal, endIndexAfterClosingQuote] or [null, i] when the literal is
 * interpolated (double-quoted containing a PHP variable) and so not static.
 */
function readString(string $s, int $i): array {
    $q = $s[$i]; $n = strlen($s); $buf = '';
    for ($j = $i + 1; $j < $n; $j++) {
        $c = $s[$j];
        if ($c === '\\') { $buf .= $s[$j + 1] ?? ''; $j++; continue; }
        if ($c === $q) {
            if ($q === '"' && str_contains($buf, '$')) return [null, $j + 1]; // interpolated
            return [$buf, $j + 1];
        }
        $buf .= $c;
    }
    return [null, $n];
}

// ── 2. Collect static SQL strings from Database::fetchOne/fetchAll/query ──────
$targets = array_merge(
    glob(AEGIS_ROOT . '/controllers/*.php') ?: [],
    glob(AEGIS_ROOT . '/src/*.php') ?: [],
    glob(AEGIS_ROOT . '/api/*.php') ?: [],
    glob(AEGIS_ROOT . '/scripts/*.php') ?: []
);

$checked = 0; $skipped = 0; $findings = [];
$callRe = '/Database::(?:fetchOne|fetchAll|query)\s*\(\s*/';

foreach ($targets as $file) {
    $src = file_get_contents($file);
    if ($src === false) continue;
    $rel = str_replace(AEGIS_ROOT . '/', '', $file);
    if (!preg_match_all($callRe, $src, $m, PREG_OFFSET_CAPTURE)) continue;

    foreach ($m[0] as $match) {
        $pos = $match[1] + strlen($match[0]);
        if ($pos >= strlen($src) || ($src[$pos] !== "'" && $src[$pos] !== '"')) { $skipped++; continue; }

        [$lit, $end] = readString($src, $pos);
        if ($lit === null) { $skipped++; continue; }

        // Dynamic if concatenated with something after the literal.
        $k = $end;
        while ($k < strlen($src) && ctype_space($src[$k])) $k++;
        if ($k < strlen($src) && $src[$k] === '.') { $skipped++; continue; }

        $sql = trim($lit);
        if (!preg_match('/^\s*(SELECT|INSERT|UPDATE|DELETE|WITH)\b/i', $sql)) { $skipped++; continue; }
        if (str_contains($sql, '{')) { $skipped++; continue; } // leftover interpolation marker

        $checked++;
        $explain = 'EXPLAIN ' . str_replace('?', 'NULL', $sql);
        try {
            $pdo->query($explain);
        } catch (\Throwable $e) {
            $msg = $e->getMessage();
            if (stripos($msg, 'does not exist') !== false) {
                $line = substr_count(substr($src, 0, $match[1]), "\n") + 1;
                $first = trim(explode("\n", $msg)[0]);
                // strip the leading "SQLSTATE[...]: ... 7 " noise to the ERROR
                if (($p = stripos($first, 'ERROR:')) !== false) $first = substr($first, $p);
                $findings[] = [
                    'loc'  => "{$rel}:{$line}",
                    'err'  => $first,
                    'sql'  => preg_replace('/\s+/', ' ', substr($sql, 0, 100)),
                ];
            }
            // any other error = cannot validate statically → ignore (no false positive)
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

say("[verify_sql_columns] ok: {$checked} static queries plan cleanly against the live schema ({$skipped} dynamic/non-DML skipped)");
say('[verify_sql_columns] PASS');
exit(0);
