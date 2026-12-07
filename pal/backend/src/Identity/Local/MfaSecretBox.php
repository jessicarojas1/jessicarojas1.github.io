<?php

declare(strict_types=1);

namespace App\Identity\Local;

use Symfony\Component\DependencyInjection\Attribute\Autowire;

/**
 * Encrypts TOTP secrets at rest with AES-256-GCM (FIPS-approved) under a key derived by
 * HKDF-SHA256 from PAL_MFA_ENCRYPTION_KEY, which lives outside the database (environment,
 * Secrets Manager, Key Vault), so a database backup alone does not reveal any secret.
 *
 * Format: "v1.<kid>.<base64(iv | tag | ciphertext)>". The key ID (first 8 hex characters of
 * SHA-256 of the derived key) lets PAL_MFA_ENCRYPTION_KEY_PREVIOUS decrypt older rows during
 * a rotation (pal:mfa:reencrypt). The account's user ID is bound as associated data, so a
 * ciphertext copied onto another account does not decrypt.
 */
final class MfaSecretBox
{
    public const MIN_KEY_LENGTH = 32;
    private const CIPHER = 'aes-256-gcm';

    /** @var array<string, string> kid => key; the first entry is the current key */
    private array $keys = [];
    private int $configuredLength;

    public function __construct(
        #[Autowire('%env(default::PAL_MFA_ENCRYPTION_KEY)%')]
        ?string $key,
        #[Autowire('%env(default::PAL_MFA_ENCRYPTION_KEY_PREVIOUS)%')]
        ?string $previousKey = null,
    ) {
        foreach ([$key, $previousKey] as $material) {
            $material = trim((string) $material);
            if (\strlen($material) >= self::MIN_KEY_LENGTH) {
                $derived = hash_hkdf('sha256', $material, 32, 'pal-mfa-secret-v1');
                $this->keys[substr(hash('sha256', $derived), 0, 8)] ??= $derived;
            }
        }
        $this->configuredLength = \strlen(trim((string) $key));
    }

    /** True when a usable current key is configured. */
    public function isConfigured(): bool
    {
        return $this->configuredLength >= self::MIN_KEY_LENGTH;
    }

    /** True when a key is set but too short to be used (a configuration mistake). */
    public function isMisconfigured(): bool
    {
        return $this->configuredLength > 0 && $this->configuredLength < self::MIN_KEY_LENGTH;
    }

    public function encrypt(string $secret, string $userId): string
    {
        if (!$this->isConfigured()) {
            throw new MfaUnavailableException();
        }
        $kid = (string) array_key_first($this->keys);
        $iv = random_bytes(12);
        $tag = '';
        $ciphertext = openssl_encrypt($secret, self::CIPHER, $this->keys[$kid], \OPENSSL_RAW_DATA, $iv, $tag, self::aad($userId), 16);
        if (false === $ciphertext) {
            throw new \RuntimeException('MFA secret encryption failed.');
        }

        return 'v1.'.$kid.'.'.base64_encode($iv.$tag.$ciphertext);
    }

    public function decrypt(string $stored, string $userId): string
    {
        $parts = explode('.', $stored, 3);
        if (3 !== \count($parts) || 'v1' !== $parts[0] || !isset($this->keys[$parts[1]])) {
            throw new MfaUnavailableException();
        }
        $raw = base64_decode($parts[2], true);
        if (false === $raw || \strlen($raw) < 29) {
            throw new MfaUnavailableException();
        }
        $plain = openssl_decrypt(substr($raw, 28), self::CIPHER, $this->keys[$parts[1]], \OPENSSL_RAW_DATA, substr($raw, 0, 12), substr($raw, 12, 16), self::aad($userId));
        if (false === $plain) {
            throw new MfaUnavailableException();
        }

        return $plain;
    }

    /** True when the row is encrypted under an older key and should be re-encrypted. */
    public function isStale(string $stored): bool
    {
        return !str_starts_with($stored, 'v1.'.array_key_first($this->keys).'.');
    }

    private static function aad(string $userId): string
    {
        return 'pal-mfa:v1:'.$userId;
    }
}
