<?php

declare(strict_types=1);

namespace App\Tests\Unit\Identity\Local;

use App\Identity\Local\BreachedPasswordCheck;
use App\Identity\Local\BreachedPasswordCheckUnavailable;
use PHPUnit\Framework\TestCase;
use Psr\Log\AbstractLogger;
use Psr\Log\NullLogger;
use Symfony\Component\HttpClient\Exception\TransportException;
use Symfony\Component\HttpClient\MockHttpClient;
use Symfony\Component\HttpClient\Response\MockResponse;

final class BreachedPasswordCheckTest extends TestCase
{
    private string $dir;

    protected function setUp(): void
    {
        $this->dir = sys_get_temp_dir().'/pal-breached-'.bin2hex(random_bytes(4));
        mkdir($this->dir);
    }

    protected function tearDown(): void
    {
        array_map('unlink', glob($this->dir.'/*') ?: []);
        rmdir($this->dir);
    }

    /**
     * Writes a sorted corpus in the Pwned Passwords format (variable-length counts, so lines
     * differ in length) large enough that the binary search, not only the final scan, runs.
     *
     * @param list<string> $passwords
     *
     * @return list<string> every hash in the file
     */
    private function corpus(array $passwords, string $eol = "\n", int $filler = 6000): array
    {
        $hashes = array_map(static fn (string $p): string => strtoupper(sha1($p)), $passwords);
        for ($i = 0; $i < $filler; ++$i) {
            $hashes[] = strtoupper(sha1('filler-'.$i));
        }
        $hashes = array_values(array_unique($hashes));
        sort($hashes, \SORT_STRING);
        $lines = array_map(static fn (string $h, int $i): string => $h.':'.(1 + ($i * 7919) % 100000), $hashes, array_keys($hashes));
        file_put_contents($this->dir.'/pwned.txt', implode($eol, $lines).$eol);

        return $hashes;
    }

    private function fileCheck(): BreachedPasswordCheck
    {
        return new BreachedPasswordCheck(new MockHttpClient(), new NullLogger(), $this->dir.'/pwned.txt');
    }

    public function testDisabledByDefaultAndTouchesNothing(): void
    {
        $http = new MockHttpClient(static function (): MockResponse {
            self::fail('no request expected');
        });
        $check = new BreachedPasswordCheck($http, new NullLogger());

        self::assertFalse($check->isEnabled());
        self::assertTrue($check->isFileUsable());
        self::assertFalse($check->isBreached('password1234'));
    }

    public function testEveryHashInTheFileIsFoundAndOthersAreNot(): void
    {
        $hashes = $this->corpus(['hunter2hunter2', 'correct horse battery staple']);
        $check = $this->fileCheck();

        self::assertTrue($check->isBreached('hunter2hunter2'));
        self::assertTrue($check->isBreached('correct horse battery staple'));
        self::assertTrue($check->isBreached('filler-0'));
        self::assertTrue($check->isBreached('filler-5999'));
        self::assertFalse($check->isBreached('a passphrase nobody has used'));

        // Exhaustive over the first, last and a spread of lines: exercises both ends and the
        // binary-search / scan hand-over at every position.
        $reflection = new \ReflectionMethod($check, 'fileContains');
        foreach ([0, 1, \count($hashes) - 2, \count($hashes) - 1, ...range(2, \count($hashes) - 3, 37)] as $i) {
            self::assertTrue($reflection->invoke($check, $hashes[$i]), "line $i");
        }
        // Absent values below the first line, above the last and between neighbours.
        self::assertFalse($reflection->invoke($check, str_repeat('0', 40)));
        self::assertFalse($reflection->invoke($check, str_repeat('F', 40)));
        foreach (range(0, \count($hashes) - 2, 101) as $i) {
            $between = substr($hashes[$i], 0, 39).($hashes[$i][39] === 'F' ? 'F' : dechex(hexdec($hashes[$i][39]) + 1));
            if ($between !== $hashes[$i + 1] && $between !== $hashes[$i]) {
                self::assertFalse($reflection->invoke($check, strtoupper($between)), "between $i");
            }
        }
    }

    public function testWindowsLineEndingsAndLowercaseHashesAreAccepted(): void
    {
        $this->corpus(['hunter2hunter2'], "\r\n");
        file_put_contents($this->dir.'/pwned.txt', strtolower((string) file_get_contents($this->dir.'/pwned.txt')));

        self::assertTrue($this->fileCheck()->isBreached('hunter2hunter2'));
        self::assertFalse($this->fileCheck()->isBreached('not in the list at all'));
    }

    public function testASmallFileIsSearchedByTheScanAlone(): void
    {
        $this->corpus(['hunter2hunter2'], "\n", 3);

        self::assertTrue($this->fileCheck()->isBreached('hunter2hunter2'));
        self::assertFalse($this->fileCheck()->isBreached('not in the list at all'));
    }

