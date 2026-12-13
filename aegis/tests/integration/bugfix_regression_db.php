<?php
declare(strict_types=1);

/**
 * Integration: regression guards for the Phase 28 bug-hunt fixes. Each asserts
 * that the exact INSERT/UPDATE column & value shapes the controllers now use are
 * valid against the live schema — i.e. the crashing statements can't silently
 * return. Runs in a transaction and rolls back.
 *
 *  BUG1 QuestionnaireController::submit — questionnaire_responses(assignment_id,
 *       submitted_by), questionnaire_answers(answer_text), assignment status.
 *  BUG2 AssetController — assets.tags / classification are NOT NULL; empty input
 *       must fall back to '[]' / 'internal', never null.
 *  BUG3 RiskController::update — residual_score / target_score persisted.
 *  BUG5 VendorController — vendor_assessments.status accepts 'cancelled'
 *       (previously the code offered 'overdue', which violates the CHECK).
 *  BUG6 AdminController custom-field CRUD — custom_field_definitions uses the
 *       'name' column (not 'field_key') and custom_field_values is keyed by
 *       'definition_id' (not 'field_id'); all three admin statements 500'd.
 *  BUG7 ExportController::fetchData('policies') — policies has published_at /
 *       category, not effective_date / document_type; the export query 500'd.
 *  BUG12 vendors.status — the create/edit form + VendorController $validStatuses
 *       offer 'terminated', but vendors_status_check rejected it (500 on save).
 *       Migration 040 widened the CHECK to include 'terminated'.
 *
 * Usage: php tests/integration/bugfix_regression_db.php   (requires DATABASE_URL)
 */
define('AEGIS_ROOT', dirname(__DIR__, 2));
foreach (getenv() ?: [] as $k => $v) { if (!isset($_ENV[$k])) $_ENV[$k] = $v; }

require_once AEGIS_ROOT . '/config/database.php';
require_once AEGIS_ROOT . '/src/Database.php';

function fail(string $m): never { fwrite(STDERR, "[bugfix_regression_db] FAIL: $m\n"); exit(1); }
function ok(string $m): void { echo "[bugfix_regression_db] ok: $m\n"; }

$pdo = Database::getInstance();
$pdo->exec("SET search_path TO aegis");
$pdo->beginTransaction();

try {
    // ── BUG2: asset with empty tags/classification uses NOT-NULL-safe defaults ──
    Database::insert('assets', [
        'name' => 'BR Asset', 'asset_type' => 'server', 'criticality' => 'medium',
        'classification' => 'internal', 'status' => 'active', 'tags' => '[]',
    ]);
    ok('BUG2: asset insert with tags=\'[]\' / classification=\'internal\' succeeds');

    // ── BUG5: vendor assessment accepts 'cancelled' (not the old 'overdue') ─────
    $vid = (int) Database::insert('vendors', ['name' => 'BR Vendor', 'status' => 'active']);
    Database::insert('vendor_assessments', ['vendor_id' => $vid, 'status' => 'cancelled']);
    ok('BUG5: vendor_assessments.status=\'cancelled\' satisfies the CHECK');

    // ── BUG1: questionnaire submit column shapes ───────────────────────────────
    $qid = (int) Database::insert('questionnaires', ['title' => 'BR Q']);
    $qqid = (int) Database::insert('questionnaire_questions', [
        'questionnaire_id' => $qid, 'question_text' => 'Q?', 'question_type' => 'boolean', 'weight' => 3,
    ]);
    $aid = (int) Database::insert('questionnaire_assignments', [
        'questionnaire_id' => $qid, 'assigned_to' => 1, 'status' => 'pending',
    ]);
    $rid = (int) Database::insert('questionnaire_responses', [
        'assignment_id' => $aid, 'submitted_by' => 1, 'total_score' => 0, 'max_score' => 0,
    ]);
    Database::insert('questionnaire_answers', [
        'response_id' => $rid, 'question_id' => $qqid, 'answer_text' => 'yes', 'score' => 3.0,
    ]);
    Database::query("UPDATE questionnaire_assignments SET status='submitted' WHERE id=?", [$aid]);
    ok('BUG1: questionnaire response/answer/assignment column shapes are valid');

    // ── BUG3: risk update persists residual_score / target_score ───────────────
    $kid = (int) Database::insert('risks', ['title' => 'BR Risk']);
    Database::query(
        "UPDATE risks SET residual_likelihood=4, residual_impact=4, residual_score=16,
                          target_likelihood=2, target_impact=2, target_score=4 WHERE id=?",
        [$kid]
    );
    $row = Database::fetchOne("SELECT residual_score, target_score FROM risks WHERE id=?", [$kid]);
    if ((int) $row['residual_score'] !== 16 || (int) $row['target_score'] !== 4) {
        fail("BUG3: residual/target score not persisted (got " . json_encode($row) . ")");
    }
    ok('BUG3: risk residual_score=16 / target_score=4 persisted');

    // ── BUG6: custom-field admin CRUD column shapes ────────────────────────────
    $cfid = (int) Database::insert('custom_field_definitions', [
        'entity_type' => 'risk', 'name' => 'br_ref_id', 'label' => 'BR Ref',
        'field_type' => 'text', 'options' => null, 'is_required' => false, 'sort_order' => 0,
    ]);
    $dup = Database::fetchOne(
        "SELECT id FROM custom_field_definitions WHERE entity_type = ? AND name = ?",
        ['risk', 'br_ref_id']
    );
    if (!$dup || (int) $dup['id'] !== $cfid) {
        fail('BUG6: duplicate-check SELECT on custom_field_definitions.name failed');
    }
    // delete value-count query is keyed by definition_id, not field_id
    Database::fetchOne("SELECT COUNT(*) as c FROM custom_field_values WHERE definition_id = ?", [$cfid]);
    ok('BUG6: custom_field_definitions.name + custom_field_values.definition_id shapes valid');

    // ── BUG7: policies data export query runs against the real columns ─────────
    Database::fetchAll(
        "SELECT p.title, p.version, p.status, p.published_at AS effective_date,
                p.next_review_date, p.review_frequency, p.category AS document_type,
                u.name as owner, p.created_at
         FROM policies p LEFT JOIN users u ON u.id = p.owner_id
         ORDER BY p.title"
    );
    ok('BUG7: ExportController policies query (published_at/category aliased) runs');

    // ── BUG12: vendors.status accepts 'terminated' (form + validation offer it) ─
    $tvid = (int) Database::insert('vendors', ['name' => 'BR Terminated', 'status' => 'terminated']);
    if ($tvid <= 0) {
        fail('BUG12: inserting a vendor with status=terminated did not return an id');
    }
    ok('BUG12: vendors.status=\'terminated\' satisfies the widened CHECK (migration 040)');

    $pdo->rollBack();
} catch (\Throwable $e) {
    $pdo->rollBack();
    fail($e->getMessage());
}

echo "[bugfix_regression_db] PASS\n";
