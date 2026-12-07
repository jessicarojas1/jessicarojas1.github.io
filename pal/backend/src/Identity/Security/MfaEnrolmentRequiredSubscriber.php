<?php

declare(strict_types=1);

namespace App\Identity\Security;

use App\Identity\User\PalUser;
use Symfony\Component\EventDispatcher\EventSubscriberInterface;
use Symfony\Component\HttpFoundation\JsonResponse;
use Symfony\Component\HttpKernel\Event\RequestEvent;
use Symfony\Component\HttpKernel\KernelEvents;
use Symfony\Component\Security\Core\Authentication\Token\Storage\TokenStorageInterface;

/**
 * A local account without a confirmed authenticator app (new account, existing account at
 * the first sign-in after MFA was introduced, or after a reset) can only set one up, change
 * a temporary password, or sign out. Every other API call is refused (decision #33).
 */
final class MfaEnrolmentRequiredSubscriber implements EventSubscriberInterface
{
    private const ALLOWED = ['/api/me', '/api/me/password', '/api/session/logout', '/api/branding', '/api/me/mfa', '/api/me/mfa/enrolment', '/api/me/mfa/enrolment/confirm'];

    public function __construct(private readonly TokenStorageInterface $tokens)
    {
    }

    public static function getSubscribedEvents(): array
    {
        return [KernelEvents::REQUEST => ['onRequest', 3]];
    }

    public function onRequest(RequestEvent $event): void
    {
        $path = $event->getRequest()->getPathInfo();
        if (!$event->isMainRequest() || !str_starts_with($path, '/api') || \in_array($path, self::ALLOWED, true)) {
            return;
        }
        $user = $this->tokens->getToken()?->getUser();
        if ($user instanceof PalUser && $user->mustEnrolMfa()) {
            $event->setResponse(new JsonResponse(['error' => 'mfa_enrolment_required', 'message' => 'Set up an authenticator app to continue.'], 403));
        }
    }
}
