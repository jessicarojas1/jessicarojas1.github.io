<?php

declare(strict_types=1);

namespace App\Tests\Functional;

use App\Audit\AuditActor;
use App\Identity\Authorization\GlobalRole;
use App\Identity\Local\LocalAccountService;
use App\Identity\Local\MfaSecretBox;
use App\Identity\Local\PasswordPolicy;
use App\Identity\Local\Totp;
use App\Identity\Security\PalUserProvider;
use App\Tests\Support\DatabaseReset;
use Doctrine\DBAL\Connection;
use Symfony\Bundle\FrameworkBundle\Console\Application;
use Symfony\Bundle\FrameworkBundle\KernelBrowser;
use Symfony\Bundle\FrameworkBundle\Test\WebTestCase;
use Symfony\Component\Console\Tester\CommandTester;

/**
 * Authenticator-app MFA for local accounts (decision #33), end to end.
 */
final class MfaTest extends WebTestCase
{
    use DatabaseReset;

    private const PASSWORD = 'correct horse battery staple';

    private KernelBrowser $client;
    private Connection $db;

    protected function setUp(): void
    {
        $this->client = self::createClient();
        $this->db = self::getContainer()->get(Connection::class);
        self::resetTables($this->db);
    }

    /** @param list<GlobalRole> $roles */
    private function account(string $username, array $roles = [], bool $mfa = true): string
    {
        $created = self::getContainer()->get(LocalAccountService::class)->create(AuditActor::system('test'), null, $username, ucfirst($username), null, $roles);
        $this->db->executeStatement('UPDATE local_credential SET password_hash = ?, must_change = false WHERE user_id = ?', [PasswordPolicy::hash(self::PASSWORD), $created['id']]);
        if ($mfa) {
            self::enrolMfa($this->db, $created['id']);
        }

        return $created['id'];
    }

    private function loginCsrf(): string
    {
        $this->client->request('GET', '/auth/methods');

        return (string) $this->json()['csrfToken'];
    }

    private function password(string $username, string $csrf, string $password = self::PASSWORD): void
    {
        $this->client->request('POST', '/auth/password', server: ['CONTENT_TYPE' => 'application/json', 'HTTP_X_CSRF_TOKEN' => $csrf], content: (string) json_encode(['username' => $username, 'password' => $password]));
    }

    private function code(string $code, string $csrf): int
    {
        $this->client->request('POST', '/auth/mfa', server: ['CONTENT_TYPE' => 'application/json', 'HTTP_X_CSRF_TOKEN' => $csrf], content: (string) json_encode(['code' => $code]));

        return $this->client->getResponse()->getStatusCode();
    }

    /** @param array<string, mixed>|null $body */
    private function api(string $method, string $path, ?array $body = null): int
    {
        $this->client->request('GET', '/api/me');
        $csrf = (string) ($this->json()['csrfToken'] ?? '');
        $this->client->request($method, $path, server: ['CONTENT_TYPE' => 'application/json', 'HTTP_X_CSRF_TOKEN' => $csrf], content: null === $body ? '' : (string) json_encode($body));

        return $this->client->getResponse()->getStatusCode();
    }

    /** @return array<string, mixed> */
    private function json(): array
    {
        $data = json_decode((string) $this->client->getResponse()->getContent(), true);

        return \is_array($data) ? $data : [];
    }

    private static function base32Decode(string $text): string
    {
        $bits = '';
        foreach (str_split($text) as $char) {
            $bits .= str_pad(decbin((int) strpos('ABCDEFGHIJKLMNOPQRSTUVWXYZ234567', $char)), 5, '0', \STR_PAD_LEFT);
        }
        $bytes = '';
        foreach (str_split($bits, 8) as $byte) {
            if (8 === \strlen($byte)) {
                $bytes .= \chr((int) bindec($byte));
            }
        }

        return $bytes;
    }

    private function events(string $type): int
    {
        return (int) $this->db->fetchOne('SELECT count(*) FROM audit_event WHERE event_type = ?', [$type]);
    }

