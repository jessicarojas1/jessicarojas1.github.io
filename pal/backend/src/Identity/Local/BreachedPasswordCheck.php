<?php

declare(strict_types=1);

namespace App\Identity\Local;

use Psr\Log\LoggerInterface;
use Symfony\Component\DependencyInjection\Attribute\Autowire;
use Symfony\Contracts\HttpClient\Exception\ExceptionInterface as HttpClientException;
use Symfony\Contracts\HttpClient\HttpClientInterface;

/**
 * Refuses passwords that appear in a known breach corpus (NIST SP 800-63B §5.1.1.2,
 * OWASP ASVS V2.1.7). Two sources, both optional and independent:
 *
 *  - Offline (PAL_BREACHED_PASSWORDS_FILE): the Pwned Passwords SHA-1 list as downloaded
 *    with the official downloader, one `HASH` or `HASH:COUNT` per line, sorted by hash.
 *    Searched on disk by binary search, so even the full corpus needs no memory and no
 *    network: the air-gapped option.
 *  - Online (PAL_BREACHED_PASSWORDS_ONLINE=true): the Have I Been Pwned range API with
 *    k-anonymity. Only the first 5 hex characters of the SHA-1 leave the server, and
 *    responses are padded so their size reveals nothing.
 *
 * Failure policy: a configured file that cannot be read fails closed (BreachedPasswordCheckUnavailable,
 * and /health/ready fails), because that is an operator error that must be seen. The online
 * check fails open (logged warning) so an outage of a third-party service never blocks a
 * password change; the length, username and deny-list rules still apply. Decision #36.
 */
final class BreachedPasswordCheck
{
    public const API = 'https://api.pwnedpasswords.com/range/';
    /** Below this many bytes the binary search hands over to a short linear scan. */
    private const SCAN_WINDOW = 4096;
    /** Longest line read; real lines are 40 hex characters plus an optional count. */
    private const MAX_LINE = 256;
    private const LINE = '/^[0-9A-Fa-f]{40}(:\d+)?\r?\n?$/';

    public function __construct(
        private readonly HttpClientInterface $httpClient,
        private readonly LoggerInterface $logger,
        #[Autowire(env: 'default:pal.breached_passwords_file_default:PAL_BREACHED_PASSWORDS_FILE')]
        private readonly string $file = '',
        #[Autowire(env: 'bool:default:pal.breached_passwords_online_default:PAL_BREACHED_PASSWORDS_ONLINE')]
        private readonly bool $online = false,
    ) {
    }

    public function isEnabled(): bool
    {
        return '' !== $this->file || $this->online;
    }

    /** False only when the offline file is configured but cannot be read (cheap; per check). */
    public function isFileUsable(): bool
    {
        return '' === $this->file || (is_file($this->file) && is_readable($this->file));
    }

    /**
     * For /health/ready: the configured file is readable, not empty, and its first and last
     * lines are SHA-1 entries in ascending order. Catches the common operator mistakes (an
     * archive, an NTLM or count-ordered list, an empty file) that would otherwise make the
     * check silently pass every password.
     */
    public function isFileValid(): bool
    {
        if ('' === $this->file) {
            return true;
        }
        $handle = $this->isFileUsable() ? @fopen($this->file, 'r') : false;
        if (false === $handle) {
            return false;
        }
        try {
            $first = fgets($handle, self::MAX_LINE);
            $size = fstat($handle)['size'] ?? 0;
            fseek($handle, max(0, $size - self::MAX_LINE));
            $tail = (string) fread($handle, self::MAX_LINE);
            $lines = preg_split('/\R/', trim($tail)) ?: [];
            $last = end($lines);

            return \is_string($first) && 1 === preg_match(self::LINE, $first)
                && \is_string($last) && 1 === preg_match(self::LINE, $last)
                && strcmp(self::lineHash($first), self::lineHash($last)) <= 0;
        } finally {
            fclose($handle);
        }
    }

    /**
     * @throws BreachedPasswordCheckUnavailable when the configured offline file cannot be read
     */
    public function isBreached(string $password): bool
    {
        if (!$this->isEnabled()) {
            return false;
        }
        $sha1 = strtoupper(sha1($password));
        if ('' !== $this->file && $this->fileContains($sha1)) {
            return true;
        }

        return $this->online && $this->onlineContains($sha1);
    }

    private function fileContains(string $sha1): bool
    {
        $handle = $this->isFileUsable() ? @fopen($this->file, 'r') : false;
        $size = false === $handle ? false : fstat($handle);
        if (false === $handle || false === $size) {
            throw new BreachedPasswordCheckUnavailable('The breached-password file cannot be read.');
        }
        try {
            // Invariant: every line that starts at or before $low compares below the target
            // (or $low is 0), and the target, if present, starts before the first line after
            // $high that compares above it. The final scan starts after the line holding $low.
            $low = 0;
            $high = $size['size'];
            while ($high - $low > self::SCAN_WINDOW) {
                $mid = intdiv($low + $high, 2);
                fseek($handle, $mid);
                self::skipLine($handle); // to the start of the next full line
                $line = fgets($handle, self::MAX_LINE);
                if (false === $line || '' === trim($line)) { // past the last entry
                    $high = $mid;
                    continue;
                }
                $cmp = strcmp(self::lineHash($line), $sha1);
                if (0 === $cmp) {
                    return true;
                }
                if ($cmp < 0) {
                    $low = $mid;
                } else {
                    $high = $mid;
                }
            }
            fseek($handle, $low);
            if ($low > 0) {
                self::skipLine($handle);
            }
            while (false !== ($line = fgets($handle, self::MAX_LINE))) {
                if ('' === trim($line)) {
                    continue;
                }
                $cmp = strcmp(self::lineHash($line), $sha1);
                if (0 === $cmp) {
                    return true;
                }
                if ($cmp > 0) {
                    return false;
                }
            }

            return false;
        } finally {
            fclose($handle);
        }
    }

    /** Reads to the end of the current line in bounded chunks (no unbounded fgets). */
    private static function skipLine(mixed $handle): void
    {
        \assert(\is_resource($handle));
        while (false !== ($chunk = fgets($handle, self::MAX_LINE)) && !str_ends_with($chunk, "\n")) {
        }
    }

    /**
     * @throws BreachedPasswordCheckUnavailable on a line that is not a SHA-1 entry: the file is
     *                                          not the expected list, so fail closed rather than
     *                                          silently accept every password
     */
    private static function lineHash(string $line): string
    {
        if (1 !== preg_match(self::LINE, $line)) {
            throw new BreachedPasswordCheckUnavailable('The breached-password file is not a sorted SHA-1 list.');
        }

        return strtoupper(substr($line, 0, 40));
    }

    private function onlineContains(string $sha1): bool
    {
        try {
            $body = $this->httpClient->request('GET', self::API.substr($sha1, 0, 5), [
                'headers' => ['Add-Padding' => 'true', 'User-Agent' => 'PAL-password-check'],
                'timeout' => 5,
                'max_duration' => 8,
            ])->getContent();
        } catch (HttpClientException $e) {
            $this->logger->warning('Breached-password API unavailable; password accepted on the remaining rules.', ['error' => $e::class]);

            return false;
        }
        $suffix = substr($sha1, 5);
        foreach (preg_split('/\R/', $body) ?: [] as $line) {
            [$candidate, $count] = array_pad(explode(':', trim($line), 2), 2, '0');
            // Padding entries carry a count of 0 and are not real breached passwords.
            if (0 === strcasecmp($candidate, $suffix) && (int) $count > 0) {
                return true;
            }
        }

        return false;
    }
}
