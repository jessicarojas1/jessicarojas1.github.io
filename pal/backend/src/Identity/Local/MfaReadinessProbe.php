<?php

declare(strict_types=1);

namespace App\Identity\Local;

use App\Platform\Health\ReadinessProbe;
use Doctrine\DBAL\Connection;

/**
 * Fails readiness when MFA cannot work but is needed: PAL_MFA_ENCRYPTION_KEY is set but too
 * short, or it is missing while local accounts exist (they all must use MFA, decision #33).
 * An Entra-only installation without local accounts needs no key.
 */
final class MfaReadinessProbe implements ReadinessProbe
{
    public function __construct(
        private readonly MfaSecretBox $box,
        private readonly Connection $connection,
    ) {
    }

    public function name(): string
    {
        return 'mfa_key';
    }

    public function isReady(): bool
    {
        if ($this->box->isMisconfigured()) {
            return false;
        }

        return $this->box->isConfigured() || false === $this->connection->fetchOne('SELECT 1 FROM local_credential LIMIT 1');
    }
}
