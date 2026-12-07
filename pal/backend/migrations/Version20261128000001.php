<?php

declare(strict_types=1);

namespace DoctrineMigrations;

use Doctrine\DBAL\Schema\Schema;
use Doctrine\Migrations\AbstractMigration;

/**
 * Periodic review (decision #32): an owner or author confirms that the version in force is
 * still correct without changing it. Together with each document type's
 * review_interval_months this gives every published document a next-review date. Records are
 * evidence for auditors, so they are write-once.
 *
 * Keep pal/database/schema.sql in sync with every migration.
 */
final class Version20261128000001 extends AbstractMigration
{
    public function getDescription(): string
    {
        return 'Periodic review records (document_review)';
    }

    public function up(Schema $schema): void
    {
        $this->addSql(<<<'SQL'
            CREATE TABLE IF NOT EXISTS document_review (
                id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                document_id uuid NOT NULL REFERENCES document (id),
                revision_id uuid NOT NULL REFERENCES revision (id),
                reviewed_by uuid NOT NULL REFERENCES app_user (id),
                reviewed_at timestamptz NOT NULL DEFAULT now(),
                note        text NULL,
                CONSTRAINT ck_document_review_note CHECK (note IS NULL OR char_length(note) <= 1000)
            )
            SQL);
        $this->addSql('CREATE INDEX IF NOT EXISTS ix_document_review_document ON document_review (document_id, reviewed_at DESC)');
        $this->addSql(<<<'SQL'
            CREATE OR REPLACE FUNCTION pal_document_review_immutable() RETURNS trigger
            LANGUAGE plpgsql AS $$
            BEGIN
                RAISE EXCEPTION 'review records are immutable' USING ERRCODE = 'insufficient_privilege';
            END
            $$
            SQL);
        $this->addSql('CREATE TRIGGER trg_document_review_immutable BEFORE UPDATE OR DELETE ON document_review FOR EACH ROW EXECUTE FUNCTION pal_document_review_immutable()');
        $this->addSql('CREATE TRIGGER trg_document_review_no_truncate BEFORE TRUNCATE ON document_review FOR EACH STATEMENT EXECUTE FUNCTION pal_document_review_immutable()');
    }

    public function down(Schema $schema): void
    {
        $this->addSql('DROP TABLE IF EXISTS document_review');
        $this->addSql('DROP FUNCTION IF EXISTS pal_document_review_immutable()');
    }
}
