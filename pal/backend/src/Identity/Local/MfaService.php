<?php

declare(strict_types=1);

namespace App\Identity\Local;

use App\Audit\AuditActor;
use App\Audit\AuditEntry;
use App\Audit\AuditLogger;
use App\Identity\User\PalUser;
use App\Platform\Database\Row;
use App\Platform\Http\ApiProblem;
use Doctrine\DBAL\Connection;
use Symfony\Component\Clock\ClockInterface;
use Symfony\Component\DependencyInjection\Attribute\Autowire;
use Symfony\Component\RateLimiter\RateLimiterFactory;

/**
 * Authenticator-app MFA for local accounts (decision #33). Every local account must enrol:
 * until it does, its session may only enrol (MfaEnrolmentRequiredSubscriber). Once enrolled,
 * sign-in needs the password and then a current code or an unused recovery code.
 *
 * Recovery codes: 10 per enrolment, about 59 random bits each (12 characters from 31) (shown once, grouped as
 * xxxx-xxxx-xxxx), stored as SHA-256 (their entropy makes a slow hash unnecessary), each
 * usable once. Codes are compared after normalising case, spaces and dashes.
 */
final class MfaService
{
    public const RECOVERY_CODES = 10;
    private const RECOVERY_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789';

    public function __construct(
        private readonly Connection $connection,
        private readonly MfaSecretBox $box,
        private readonly AuditLogger $audit,
        private readonly ClockInterface $clock,
        #[Autowire(service: 'limiter.login_username')]
        private readonly RateLimiterFactory $usernameLimiter,
        private readonly LocalAccountService $accounts,
    ) {
    }

    public function isAvailable(): bool
    {
        return $this->box->isConfigured();
    }

    /**
     * @return array{enrolled: bool, confirmedAt: string|null, recoveryCodesLeft: int}
     */
    public function status(string $userId): array
    {
        $confirmed = $this->connection->fetchOne('SELECT confirmed_at FROM local_mfa WHERE user_id = ?', [$userId]);
        $left = $this->connection->fetchOne('SELECT count(*) FROM local_mfa_recovery_code WHERE user_id = ? AND used_at IS NULL', [$userId]);

        return [
            'enrolled' => \is_string($confirmed),
            'confirmedAt' => \is_string($confirmed) ? $confirmed : null,
            'recoveryCodesLeft' => Row::int(['n' => $left], 'n'),
        ];
    }

    /**
     * Starts (or restarts) enrolment: a new secret replaces any unconfirmed one. Refused once
     * enrolled; replacing an authenticator goes through remove() first.
     *
     * @return array{secret: string, uri: string}
     */
    public function beginEnrolment(PalUser $user, string $issuer): array
    {
        $this->assertLocal($user);
        $secret = Totp::newSecret();
        $this->connection->transactional(function () use ($user, $secret): void {
            $confirmed = $this->connection->fetchOne('SELECT confirmed_at FROM local_mfa WHERE user_id = ? FOR UPDATE', [$user->id]);
            if (\is_string($confirmed)) {
                throw new ApiProblem(409, 'mfa_already_enrolled', 'An authenticator app is already set up for this account.');
            }
            $this->connection->executeStatement(
                'INSERT INTO local_mfa (user_id, secret_ciphertext) VALUES (?, ?)
                 ON CONFLICT (user_id) DO UPDATE SET secret_ciphertext = EXCLUDED.secret_ciphertext, last_used_step = NULL, updated_at = now()',
                [$user->id, $this->box->encrypt($secret, $user->id)],
            );
        });

        return ['secret' => Totp::base32($secret), 'uri' => Totp::uri($secret, $issuer, (string) $user->username)];
    }

