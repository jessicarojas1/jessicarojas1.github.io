<?php

declare(strict_types=1);

namespace App\Tests\Unit\Identity\Local;

use App\Identity\Local\MfaSecretBox;
use App\Identity\Local\MfaUnavailableException;
use PHPUnit\Framework\TestCase;

final class MfaSecretBoxTest extends TestCase
{
    private const OLD = 'old-key-material-at-least-32-characters-long';
    private const NEW = 'new-key-material-at-least-32-characters-long';
    private const USER = 'b0000000-0000-4000-8000-000000000001';

    public function testRoundTripsAndNeverStoresThePlaintext(): void
    {
        $box = new MfaSecretBox(self::NEW);
        $stored = $box->encrypt('secret-bytes-20-long', self::USER);
        self::assertStringStartsWith('v1.', $stored);
        self::assertStringNotContainsString('secret-bytes', $stored);
        self::assertNotSame($stored, $box->encrypt('secret-bytes-20-long', self::USER), 'random IV per encryption');
        self::assertSame('secret-bytes-20-long', $box->decrypt($stored, self::USER));
        self::assertFalse($box->isStale($stored));
    }

    public function testACiphertextIsBoundToItsAccount(): void
    {
        $box = new MfaSecretBox(self::NEW);
        $stored = $box->encrypt('secret', self::USER);
        $this->expectException(MfaUnavailableException::class);
        $box->decrypt($stored, 'b0000000-0000-4000-8000-000000000002');
    }

    public function testTamperingIsDetected(): void
    {
        $box = new MfaSecretBox(self::NEW);
        $stored = $box->encrypt('secret', self::USER);
        $raw = base64_decode(explode('.', $stored)[2], true);
        self::assertIsString($raw);
        $raw[\strlen($raw) - 1] = \chr(\ord($raw[\strlen($raw) - 1]) ^ 1);
        $this->expectException(MfaUnavailableException::class);
        $box->decrypt(implode('.', [...\array_slice(explode('.', $stored), 0, 2), base64_encode($raw)]), self::USER);
    }

    public function testRotationDecryptsWithThePreviousKeyAndFlagsStaleRows(): void
    {
        $stored = (new MfaSecretBox(self::OLD))->encrypt('secret', self::USER);
        $rotating = new MfaSecretBox(self::NEW, self::OLD);
        self::assertSame('secret', $rotating->decrypt($stored, self::USER));
        self::assertTrue($rotating->isStale($stored));
        self::assertFalse($rotating->isStale($rotating->encrypt('secret', self::USER)));

        $this->expectException(MfaUnavailableException::class);
        (new MfaSecretBox(self::NEW))->decrypt($stored, self::USER);
    }

    public function testMissingOrShortKeysFailClosed(): void
    {
        $missing = new MfaSecretBox(null);
        self::assertFalse($missing->isConfigured());
        self::assertFalse($missing->isMisconfigured());
        $short = new MfaSecretBox('too-short');
        self::assertFalse($short->isConfigured());
        self::assertTrue($short->isMisconfigured());
        $this->expectException(MfaUnavailableException::class);
        $short->encrypt('secret', self::USER);
    }
}
