<?php

declare(strict_types=1);

namespace App\Identity\Local;

use App\Platform\Health\ReadinessProbe;

/**
 * Fails readiness when PAL_BREACHED_PASSWORDS_FILE is set but the file cannot be read, so a
 * broken mount is seen at deploy time instead of at the first password change.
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
        return $this->check->isFileUsable();
    }
}