    /**
     * Confirms enrolment with a code from the app (proving it was set up correctly) and
     * returns the recovery codes, which are never shown again.
     *
     * @return list<string>
     */
    public function confirmEnrolment(PalUser $user, string $code): array
    {
        $this->assertLocal($user);

        $codes = $this->connection->transactional(function () use ($user, $code): ?array {
            $row = $this->connection->fetchAssociative('SELECT secret_ciphertext, confirmed_at FROM local_mfa WHERE user_id = ? FOR UPDATE', [$user->id]);
            if (false === $row || null !== $row['confirmed_at']) {
                throw new ApiProblem(409, 'mfa_enrolment_not_started', 'Start setting up an authenticator app first.');
            }
            $step = Totp::match($this->decrypt(Row::string($row, 'secret_ciphertext'), $user->id), self::digits($code), $this->clock->now()->getTimestamp(), null);
            if (null === $step) {
                return null;
            }
            $this->connection->executeStatement('UPDATE local_mfa SET confirmed_at = now(), last_used_step = ?, updated_at = now() WHERE user_id = ?', [$step, $user->id]);
            $codes = $this->replaceRecoveryCodes($user->id);
            $this->audit->record(new AuditEntry('USER_MFA_ENROLLED', $user->auditActor(), 'app_user', $user->id, ['method' => 'totp', 'recovery_codes' => self::RECOVERY_CODES]));

            return $codes;
        });
        if (null === $codes) {
            // Guessing your own new secret gains nothing, so this is audited and throttled but
            // does not count towards lockout (a mistyped code must not lock the user out).
            $this->connection->transactional(fn () => $this->audit->record(
                new AuditEntry('USER_MFA_CHECK_FAILED', $user->auditActor(), 'app_user', $user->id, ['step' => 'enrolment']),
            ));
            $this->throttle($user);
            throw ApiProblem::validation(['code' => 'That code is not correct. Check the time on your phone and enter the current 6-digit code.']);
        }

        return $codes;
    }

    /**
     * Checks a second factor for an enrolled account and consumes it: a TOTP code moves the
     * replay guard forward; a recovery code is marked used. Must run inside the caller's
     * transaction (sign-in records the outcome atomically).
     *
     * @return 'totp'|'recovery_code'|null
     */
    public function consume(string $userId, string $code): ?string
    {
        $row = $this->connection->fetchAssociative('SELECT secret_ciphertext, last_used_step FROM local_mfa WHERE user_id = ? AND confirmed_at IS NOT NULL FOR UPDATE', [$userId]);
        if (false === $row) {
            return null;
        }
        $stored = Row::string($row, 'secret_ciphertext');
        $digits = self::digits($code);
        if (1 === preg_match('/^\d{'.Totp::DIGITS.'}$/', $digits)) {
            $secret = $this->box->decrypt($stored, $userId);
            $step = Totp::match($secret, $digits, $this->clock->now()->getTimestamp(), null === $row['last_used_step'] ? null : Row::int($row, 'last_used_step'));
            if (null === $step) {
                return null;
            }
            // Re-encrypt under the current key while the plaintext is at hand (key rotation).
            $this->connection->executeStatement(
                'UPDATE local_mfa SET last_used_step = ?, secret_ciphertext = ?, updated_at = now() WHERE user_id = ?',
                [$step, $this->box->isStale($stored) ? $this->box->encrypt($secret, $userId) : $stored, $userId],
            );

            return 'totp';
        }
        $normalized = self::normalizeRecoveryCode($code);
        if (null === $normalized) {
            return null;
        }
        $used = $this->connection->executeStatement(
            'UPDATE local_mfa_recovery_code SET used_at = now() WHERE user_id = ? AND code_hash = ? AND used_at IS NULL',
            [$userId, hash('sha256', $normalized)],
        );

        return 1 === $used ? 'recovery_code' : null;
    }

    /**
     * New recovery codes (all old ones stop working); needs a current code or a recovery code.
     *
     * @return list<string>
     */
    public function regenerateRecoveryCodes(PalUser $user, string $code): array
    {
        $this->assertLocal($user);

        $this->assertNotLocked($user);
        $codes = $this->connection->transactional(function () use ($user, $code): ?array {
            if (null === $this->consumeSignedIn($user->id, $code)) {
                return null;
            }
            $codes = $this->replaceRecoveryCodes($user->id);
            $this->audit->record(new AuditEntry('USER_MFA_RECOVERY_CODES_REGENERATED', $user->auditActor(), 'app_user', $user->id, ['recovery_codes' => self::RECOVERY_CODES]));

            return $codes;
        });

        return $codes ?? $this->refuseFactor($user);
    }

    /** The user replaces their authenticator: proves a factor, then must enrol again. */
    public function removeOwn(PalUser $user, string $code): void
    {
        $this->assertLocal($user);
        $this->assertNotLocked($user);
        $removed = $this->connection->transactional(function () use ($user, $code): bool {
            if (null === $this->consumeSignedIn($user->id, $code)) {
                return false;
            }
            $this->delete($user->id);
            $this->audit->record(new AuditEntry('USER_MFA_REMOVED', $user->auditActor(), 'app_user', $user->id, ['by' => 'self']));

            return true;
        });
        if (!$removed) {
            $this->refuseFactor($user);
        }
    }