    public function testANewLocalAccountMustSetUpAnAuthenticatorBeforeUsingPal(): void
    {
        $id = $this->account('ada', mfa: false);
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        self::assertResponseIsSuccessful();
        self::assertTrue($this->json()['mustEnrolMfa']);

        // Only enrolment (and /api/me, sign-out) are open.
        $this->client->request('GET', '/api/library');
        self::assertResponseStatusCodeSame(403);
        self::assertSame('mfa_enrolment_required', $this->json()['error']);
        $this->client->request('GET', '/api/me');
        self::assertTrue($this->json()['user']['mustEnrolMfa']);

        self::assertSame(200, $this->api('POST', '/api/me/mfa/enrolment'));
        $secret = (string) $this->json()['secret'];
        self::assertMatchesRegularExpression('/^[A-Z2-7]{32}$/', $secret);
        self::assertStringStartsWith('otpauth://totp/PAL:ada?', (string) $this->json()['uri']);
        $stored = (string) $this->db->fetchOne('SELECT secret_ciphertext FROM local_mfa WHERE user_id = ?', [$id]);
        self::assertStringNotContainsString($secret, $stored, 'the secret is never stored in clear');

        self::assertSame(422, $this->api('POST', '/api/me/mfa/enrolment/confirm', ['code' => '000000']));
        $code = Totp::code(self::base32Decode($secret), Totp::step(time()));
        self::assertSame(201, $this->api('POST', '/api/me/mfa/enrolment/confirm', ['code' => $code]));
        $codes = $this->json()['recoveryCodes'];
        self::assertCount(10, $codes);
        self::assertMatchesRegularExpression('/^[a-z2-9]{4}-[a-z2-9]{4}-[a-z2-9]{4}$/', (string) $codes[0]);
        self::assertSame(1, $this->events('USER_MFA_ENROLLED'));
        self::assertSame(0, (int) $this->db->fetchOne('SELECT count(*) FROM local_mfa_recovery_code WHERE code_hash = ?', [$codes[0]]), 'recovery codes are stored hashed');

        // The same session continues, now with full access; enrolling again is refused.
        $this->client->request('GET', '/api/library');
        self::assertResponseIsSuccessful();
        self::assertSame(409, $this->api('POST', '/api/me/mfa/enrolment'));
    }

    public function testAnEnrolledAccountNeedsTheCodeAfterThePasswordAndCodesCannotBeReplayed(): void
    {
        $id = $this->account('ada');
        $csrf = $this->loginCsrf();

        // No code step without a password step first.
        self::assertSame(401, $this->code(self::totpNow($this->db, $id), $csrf));
        self::assertSame('mfa_expired', $this->json()['error']);

        $this->password('ada', $csrf);
        self::assertResponseIsSuccessful();
        self::assertSame(['ok' => false, 'mfaRequired' => true], $this->json());
        $this->client->request('GET', '/api/me');
        self::assertResponseStatusCodeSame(401, 'a right password alone does not sign in');
        self::assertSame(1, $this->events('USER_MFA_CHALLENGED'));
        self::assertSame(0, $this->events('USER_SIGNED_IN'));

        self::assertSame(401, $this->code('000000', $csrf));
        self::assertSame('invalid_code', $this->json()['error']);
        $code = self::totpNow($this->db, $id);
        self::assertSame(401, $this->code($code, 'wrong-csrf'), 'login CSRF is required');
        self::assertSame(200, $this->code($code, $csrf));
        self::assertEquals(['method' => 'password', 'mfa' => 'totp'], json_decode((string) $this->db->fetchOne("SELECT changes FROM audit_event WHERE event_type = 'USER_SIGNED_IN'"), true));
        $this->client->request('GET', '/api/library');
        self::assertResponseIsSuccessful();

        // The same code cannot sign in again (replay), even within its 30 seconds.
        $this->api('POST', '/api/session/logout');
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        self::assertSame(401, $this->code($code, $csrf));
    }

    public function testARecoveryCodeWorksOnceAndCanBeRegenerated(): void
    {
        $id = $this->account('ada');
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        $this->code(self::totpNow($this->db, $id), $csrf);
        self::assertSame(200, $this->api('POST', '/api/me/mfa/recovery-codes', ['code' => self::totpNow($this->db, $id)]));
        $codes = $this->json()['recoveryCodes'];
        self::assertSame(1, $this->events('USER_MFA_RECOVERY_CODES_REGENERATED'));
        $this->api('POST', '/api/session/logout');

        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        self::assertSame(200, $this->code(strtoupper(str_replace('-', ' ', (string) $codes[0])), $csrf), 'case, spaces and dashes do not matter');
        self::assertSame(9, $this->json()['recoveryCodesLeft']);
        $this->api('POST', '/api/session/logout');

        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        self::assertSame(401, $this->code((string) $codes[0], $csrf), 'a recovery code works once');
    }

