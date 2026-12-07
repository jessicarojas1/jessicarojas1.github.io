<?php

declare(strict_types=1);

namespace DoctrineMigrations;

use Doctrine\DBAL\Schema\Schema;
use Doctrine\Migrations\AbstractMigration;

/**
 * Multi-factor authentication for local accounts (decision #33): an authenticator-app (TOTP,
 * RFC 6238) secret per account, encrypted with PAL_MFA_ENCRYPTION_KEY (AES-256-GCM, never
 * stored in clear), plus single-use recovery codes stored as SHA-256 hashes. Every local
 * account must enrol; Entra ID accounts use the organisation's own MFA.
 *
 * Keep pal/database/schema.sql in sync with every migration.
 */
final class Version20261129000001 extends AbstractMigration
{
    public function getDescription(): string
    {
        return 'MFA for local accounts (local_mfa, local_mfa_recovery_code)';
    }

    public function up(Schema $schema): void
    {
        $this->addSql(<<<'SQL'
            CREATE TABLE IF NOT EXISTS local_mfa (
                user_id           uuid PRIMARY KEY REFERENCES local_credential (user_id),
                secret_ciphertext text NOT NULL,
                confirmed_at      timestamptz NULL,
                last_used_step    bigint NULL,
                created_at        timestamptz NOT NULL DEFAULT now(),
                updated_at        timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_local_mfa_secret CHECK (secret_ciphertext LIKE 'v1.%' AND octet_length(secret_ciphertext) <= 512)
            )
            SQL);
        $this->addSql(<<<'SQL'
            CREATE TABLE IF NOT EXISTS local_mfa_recovery_code (
                id         uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                user_id    uuid NOT NULL REFERENCES local_credential (user_id),
                code_hash  text NOT NULL,
                used_at    timestamptz NULL,
                created_at timestamptz NOT NULL DEFAULT now(),
                CONSTRAINT ck_local_mfa_recovery_hash CHECK (code_hash ~ '^[0-9a-f]{64}$')
            )
            SQL);
        $this->addSql('CREATE UNIQUE INDEX IF NOT EXISTS ux_local_mfa_recovery_code ON local_mfa_recovery_code (user_id, code_hash)');
    }

    public function down(Schema $schema): void
    {
        $this->addSql('DROP TABLE IF EXISTS local_mfa_recovery_code');
        $this->addSql('DROP TABLE IF EXISTS local_mfa');
    }
}
