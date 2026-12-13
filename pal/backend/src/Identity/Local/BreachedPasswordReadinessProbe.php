<?php

declare(strict_types=1);

namespace App\Identity\Local;

use App\Platform\Health\ReadinessProbe;

/**
 * Fails readiness when PAL_BREACHED_PASSWORDS_FILE is set but the file cannot be read or is not a
 * sorted SHA-1 list, so a broken mount or a wrong file is seen at deploy time instead of
 * silently passing every password.
 */
final class BreachedPasswordReadinessProbe implements ReadinessProbe
{
    public function __construct(private readonly BreachedPasswordCheck $check)
    {
    }

    public function name(): string
    {
        return 'breached_passwords';
    }

    public function isReady(): bool
    {
        return $this->check->isFileValid();
    }
}
