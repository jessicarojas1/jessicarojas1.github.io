<?php

declare(strict_types=1);

namespace App\Identity\Local;

/**
 * Time-based one-time passwords (RFC 6238 over RFC 4226 HOTP): HMAC-SHA1, 6 digits, 30-second
 * steps, the parameters every authenticator app supports. Implemented here rather than with a
 * library because it is a few lines over hash_hmac() and is pinned to the RFC test vectors
 * (TotpTest). Secrets are 160 random bits, shown to the user once in Base32 (RFC 4648).
 */
final class Totp
{
    public const DIGITS = 6;
    public const PERIOD = 30;
    /** Codes from one step before or after are accepted (clock drift of up to ±30 s). */
    public const WINDOW = 1;
    private const BASE32 = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';

    /** @return string 20 random bytes */
    public static function newSecret(): string
    {
        return random_bytes(20);
    }

    public static function step(int $unixTime): int
    {
        return intdiv($unixTime, self::PERIOD);
    }

    public static function code(string $secret, int $step, int $digits = self::DIGITS, string $algorithm = 'sha1'): string
    {
        $hash = hash_hmac($algorithm, pack('J', $step), $secret, true);
        $offset = \ord($hash[\strlen($hash) - 1]) & 0x0F;
        $binary = ((\ord($hash[$offset]) & 0x7F) << 24)
            | (\ord($hash[$offset + 1]) << 16)
            | (\ord($hash[$offset + 2]) << 8)
            | \ord($hash[$offset + 3]);

        return str_pad((string) ($binary % (10 ** $digits)), $digits, '0', \STR_PAD_LEFT);
    }

    /**
     * Returns the step the code belongs to, or null. A step at or before $lastUsedStep is
     * refused, so an observed code cannot be replayed, even within its own 30 seconds.
     */
    public static function match(string $secret, string $code, int $unixTime, ?int $lastUsedStep): ?int
    {
        if (1 !== preg_match('/^\d{'.self::DIGITS.'}$/', $code)) {
            return null;
        }
        $now = self::step($unixTime);
        $found = null;
        // Every candidate is compared (constant work), and in constant time.
        for ($step = $now - self::WINDOW; $step <= $now + self::WINDOW; ++$step) {
            if (hash_equals(self::code($secret, $step), $code) && (null === $lastUsedStep || $step > $lastUsedStep)) {
                $found ??= $step;
            }
        }

        return $found;
    }

    public static function base32(string $bytes): string
    {
        $bits = '';
        foreach (str_split($bytes) as $char) {
            $bits .= str_pad(decbin(\ord($char)), 8, '0', \STR_PAD_LEFT);
        }
        $out = '';
        foreach (str_split($bits, 5) as $chunk) {
            $out .= self::BASE32[(int) bindec(str_pad($chunk, 5, '0'))];
        }

        return $out;
    }

    /** otpauth:// URI for the QR code (Key Uri Format understood by authenticator apps). */
    public static function uri(string $secret, string $issuer, string $account): string
    {
        $label = rawurlencode($issuer).':'.rawurlencode($account);

        return 'otpauth://totp/'.$label.'?'.http_build_query([
            'secret' => self::base32($secret),
            'issuer' => $issuer,
            'algorithm' => 'SHA1',
            'digits' => self::DIGITS,
            'period' => self::PERIOD,
        ], '', '&', \PHP_QUERY_RFC3986);
    }
}
