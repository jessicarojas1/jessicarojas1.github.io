<?php

declare(strict_types=1);

namespace App\Identity\Local;

/**
 * MFA cannot be used: PAL_MFA_ENCRYPTION_KEY is missing or too short, or a stored secret was
 * encrypted under a key that is no longer configured. Local sign-in fails closed.
 */
final class MfaUnavailableException extends \RuntimeException
{
    public function __construct()
    {
        parent::__construct('Multi-factor authentication is not available: check PAL_MFA_ENCRYPTION_KEY.');
    }
}
