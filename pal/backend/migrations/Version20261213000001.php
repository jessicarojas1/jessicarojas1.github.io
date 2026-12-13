<?php

declare(strict_types=1);

namespace DoctrineMigrations;

use Doctrine\DBAL\Schema\Schema;
use Doctrine\Migrations\AbstractMigration;

/**
 * Retiring a document (decision #37, proposal §9 "ACTIVE → OBSOLETE"): who retired it, when and
 * why. The disposition column already exists; a check keeps an OBSOLETE document's record
 * complete. Existing rows are all ACTIVE, so the constraint validates immediately.
 *
 * Keep pal/database/schema.sql in sync with every migration.
 */
final class Version20261213000001 extends AbstractMigration
{
    public function getDescription(): string
    {
        return 'Document retirement record (obsoleted_at, obsoleted_by, obsolete_reason)';
    }

    public function up(Schema $schema): void
    {
        $this->addSql('ALTER TABLE document ADD COLUMN IF NOT EXISTS obsoleted_at timestamptz NULL');
        $this->addSql('ALTER TABLE document ADD COLUMN IF NOT EXISTS obsoleted_by uuid NULL REFERENCES app_user (id)');
        $this->addSql('ALTER TABLE document ADD COLUMN IF NOT EXISTS obsolete_reason text NULL');
        $this->addSql(<<<'SQL'
            DO $$ BEGIN
                ALTER TABLE document ADD CONSTRAINT ck_document_obsolete_record CHECK (
                    disposition <> 'OBSOLETE' OR (obsoleted_at IS NOT NULL AND obsoleted_by IS NOT NULL AND obsolete_reason IS NOT NULL)
                );
            EXCEPTION WHEN duplicate_object THEN NULL;
            END $$
            SQL);
    }

    public function down(Schema $schema): void
    {
        $this->addSql('ALTER TABLE document DROP CONSTRAINT IF EXISTS ck_document_obsolete_record');
        $this->addSql('ALTER TABLE document DROP COLUMN IF EXISTS obsolete_reason');
        $this->addSql('ALTER TABLE document DROP COLUMN IF EXISTS obsoleted_by');
        $this->addSql('ALTER TABLE document DROP COLUMN IF EXISTS obsoleted_at');
    }
}
