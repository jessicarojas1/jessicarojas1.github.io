<?php

declare(strict_types=1);

namespace App\Tests\Support;

use Doctrine\DBAL\Connection;

/**
 * Empties all application tables between tests. The audit table's TRUNCATE guard is
 * lifted only for the duration of the reset (the test role owns the tables).
 */
trait DatabaseReset
{
    protected static function resetTables(Connection $connection): void
    {
        $connection->executeStatement('ALTER TABLE audit_event DISABLE TRIGGER trg_audit_event_no_truncate');
        $connection->executeStatement('ALTER TABLE document_template_version DISABLE TRIGGER trg_template_version_no_truncate');
        $connection->executeStatement('ALTER TABLE template_version_image DISABLE TRIGGER trg_template_version_image_no_truncate');
        $connection->executeStatement('ALTER TABLE document_review DISABLE TRIGGER trg_document_review_no_truncate');
        try {
            $connection->executeStatement('ALTER TABLE revision DISABLE TRIGGER trg_revision_immutable');
            $connection->executeStatement('ALTER TABLE revision_file DISABLE TRIGGER trg_revision_file_draft_only');
            $connection->executeStatement('TRUNCATE audit_event, local_credential, user_role, role_change_request, document_review, template_version_image, revision_image, document_template_version, document_template, revision_editing, publication, approval_decision, workflow_task, workflow_instance, revision_file, revision, document_grant, document, upload, stored_file, numbering_counter, org_unit, global_role_mapping, group_membership, directory_group, app_user, sessions, messenger_messages RESTART IDENTITY CASCADE');
            $connection->executeStatement("DELETE FROM org_setting WHERE key <> 'default_timezone'");
        } finally {
            $connection->executeStatement('ALTER TABLE audit_event ENABLE TRIGGER trg_audit_event_no_truncate');
            $connection->executeStatement('ALTER TABLE document_template_version ENABLE TRIGGER trg_template_version_no_truncate');
            $connection->executeStatement('ALTER TABLE template_version_image ENABLE TRIGGER trg_template_version_image_no_truncate');
            $connection->executeStatement('ALTER TABLE document_review ENABLE TRIGGER trg_document_review_no_truncate');
            $connection->executeStatement('ALTER TABLE revision ENABLE TRIGGER trg_revision_immutable');
            $connection->executeStatement('ALTER TABLE revision_file ENABLE TRIGGER trg_revision_file_draft_only');
        }
        self::clearBlobStorage();
    }

    /**
     * Removes stored blobs so the content-addressed store stays consistent with the freshly
     * truncated stored_file table. Blobs are write-once: a blob left on disk by an earlier run
     * makes put() skip, and a later run then reads stale bytes under a reused SHA — which
     * surfaces as spurious approval-integrity failures (a stored file no longer matching the
     * approved content). Clearing per reset keeps each test isolated.
     */
    private static function clearBlobStorage(): void
    {
        $root = \App\Storage\BlobDirectory::resolve((string) ($_ENV['PAL_BLOB_DIR'] ?? $_SERVER['PAL_BLOB_DIR'] ?? ''), \dirname(__DIR__, 2));
        $sha = '' === trim($root) ? '' : rtrim($root, '/').'/sha256';
        if ('' === $sha || !is_dir($sha)) {
            return;
        }
        $items = new \RecursiveIteratorIterator(
            new \RecursiveDirectoryIterator($sha, \FilesystemIterator::SKIP_DOTS),
            \RecursiveIteratorIterator::CHILD_FIRST,
        );
        foreach ($items as $item) {
            if ($item->isDir()) {
                @rmdir($item->getPathname());
            } else {
                @chmod($item->getPathname(), 0o600);
                @unlink($item->getPathname());
            }
        }
        @rmdir($sha);
    }

    /**
     * @return string the new user ID
     */
    protected static function createUser(Connection $connection, string $objectId, string $name = 'Test User', bool $active = true): string
    {
        return (string) $connection->fetchOne(
            "INSERT INTO app_user (idp_tenant_id, idp_object_id, display_name, is_active, source) VALUES (?, ?, ?, ?, 'LOGIN') RETURNING id",
            [FakeEntraId::TENANT, $objectId, $name, $active ? 'true' : 'false'],
        );
    }

    protected static function grantRole(Connection $connection, string $userId, string $role): void
    {
        $groupId = (string) $connection->fetchOne(
            "INSERT INTO directory_group (idp_tenant_id, idp_object_id, display_name) VALUES (?, gen_random_uuid(), ?) RETURNING id",
            [FakeEntraId::TENANT, 'Group for '.$role],
        );
        $connection->executeStatement('INSERT INTO group_membership (group_id, user_id) VALUES (?, ?)', [$groupId, $userId]);
        $connection->executeStatement('INSERT INTO global_role_mapping (role, group_id) VALUES (?, ?)', [$role, $groupId]);
    }
    /** Fixed test-only TOTP secret used by enrolMfa() and totpNow(). */
    protected const TEST_TOTP_SECRET = "12345678901234567890";

    /**
     * Gives a local account a confirmed authenticator app (decision #33: every local account
     * must have one before it can use PAL). Uses the real secret box, so sign-in works end to end.
     */
    protected static function enrolMfa(Connection $connection, string $userId): void
    {
        $box = static::getContainer()->get(\App\Identity\Local\MfaSecretBox::class);
        $connection->executeStatement(
            "INSERT INTO local_mfa (user_id, secret_ciphertext, confirmed_at) VALUES (?, ?, now())
             ON CONFLICT (user_id) DO UPDATE SET secret_ciphertext = EXCLUDED.secret_ciphertext, confirmed_at = now(), last_used_step = NULL",
            [$userId, $box->encrypt(self::TEST_TOTP_SECRET, $userId)],
        );
    }

    /**
     * A current code for TEST_TOTP_SECRET. Clears the replay guard first, so a test can sign the
     * same account in more than once within one 30-second step.
     */
    protected static function totpNow(Connection $connection, string $userId): string
    {
        $connection->executeStatement("UPDATE local_mfa SET last_used_step = NULL WHERE user_id = ?", [$userId]);

        return \App\Identity\Local\Totp::code(self::TEST_TOTP_SECRET, \App\Identity\Local\Totp::step(time()));
    }
}
