<?php

declare(strict_types=1);

namespace App\Identity\Security;

use App\Identity\Local\LocalAccountService;
use App\Identity\Local\MfaService;
use App\Identity\Local\MfaUnavailableException;
use App\Platform\Http\ApiProblem;
use App\Platform\Http\JsonBody;
use Symfony\Component\Clock\ClockInterface;
use Symfony\Component\DependencyInjection\Attribute\Autowire;
use Symfony\Component\HttpFoundation\JsonResponse;
use Symfony\Component\HttpFoundation\Request;
use Symfony\Component\HttpFoundation\Response;
use Symfony\Component\RateLimiter\RateLimiterFactory;
use Symfony\Component\Security\Core\Authentication\Token\TokenInterface;
use Symfony\Component\Security\Core\Exception\AuthenticationException;
use Symfony\Component\Security\Core\Exception\CustomUserMessageAuthenticationException;
use Symfony\Component\Security\Csrf\CsrfToken;
use Symfony\Component\Security\Csrf\CsrfTokenManagerInterface;
use Symfony\Component\Security\Http\Authenticator\AbstractAuthenticator;
use Symfony\Component\Security\Http\Authenticator\Passport\Badge\CsrfTokenBadge;
use Symfony\Component\Security\Http\Authenticator\Passport\Badge\UserBadge;
use Symfony\Component\Security\Http\Authenticator\Passport\Passport;
use Symfony\Component\Security\Http\Authenticator\Passport\SelfValidatingPassport;

/**
 * Second sign-in step for local accounts with an authenticator app (POST /auth/mfa, JSON
 * `{"code": "123456"}` or a recovery code). Only valid in the session where the password was
 * just verified, within MAX_AGE seconds and MAX_ATTEMPTS tries; login CSRF and the same
 * per-IP and per-username limits as the password step apply. Wrong codes count towards the
 * account lockout. On success the session ID is migrated (Symfony) and the sign-in recorded.
 */
final class MfaAuthenticator extends AbstractAuthenticator
{
    public const PATH = '/auth/mfa';
    public const PENDING_KEY = 'pal_mfa_pending';
    public const MAX_AGE = 300;
    public const MAX_ATTEMPTS = 5;

    public function __construct(
        private readonly LocalAccountService $accounts,
        private readonly MfaService $mfa,
        private readonly PalUserProvider $users,
        private readonly ClockInterface $clock,
        #[Autowire(service: 'limiter.auth_login')]
        private readonly RateLimiterFactory $ipLimiter,
        #[Autowire(service: 'limiter.login_username')]
        private readonly RateLimiterFactory $usernameLimiter,
        private readonly CsrfTokenManagerInterface $csrf,
    ) {
    }

    public function supports(Request $request): bool
    {
        return self::PATH === $request->getPathInfo() && $request->isMethod('POST');
    }

    public function authenticate(Request $request): Passport
    {
        try {
            $body = JsonBody::decode($request, 1024);
        } catch (ApiProblem) {
            throw new CustomUserMessageAuthenticationException('invalid_request');
        }
        $code = \is_string($body['code'] ?? null) ? trim($body['code']) : '';
        $session = $request->getSession();
        $pending = $session->get(self::PENDING_KEY);
        if (!\is_array($pending) || !\is_string($pending['user'] ?? null) || !\is_string($pending['username'] ?? null) || !\is_int($pending['at'] ?? null)
            || $this->clock->now()->getTimestamp() - $pending['at'] > self::MAX_AGE) {
            $session->remove(self::PENDING_KEY);
            throw new CustomUserMessageAuthenticationException('mfa_expired');
        }
        if (!$this->ipLimiter->create($request->getClientIp() ?? 'unknown')->consume()->isAccepted()
            || !$this->usernameLimiter->create($pending['username'])->consume()->isAccepted()) {
            throw new CustomUserMessageAuthenticationException('too_many_attempts');
        }
        $csrfToken = (string) $request->headers->get(CsrfHeaderSubscriber::HEADER, '');
        if (!$this->csrf->isTokenValid(new CsrfToken(LocalPasswordAuthenticator::CSRF_ID, $csrfToken))) {
            throw new CustomUserMessageAuthenticationException('invalid_code');
        }
        if ('' === $code || \strlen($code) > 64) {
            throw new CustomUserMessageAuthenticationException('invalid_code');
        }
        $attempts = (\is_int($pending['attempts'] ?? null) ? $pending['attempts'] : 0) + 1;
        try {
            $userId = $this->accounts->completeSecondFactor($pending['user'], $code, $this->mfa, \is_string($pending['pw'] ?? null) ? $pending['pw'] : '');
        } catch (MfaUnavailableException) {
            throw new CustomUserMessageAuthenticationException('mfa_unavailable');
        }
        if (null === $userId) {
            // After MAX_ATTEMPTS wrong codes the password must be entered again.
            if ($attempts >= self::MAX_ATTEMPTS) {
                $session->remove(self::PENDING_KEY);
            } else {
                $session->set(self::PENDING_KEY, [...$pending, 'attempts' => $attempts]);
            }
            throw new CustomUserMessageAuthenticationException('invalid_code');
        }
        $session->remove(self::PENDING_KEY);

        return new SelfValidatingPassport(
            new UserBadge($userId, $this->users->loadUserByIdentifier(...)),
            [new CsrfTokenBadge(LocalPasswordAuthenticator::CSRF_ID, $csrfToken)],
        );
    }

    public function onAuthenticationSuccess(Request $request, TokenInterface $token, string $firewallName): Response
    {
        $request->getSession()->set(SessionLifetimeSubscriber::AUTH_TIME_KEY, $this->clock->now()->getTimestamp());
        $user = $token->getUser();

        return new JsonResponse([
            'ok' => true,
            'mustChangePassword' => $user instanceof \App\Identity\User\PalUser && $user->mustChangePassword,
            'recoveryCodesLeft' => $user instanceof \App\Identity\User\PalUser ? $this->mfa->status($user->id)['recoveryCodesLeft'] : null,
        ]);
    }

    public function onAuthenticationFailure(Request $request, AuthenticationException $exception): Response
    {
        return match ($exception->getMessageKey()) {
            'too_many_attempts' => new JsonResponse(['error' => 'too_many_attempts', 'message' => 'Too many sign-in attempts. Wait a few minutes and try again.'], 429),
            'mfa_expired' => new JsonResponse(['error' => 'mfa_expired', 'message' => 'The sign-in took too long or had too many wrong codes. Enter your username and password again.'], 401),
            'mfa_unavailable' => new JsonResponse(['error' => 'mfa_unavailable', 'message' => 'Multi-factor authentication is not available on this server. Contact your administrator.'], 503),
            'invalid_request' => new JsonResponse(['error' => 'invalid_request', 'message' => 'The sign-in request was malformed.'], 400),
            default => new JsonResponse(['error' => 'invalid_code', 'message' => 'That code is not correct, or the account is temporarily locked.'], 401),
        };
    }
}
