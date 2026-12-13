<?php

declare(strict_types=1);

namespace App\Identity\Local;

/**
 * The configured offline breached-password file cannot be read. A configuration error: the
 * password change is refused (fail closed) rather than silently skipping the check.
 */
final class BreachedPasswordCheckUnavailable extends \RuntimeException
{
}
