<?php

declare(strict_types=1);

namespace App\Tests\Unit\Identity\Local;

use App\Identity\Local\LocalAccountService;
use App\Identity\Local\PasswordPolicy;
use PHPUnit\Framework\TestCase;

/**
 * Sign-in for an unknown username verifies the password against a dummy hash so it takes as
 * long as a real check. That only holds while the dummy hash has the same algorithm and cost
 * as the hashes PasswordPolicy creates. A PHP upgrade that changes the argon2id defaults, or a
 * build without argon2 (bcrypt fallback), would make unknown usernames answer measurably
 * faster and so reveal which usernames exist. Measured on 2026-12-12: unknown 152 ms vs wrong
 * password 157 ms (median of 40), a gap below run-to-run noise.
 */
final class UnknownUsernameTimingTest extends TestCase
{
    public function testDummyHashUsesTheCurrentAlgorithmAndCost(): void
    {
        $dummy = password_get_info(LocalAccountService::DUMMY_HASH);
        $real = password_get_info(PasswordPolicy::hash('a password that is only hashed here'));

        self::assertSame($real['algo'], $dummy['algo']);
        self::assertSame($real['options'], $dummy['options']);
        self::assertFalse(PasswordPolicy::needsRehash(LocalAccountService::DUMMY_HASH));
    }

    public function testDummyHashNeverMatchesAnEmptyOrCommonPassword(): void
    {
        foreach (['', 'password', 'correct horse battery staple'] as $candidate) {
            self::assertFalse(password_verify($candidate, LocalAccountService::DUMMY_HASH));
        }
    }
}