    public function testWrongCodesLeadToLockoutEvenAfterTheRightPassword(): void
    {
        $id = $this->account('ada');
        $csrf = $this->loginCsrf();
        for ($i = 0; $i < 4; ++$i) {
            $this->password('ada', $csrf);
            self::assertSame(401, $this->code('000000', $csrf));
        }
        // The right password does not clear the count; the fifth wrong code locks the account.
        $this->password('ada', $csrf);
        self::assertSame(401, $this->code('000000', $csrf));
        self::assertNotNull($this->db->fetchOne('SELECT locked_until FROM local_credential WHERE user_id = ?', [$id]));
        self::assertSame(1, $this->events('USER_LOCKED_OUT'));

        // Locked: the password step fails, and so would a right code.
        $this->password('ada', $csrf);
        self::assertResponseStatusCodeSame(401);
        self::assertSame(401, $this->code(self::totpNow($this->db, $id), $csrf));
    }

    public function testAnAdministratorCanResetMfaWithTheSameLimitsAsAPasswordReset(): void
    {
        $admin = $this->account('root', [GlobalRole::SystemAdministrator]);
        $ada = $this->account('ada');
        $owner = $this->account('olivia', [GlobalRole::Owner]);
        $this->client->loginUser(self::getContainer()->get(PalUserProvider::class)->loadUserByIdentifier($admin));

        $this->client->request('GET', '/api/admin/users');
        $listed = array_column($this->json()['users'], 'mfaEnrolled', 'username');
        self::assertTrue($listed['ada']);

        self::assertSame(200, $this->api('POST', '/api/admin/users/'.$ada.'/reset-mfa'));
        self::assertFalse($this->db->fetchOne('SELECT 1 FROM local_mfa WHERE user_id = ?', [$ada]));
        self::assertSame(1, $this->events('USER_MFA_RESET'));
        self::assertSame(409, $this->api('POST', '/api/admin/users/'.$admin.'/reset-mfa'), 'not your own: use Preferences');
        self::assertSame(403, $this->api('POST', '/api/admin/users/'.$owner.'/reset-mfa'));
        self::assertSame('owner_reset_forbidden', $this->json()['error']);

        // Ada now signs in with her password only and must set up a new app.
        $this->client->restart();
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        self::assertTrue($this->json()['mustEnrolMfa']);
    }

    public function testReplacingYourOwnAuthenticatorNeedsACodeAndThenRequiresEnrolment(): void
    {
        $id = $this->account('ada');
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        $this->code(self::totpNow($this->db, $id), $csrf);

        self::assertSame(422, $this->api('DELETE', '/api/me/mfa', ['code' => '000000']));
        self::assertSame(1, $this->events('USER_MFA_CHECK_FAILED'), 'the refusal is audited despite the error');
        self::assertSame(200, $this->api('DELETE', '/api/me/mfa', ['code' => self::totpNow($this->db, $id)]));
        self::assertSame(1, $this->events('USER_MFA_REMOVED'));
        $this->client->request('GET', '/api/me');
        self::assertResponseIsSuccessful();
        self::assertTrue($this->json()['user']['mustEnrolMfa']);
        $this->client->request('GET', '/api/library');
        self::assertResponseStatusCodeSame(403);
    }

    public function testConsoleResetAndKeyRotation(): void
    {
        $id = $this->account('ada');
        $application = new Application(self::$kernel ?? self::bootKernel());

        // Re-encrypt: nothing to do under the current key.
        $rotate = new CommandTester($application->find('pal:mfa:reencrypt'));
        self::assertSame(0, $rotate->execute([]));
        self::assertStringContainsString('0 secret(s) re-encrypted', $rotate->getDisplay());

        // A row under an unknown key is reported, not changed, and the command fails.
        $foreign = (new MfaSecretBox('some-other-key-material-of-sufficient-length'))->encrypt(self::TEST_TOTP_SECRET, $id);
        $this->db->executeStatement('UPDATE local_mfa SET secret_ciphertext = ? WHERE user_id = ?', [$foreign, $id]);
        self::assertSame(1, $rotate->execute([]));
        self::assertSame($foreign, $this->db->fetchOne('SELECT secret_ciphertext FROM local_mfa WHERE user_id = ?', [$id]));

        $reset = new CommandTester($application->find('pal:users:reset-mfa'));
        self::assertSame(0, $reset->execute(['username' => 'ADA']));
        self::assertFalse($this->db->fetchOne('SELECT 1 FROM local_mfa WHERE user_id = ?', [$id]));
        self::assertSame(1, $reset->execute(['username' => 'nobody']));
    }
    public function testAPasswordOnlySessionIsNotUpgradedWhenTheRealUserEnrols(): void
    {
        $this->account('ada', mfa: false);
        // Session A (an attacker with the password) signs in before Ada enrols: restricted.
        $this->password('ada', $this->loginCsrf());
        self::assertTrue($this->json()['mustEnrolMfa']);
        $jar = $this->client->getCookieJar();
        $attacker = $jar->all();

        // Session B (Ada) signs in and enrols.
        $jar->clear();
        $this->password('ada', $this->loginCsrf());
        $this->api('POST', '/api/me/mfa/enrolment');
        $secret = self::base32Decode((string) $this->json()['secret']);
        self::assertSame(201, $this->api('POST', '/api/me/mfa/enrolment/confirm', ['code' => Totp::code($secret, Totp::step(time()))]));
        $this->client->request('GET', '/api/library');
        self::assertResponseIsSuccessful('the enrolling session continues');

        // Session A is not upgraded: it is signed out.
        $jar->clear();
        foreach ($attacker as $cookie) {
            $jar->set($cookie);
        }
        $this->client->request('GET', '/api/library');
        self::assertResponseStatusCodeSame(401);
    }

