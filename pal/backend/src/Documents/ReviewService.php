<?php

declare(strict_types=1);

namespace App\Documents;

use App\Audit\AuditEntry;
use App\Audit\AuditLogger;
use App\Identity\Authorization\Permission;
use App\Identity\User\PalUser;
use App\Platform\Database\Row;
use App\Platform\Http\ApiProblem;
use Doctrine\DBAL\Connection;

/**
 * Periodic review (decision #32). A published document whose type has a review interval is
 * due for review that many months after the later of: when its current version took effect,
 * and the last time an owner or author confirmed that version is still correct. Releasing a
 * new revision restarts the clock by itself.
 */
final class ReviewService
{
    /** Documents due within this many days are listed as "due soon". */
    public const SOON_DAYS = 30;

    /** SQL for the next-review instant of a current publication p of document d, type dt. */
    private const DUE_SQL = <<<'SQL'
        GREATEST(lower(p.effective_period), COALESCE((SELECT max(rv.reviewed_at) FROM document_review rv
                 WHERE rv.document_id = d.id AND rv.revision_id = p.revision_id), lower(p.effective_period)))
        + make_interval(months => dt.review_interval_months)
        SQL;

    public function __construct(
        private readonly Connection $connection,
        private readonly DocumentAccess $access,
        private readonly AuditLogger $audit,
    ) {
    }

    /**
     * Review status of one document's current version, or null when none is published or its
     * type has no review interval.
     *
     * @return array{intervalMonths: int, lastReviewedAt: string|null, dueAt: string, overdue: bool, dueSoon: bool}|null
     */
    public function status(string $documentId): ?array
    {
        $row = $this->connection->fetchAssociative(
            'SELECT dt.review_interval_months, '.self::DUE_SQL.' AS due_at,
                    ('.self::DUE_SQL.') < now() AS overdue,
                    ('.self::DUE_SQL.") < now() + make_interval(days => :soon) AS due_soon,
                    (SELECT max(rv.reviewed_at) FROM document_review rv WHERE rv.document_id = d.id AND rv.revision_id = p.revision_id) AS last_reviewed_at
             FROM document d
             JOIN document_type dt ON dt.id = d.document_type_id
             JOIN publication p ON p.document_id = d.id AND p.status = 'RELEASED' AND p.visible_period @> now()
             WHERE d.id = :doc AND dt.review_interval_months IS NOT NULL",
            ['doc' => $documentId, 'soon' => self::SOON_DAYS],
        );
        if (false === $row) {
            return null;
        }

        return [
            'intervalMonths' => Row::int($row, 'review_interval_months'),
            'lastReviewedAt' => Row::nullableString($row, 'last_reviewed_at'),
            'dueAt' => Row::string($row, 'due_at'),
            'overdue' => Row::bool($row, 'overdue'),
            'dueSoon' => Row::bool($row, 'due_soon'),
        ];
    }

    /**
     * Confirms that the version in force is still correct. Owners and authors only, for an
     * active document with a current version.
     *
     * @return array{intervalMonths: int, lastReviewedAt: string|null, dueAt: string, overdue: bool, dueSoon: bool}
     */
    public function confirm(PalUser $user, string $documentId, ?string $note): array
    {
        $note = null === $note ? '' : trim((string) preg_replace('/[\x00-\x08\x0B\x0C\x0E-\x1F\x7F]/u', '', $note));
        if (mb_strlen($note) > 1000) {
            throw ApiProblem::validation(['note' => 'Keep the note under 1,000 characters.']);
        }

        return $this->connection->transactional(function () use ($user, $documentId, $note): array {
            $document = Ids::isUuid($documentId)
                ? $this->connection->fetchAssociative('SELECT * FROM document WHERE id = ? FOR UPDATE', [$documentId])
                : false;
            if (false === $document || !$this->access->isOwnerOrAuthor($user, $document)) {
                throw new ApiProblem(404, 'not_found', 'Document not found.');
            }
            if ('ACTIVE' !== $document['disposition']) {
                throw new ApiProblem(409, 'document_not_active', 'This document is no longer active.');
            }
            $current = $this->connection->fetchAssociative(<<<'SQL'
                SELECT r.id, r.major, r.minor FROM publication p JOIN revision r ON r.id = p.revision_id
                WHERE p.document_id = ? AND p.status = 'RELEASED' AND p.visible_period @> now()
                SQL, [$documentId]);
            if (false === $current) {
                throw new ApiProblem(409, 'not_published', 'Only a published document can be reviewed.');
            }
            $id = Row::scalarString($this->connection->fetchOne(
                'INSERT INTO document_review (document_id, revision_id, reviewed_by, note) VALUES (?, ?, ?, ?) RETURNING id',
                [$documentId, Row::string($current, 'id'), $user->id, '' === $note ? null : $note],
            ));
            $this->audit->record(new AuditEntry('DOCUMENT_REVIEWED', $user->auditActor(), 'document', $documentId, [
                'review_id' => $id, 'revision_id' => Row::string($current, 'id'),
                'label' => Row::int($current, 'major').'.'.Row::int($current, 'minor'), 'outcome' => 'NO_CHANGE',
            ], '' === $note ? null : $note));

            $status = $this->status($documentId);
            if (null === $status) {
                throw new ApiProblem(409, 'no_review_interval', 'This document type has no review interval.');
            }

            return $status;
        });
    }

    /**
     * Documents due for review within SOON_DAYS or overdue: the user's own (owner or author),
     * or every document for holders of document.read_all. Oldest due first.
     *
     * @return list<array<string, mixed>>
     */
    public function dueList(PalUser $user): array
    {
        $all = DocumentAccess::can($user, Permission::DOCUMENT_READ_ALL);
        $mine = <<<'SQL'
            (d.owner_user_id = :user OR EXISTS (
                SELECT 1 FROM document_grant g WHERE g.document_id = d.id AND g.role = 'AUTHOR' AND g.valid_to IS NULL
                  AND (g.user_id = :user OR g.group_id IN (SELECT gm.group_id FROM group_membership gm WHERE gm.user_id = :user AND gm.valid_to IS NULL))))
            SQL;
        $rows = $this->connection->fetchAllAssociative(
            'SELECT * FROM (
                SELECT d.id, d.document_number, r.title, r.major, r.minor, dt.name AS type_name, o.display_name AS owner_name,
                       '.self::DUE_SQL.' AS due_at
                FROM document d
                JOIN document_type dt ON dt.id = d.document_type_id
                JOIN publication p ON p.document_id = d.id AND p.status = \'RELEASED\' AND p.visible_period @> now()
                JOIN revision r ON r.id = p.revision_id
                JOIN app_user o ON o.id = d.owner_user_id
                WHERE d.disposition = \'ACTIVE\' AND dt.review_interval_months IS NOT NULL'.($all ? '' : ' AND '.$mine).'
             ) due
             WHERE due.due_at < now() + make_interval(days => :soon)
             ORDER BY due.due_at, due.document_number
             LIMIT 200',
            ['user' => $user->id, 'soon' => self::SOON_DAYS],
        );

        return array_map(fn (array $r): array => [
            'id' => Row::string($r, 'id'),
            'documentNumber' => Row::string($r, 'document_number'),
            'title' => Row::string($r, 'title'),
            'revision' => Row::int($r, 'major').'.'.Row::int($r, 'minor'),
            'type' => Row::string($r, 'type_name'),
            'owner' => Row::string($r, 'owner_name'),
            'dueAt' => Row::string($r, 'due_at'),
            'overdue' => strtotime(Row::string($r, 'due_at')) < time(),
        ], $rows);
    }
}