    /** An administrator resets someone's MFA (lost phone): they must enrol at next sign-in. */
    public function reset(AuditActor $admin, string $userId): void
    {
        $this->connection->transactional(function () use ($admin, $userId): void {
            $local = $this->connection->fetchOne('SELECT 1 FROM local_credential WHERE user_id = ?', [$userId]);
            if (false === $local) {
                throw new ApiProblem(409, 'not_local_account', 'This account signs in with single sign-on; its MFA is managed there.');
            }
            $had = $this->delete($userId);
            $this->audit->record(new AuditEntry('USER_MFA_RESET', $admin, 'app_user', $userId, ['was_enrolled' => $had]));
        });
    }

    /**
     * A wrong code in a signed-in session: audited in its own transaction (so the refusal
     * does not roll it back), throttled, then refused.
     */
    private function refuseFactor(PalUser $user): never
    {
        // Counts towards the account lockout like a wrong sign-in code: a stolen session cannot
        // keep guessing codes to plant new recovery codes or its own authenticator.
        $this->connection->transactional(function () use ($user): void {
            $this->audit->record(new AuditEntry('USER_MFA_CHECK_FAILED', $user->auditActor(), 'app_user', $user->id));
            $this->accounts->recordFailedAttempt($user->id, $user->auditActor());
        });
        $this->throttle($user);
        throw ApiProblem::validation(['code' => 'That code is not correct.']);
    }

    private function assertNotLocked(PalUser $user): void
    {
        if ($this->accounts->isLocked($user->id)) {
            throw new ApiProblem(423, 'account_locked', 'Too many wrong codes: this account is locked for a few minutes. Try again later.');
        }
    }

    /** consume() for a signed-in request: an undecryptable secret is a clean 503, not a 500. */
    private function consumeSignedIn(string $userId, string $code): ?string
    {
        try {
            return $this->consume($userId, $code);
        } catch (MfaUnavailableException) {
            throw new ApiProblem(503, 'mfa_unavailable', 'Multi-factor authentication is not available on this server. Contact your administrator.');
        }
    }

    private function decrypt(string $stored, string $userId): string
    {
        try {
            return $this->box->decrypt($stored, $userId);
        } catch (MfaUnavailableException) {
            throw new ApiProblem(503, 'mfa_unavailable', 'Multi-factor authentication is not available on this server. Contact your administrator.');
        }
    }

    /** Wrong codes in a signed-in session share the per-username sign-in budget. */
    private function throttle(PalUser $user): void
    {
        if (!$this->usernameLimiter->create((string) $user->username)->consume()->isAccepted()) {
            throw new ApiProblem(429, 'too_many_attempts', 'Too many attempts. Please wait and try again.');
        }
    }

    private function delete(string $userId): bool
    {
        $wasEnrolled = true === $this->connection->fetchOne('SELECT confirmed_at IS NOT NULL FROM local_mfa WHERE user_id = ? FOR UPDATE', [$userId]);
        $this->connection->executeStatement('DELETE FROM local_mfa_recovery_code WHERE user_id = ?', [$userId]);
        $this->connection->executeStatement('DELETE FROM local_mfa WHERE user_id = ?', [$userId]);

        return $wasEnrolled;
    }

    /** @return list<string> */
    private function replaceRecoveryCodes(string $userId): array
    {
        $this->connection->executeStatement('DELETE FROM local_mfa_recovery_code WHERE user_id = ?', [$userId]);
        $codes = [];
        while (\count($codes) < self::RECOVERY_CODES) {
            $raw = '';
            for ($i = 0; $i < 12; ++$i) {
                $raw .= self::RECOVERY_ALPHABET[random_int(0, \strlen(self::RECOVERY_ALPHABET) - 1)];
            }
            $codes[$raw] = implode('-', str_split($raw, 4));
        }
        foreach (array_keys($codes) as $raw) {
            $this->connection->executeStatement('INSERT INTO local_mfa_recovery_code (user_id, code_hash) VALUES (?, ?)', [$userId, hash('sha256', (string) $raw)]);
        }

        return array_values($codes);
    }

    private function assertLocal(PalUser $user): void
    {
        if (!$user->isLocal()) {
            throw new ApiProblem(409, 'not_local_account', 'This account signs in with single sign-on; its MFA is managed there.');
        }
        if (!$this->box->isConfigured()) {
            throw new ApiProblem(503, 'mfa_unavailable', 'Multi-factor authentication is not configured on this server. Contact your administrator.');
        }
    }

    /** Codes are often pasted with spaces ("123 456"). */
    private static function digits(string $code): string
    {
        return preg_replace('/\s+/', '', $code) ?? '';
    }

    public static function normalizeRecoveryCode(string $code): ?string
    {
        $clean = strtolower(preg_replace('/[\s-]+/', '', $code) ?? '');

        return 1 === preg_match('/^['.self::RECOVERY_ALPHABET.']{12}$/', $clean) ? $clean : null;
    }
}
