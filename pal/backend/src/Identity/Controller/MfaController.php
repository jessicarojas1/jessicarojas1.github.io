<?php

declare(strict_types=1);

namespace App\Identity\Controller;

use App\Identity\Local\MfaService;
use App\Identity\Security\PalUserProvider;
use App\Identity\User\PalUser;
use App\Platform\Http\JsonBody;
use App\Settings\Branding;
use App\Settings\SettingsRepository;
use Symfony\Component\HttpFoundation\JsonResponse;
use Symfony\Component\HttpFoundation\Request;
use Symfony\Component\Routing\Attribute\Route;
use Symfony\Component\Security\Core\Authentication\Token\Storage\TokenStorageInterface;
use Symfony\Component\Security\Http\Attribute\CurrentUser;

/**
 * Self-service authenticator-app MFA for local accounts (decision #33): set up, see status,
 * new recovery codes, replace the app. All writes need the CSRF header (CsrfHeaderSubscriber)
 * and are audited; the last two also need a current code or a recovery code.
 */
final class MfaController
{
    public function __construct(
        private readonly MfaService $mfa,
        private readonly SettingsRepository $settings,
        private readonly TokenStorageInterface $tokens,
        private readonly PalUserProvider $provider,
    ) {
    }

    #[Route('/api/me/mfa', name: 'api_me_mfa', methods: ['GET'])]
    public function status(#[CurrentUser] PalUser $user): JsonResponse
    {
        return new JsonResponse([
            'available' => $user->isLocal(),
            'required' => $user->isLocal(),
            ...($user->isLocal() ? $this->mfa->status($user->id) : ['enrolled' => false, 'confirmedAt' => null, 'recoveryCodesLeft' => 0]),
        ]);
    }

    /** Returns the new secret once, for the QR code and for typing in by hand. */
    #[Route('/api/me/mfa/enrolment', name: 'api_me_mfa_enrolment', methods: ['POST'])]
    public function begin(#[CurrentUser] PalUser $user): JsonResponse
    {
        // The label the authenticator app shows: the organisation name from branding, if set.
        $name = trim((string) Branding::fromStorage($this->settings->get('branding'))->displayName);
        $issuer = '' === $name ? 'PAL' : mb_substr(str_replace(':', ' ', $name), 0, 60);

        return new JsonResponse(['ok' => true, ...$this->mfa->beginEnrolment($user, $issuer)]);
    }

    #[Route('/api/me/mfa/enrolment/confirm', name: 'api_me_mfa_confirm', methods: ['POST'])]
    public function confirm(#[CurrentUser] PalUser $user, Request $request): JsonResponse
    {
        $codes = $this->mfa->confirmEnrolment($user, self::code($request));
        // New privilege level for this session: new session ID, and its token carries the new
        // MFA state (every other session of the account ends on its next request).
        $request->getSession()->migrate(true);
        $this->refreshToken($user);

        return new JsonResponse(['ok' => true, 'recoveryCodes' => $codes], 201);
    }

    #[Route('/api/me/mfa/recovery-codes', name: 'api_me_mfa_recovery', methods: ['POST'])]
    public function regenerate(#[CurrentUser] PalUser $user, Request $request): JsonResponse
    {
        return new JsonResponse(['ok' => true, 'recoveryCodes' => $this->mfa->regenerateRecoveryCodes($user, self::code($request))]);
    }

    /**
     * Replace the authenticator app: this session stays signed in but can only set up the new
     * one; every other session of the account ends (PalUser::isEqualTo).
     */
    #[Route('/api/me/mfa', name: 'api_me_mfa_remove', methods: ['DELETE'])]
    public function remove(#[CurrentUser] PalUser $user, Request $request): JsonResponse
    {
        $this->mfa->removeOwn($user, self::code($request));
        $this->refreshToken($user);

        return new JsonResponse(['ok' => true]);
    }

    private function refreshToken(PalUser $user): void
    {
        $this->tokens->getToken()?->setUser($this->provider->loadUserByIdentifier($user->id));
    }

    private static function code(Request $request): string
    {
        $body = JsonBody::decode($request, 1024);

        return \is_string($body['code'] ?? null) ? mb_substr($body['code'], 0, 64) : '';
    }
}