    public function testAPendingCodeStepIsVoidedByAPasswordReset(): void
    {
        $id = $this->account('ada');
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        self::assertTrue($this->json()['mfaRequired']);
        $this->db->executeStatement('UPDATE local_credential SET password_changed_at = now() + interval \'1 second\' WHERE user_id = ?', [$id]);
        self::assertSame(401, $this->code(self::totpNow($this->db, $id), $csrf));
        self::assertSame('password_changed', $this->db->fetchOne("SELECT reason FROM audit_event WHERE event_type = 'USER_SIGN_IN_FAILED' ORDER BY id DESC LIMIT 1"));
    }

    public function testWrongCodesInASignedInSessionLockTheAccount(): void
    {
        $id = $this->account('ada');
        $csrf = $this->loginCsrf();
        $this->password('ada', $csrf);
        $this->code(self::totpNow($this->db, $id), $csrf);
        for ($i = 0; $i < 5; ++$i) {
            self::assertSame(422, $this->api('POST', '/api/me/mfa/recovery-codes', ['code' => '000000']));
        }
        self::assertNotNull($this->db->fetchOne('SELECT locked_until FROM local_credential WHERE user_id = ?', [$id]));
        self::assertSame(5, $this->events('USER_MFA_CHECK_FAILED'));
        self::assertSame(423, $this->api('DELETE', '/api/me/mfa', ['code' => self::totpNow($this->db, $id)]), 'locked: even a right code is refused');
        self::assertSame('account_locked', $this->json()['error']);
    }

    public function testEnrolmentWaitsForTheTemporaryPasswordAndWrongCodesAreAudited(): void
    {
        $id = $this->account('ada', mfa: false);
        $this->db->executeStatement('UPDATE local_credential SET must_change = true WHERE user_id = ?', [$id]);
        $this->password('ada', $this->loginCsrf());
        self::assertSame(403, $this->api('POST', '/api/me/mfa/enrolment'));
        self::assertSame('password_change_required', $this->json()['error']);

        $this->db->executeStatement('UPDATE local_credential SET must_change = false WHERE user_id = ?', [$id]);
        self::assertSame(200, $this->api('POST', '/api/me/mfa/enrolment'));
        self::assertSame(422, $this->api('POST', '/api/me/mfa/enrolment/confirm', ['code' => '000000']));
        self::assertSame(1, $this->events('USER_MFA_CHECK_FAILED'));
        self::assertNull($this->db->fetchOne('SELECT locked_until FROM local_credential WHERE user_id = ?', [$id]), 'a mistyped set-up code does not lock');
    }

    public function testOneAdministratorCannotBothResetThePasswordAndClearMfa(): void
    {
        $root = $this->account('root', [GlobalRole::SystemAdministrator]);
        $second = $this->account('second', [GlobalRole::SystemAdministrator]);
        $ada = $this->account('ada');
        $provider = self::getContainer()->get(PalUserProvider::class);

        $this->client->loginUser($provider->loadUserByIdentifier($root));
        self::assertSame(200, $this->api('POST', '/api/admin/users/'.$ada.'/reset-password'));
        self::assertSame(409, $this->api('POST', '/api/admin/users/'.$ada.'/reset-mfa'));
        self::assertSame('same_admin_reset', $this->json()['error']);

        // A second administrator may; then the first may not issue another password meanwhile.
        $this->client->loginUser($provider->loadUserByIdentifier($second));
        self::assertSame(200, $this->api('POST', '/api/admin/users/'.$ada.'/reset-mfa'));
        self::assertSame(409, $this->api('POST', '/api/admin/users/'.$ada.'/reset-password'));
        $this->client->loginUser($provider->loadUserByIdentifier($root));
        self::assertSame(200, $this->api('POST', '/api/admin/users/'.$ada.'/reset-password'), 'a different administrator from the MFA reset');
    }
}