    public function testAConfiguredButMissingFileFailsClosed(): void
    {
        $check = new BreachedPasswordCheck(new MockHttpClient(), new NullLogger(), $this->dir.'/missing.txt');

        self::assertFalse($check->isFileUsable());
        $this->expectException(BreachedPasswordCheckUnavailable::class);
        $check->isBreached('anything at all here');
    }

    public function testReadinessAcceptsAWellFormedSortedFile(): void
    {
        $this->corpus(['hunter2hunter2'], "\r\n");

        self::assertTrue($this->fileCheck()->isFileValid());
        self::assertTrue((new BreachedPasswordCheck(new MockHttpClient(), new NullLogger()))->isFileValid(), 'not configured is not a failure');
    }

    /**
     * The usual operator mistakes would otherwise make the check pass every password silently:
     * an empty file, an archive or other format, a list sorted by count, a missing file.
     */
    public function testReadinessRejectsFilesThatAreNotASortedSha1List(): void
    {
        $cases = [
            'empty' => '',
            'archive' => "7z\xBC\xAF\x27\x1C".random_bytes(600),
            'ntlm' => str_repeat('A', 32).":5\n".str_repeat('B', 32).":3\n",
            'count ordered' => str_repeat('F', 40).":9\n".str_repeat('0', 40).":1\n",
        ];
        foreach ($cases as $name => $content) {
            file_put_contents($this->dir.'/pwned.txt', $content);
            self::assertFalse($this->fileCheck()->isFileValid(), $name);
        }
        unlink($this->dir.'/pwned.txt');
        self::assertFalse($this->fileCheck()->isFileValid(), 'missing');
    }

    public function testAMalformedLineMetDuringTheSearchFailsClosed(): void
    {
        $hashes = $this->corpus([]);
        $lines = explode("\n", trim((string) file_get_contents($this->dir.'/pwned.txt')));
        $lines[intdiv(\count($lines), 2)] = 'not a hash line at all';
        file_put_contents($this->dir.'/pwned.txt', implode("\n", $lines)."\n");

        $reflection = new \ReflectionMethod(BreachedPasswordCheck::class, 'fileContains');
        $this->expectException(BreachedPasswordCheckUnavailable::class);
        // Search for every entry: one of them must cross the bad line.
        foreach ($hashes as $hash) {
            $reflection->invoke($this->fileCheck(), $hash);
        }
    }

    public function testOnlineSendsOnlyTheHashPrefixAndIgnoresPadding(): void
    {
        $sha1 = strtoupper(sha1('hunter2hunter2'));
        $requests = [];
        $http = new MockHttpClient(static function (string $method, string $url, array $options) use (&$requests, $sha1): MockResponse {
            $requests[] = [$url, $options['headers'] ?? []];

            return new MockResponse(substr($sha1, 5).":42\r\n".str_repeat('A', 35).":0\r\n");
        });
        $check = new BreachedPasswordCheck($http, new NullLogger(), '', true);

        self::assertTrue($check->isBreached('hunter2hunter2'));
        self::assertSame(BreachedPasswordCheck::API.substr($sha1, 0, 5), $requests[0][0]);
        self::assertContains('Add-Padding: true', $requests[0][1]);
        foreach ($requests as [$url]) {
            self::assertStringNotContainsString(substr($sha1, 5), $url, 'the hash suffix never leaves the server');
        }
    }

    public function testOnlinePaddingEntryWithZeroCountIsNotABreach(): void
    {
        $sha1 = strtoupper(sha1('a passphrase nobody has used'));
        $http = new MockHttpClient(new MockResponse(substr($sha1, 5).":0\n"));

        self::assertFalse((new BreachedPasswordCheck($http, new NullLogger(), '', true))->isBreached('a passphrase nobody has used'));
    }

    public function testOnlineOutageFailsOpenWithAWarning(): void
    {
        $http = new MockHttpClient(static function (): MockResponse {
            throw new TransportException('connection refused');
        });
        $logger = new class extends AbstractLogger {
            /** @var list<string> */
            public array $levels = [];

            public function log($level, string|\Stringable $message, array $context = []): void
            {
                $this->levels[] = (string) $level;
            }
        };

        self::assertFalse((new BreachedPasswordCheck($http, $logger, '', true))->isBreached('hunter2hunter2'));
        self::assertSame(['warning'], $logger->levels);
    }

    public function testOnlineServerErrorFailsOpen(): void
    {
        $http = new MockHttpClient(new MockResponse('', ['http_code' => 503]));

        self::assertFalse((new BreachedPasswordCheck($http, new NullLogger(), '', true))->isBreached('hunter2hunter2'));
    }
}
