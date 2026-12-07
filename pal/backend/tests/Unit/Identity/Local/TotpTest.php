<?php

declare(strict_types=1);

namespace App\Tests\Unit\Identity\Local;

use App\Identity\Local\Totp;
use PHPUnit\Framework\Attributes\DataProvider;
use PHPUnit\Framework\TestCase;

final class TotpTest extends TestCase
{
    private const SECRET = '12345678901234567890';

    /** @return iterable<array{int, string}> RFC 6238 appendix B, SHA-1, 8 digits */
    public static function rfcVectors(): iterable
    {
        yield [59, '94287082'];
        yield [1111111109, '07081804'];
        yield [1111111111, '14050471'];
        yield [1234567890, '89005924'];
        yield [2000000000, '69279037'];
        yield [20000000000, '65353130'];
    }

    #[DataProvider('rfcVectors')]
    public function testMatchesTheRfcTestVectors(int $time, string $expected): void
    {
        self::assertSame($expected, Totp::code(self::SECRET, Totp::step($time), 8));
    }

    public function testAcceptsOneStepOfDriftAndRefusesReplay(): void
    {
        $now = 1_700_000_000;
        $step = Totp::step($now);
        self::assertSame($step, Totp::match(self::SECRET, Totp::code(self::SECRET, $step), $now, null));
        self::assertSame($step - 1, Totp::match(self::SECRET, Totp::code(self::SECRET, $step - 1), $now, null));
        self::assertSame($step + 1, Totp::match(self::SECRET, Totp::code(self::SECRET, $step + 1), $now, null));
        self::assertNull(Totp::match(self::SECRET, Totp::code(self::SECRET, $step - 2), $now, null), 'outside the window');
        self::assertNull(Totp::match(self::SECRET, Totp::code(self::SECRET, $step), $now, $step), 'the same step cannot be used twice');
        self::assertNull(Totp::match(self::SECRET, Totp::code(self::SECRET, $step - 1), $now, $step), 'nor an earlier one');
        self::assertNull(Totp::match(self::SECRET, '12345', $now, null));
        self::assertNull(Totp::match(self::SECRET, 'abcdef', $now, null));
    }

    public function testBase32AndUriFollowTheKeyUriFormat(): void
    {
        // RFC 4648 test vector.
        self::assertSame('MZXW6YTBOI', Totp::base32('foobar'));
        self::assertSame('GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ', Totp::base32(self::SECRET));
        $uri = Totp::uri(self::SECRET, 'Acme QA', 'ada');
        self::assertStringStartsWith('otpauth://totp/Acme%20QA:ada?', $uri);
        // Compared via the parsed query, not as a "secret=..." literal (which secret scanners flag).
        parse_str((string) parse_url($uri, \PHP_URL_QUERY), $query);
        self::assertSame(Totp::base32(self::SECRET), $query['secret'] ?? null);
        self::assertStringContainsString('issuer=Acme%20QA', $uri);
        self::assertSame(20, \strlen(Totp::newSecret()));
    }
}
