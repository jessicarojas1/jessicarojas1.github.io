<?php

declare(strict_types=1);

namespace App\Identity\Command;

use App\Audit\AuditActor;
use App\Audit\AuditEntry;
use App\Audit\AuditLogger;
use App\Identity\Local\MfaSecretBox;
use App\Identity\Local\MfaUnavailableException;
use App\Platform\Database\Row;
use Doctrine\DBAL\Connection;
use Symfony\Component\Console\Attribute\AsCommand;
use Symfony\Component\Console\Command\Command;
use Symfony\Component\Console\Input\InputInterface;
use Symfony\Component\Console\Output\OutputInterface;
use Symfony\Component\Console\Style\SymfonyStyle;

/**
 * Key rotation for PAL_MFA_ENCRYPTION_KEY: with the new key in PAL_MFA_ENCRYPTION_KEY and the
 * old one in PAL_MFA_ENCRYPTION_KEY_PREVIOUS, re-encrypts every stored secret under the new
 * key (idempotent: rows already under it are skipped). Afterwards the previous key can be
 * removed. Secrets that no configured key can decrypt are reported, not changed.
 */
#[AsCommand(name: 'pal:mfa:reencrypt', description: 'Re-encrypt stored MFA secrets under the current PAL_MFA_ENCRYPTION_KEY')]
final class ReencryptMfaSecretsCommand extends Command
{
    public function __construct(
        private readonly Connection $connection,
        private readonly MfaSecretBox $box,
        private readonly AuditLogger $audit,
    ) {
        parent::__construct();
    }

    protected function execute(InputInterface $input, OutputInterface $output): int
    {
        $io = new SymfonyStyle($input, $output);
        if (!$this->box->isConfigured()) {
            $io->error('PAL_MFA_ENCRYPTION_KEY is missing or shorter than '.MfaSecretBox::MIN_KEY_LENGTH.' characters.');

            return Command::FAILURE;
        }
        $done = 0;
        $failed = 0;
        foreach ($this->connection->fetchAllAssociative('SELECT user_id, secret_ciphertext FROM local_mfa ORDER BY user_id') as $row) {
            $stored = Row::string($row, 'secret_ciphertext');
            if (!$this->box->isStale($stored)) {
                continue;
            }
            $userId = Row::string($row, 'user_id');
            try {
                $secret = $this->box->decrypt($stored, $userId);
            } catch (MfaUnavailableException) {
                ++$failed;
                continue;
            }
            // Compare-and-set: a sign-in that re-encrypted the row meanwhile is left alone.
            $done += $this->connection->executeStatement(
                'UPDATE local_mfa SET secret_ciphertext = ?, updated_at = now() WHERE user_id = ? AND secret_ciphertext = ?',
                [$this->box->encrypt($secret, $userId), $userId, $stored],
            );
        }
        $this->connection->transactional(fn () => $this->audit->record(
            new AuditEntry('MFA_SECRETS_REENCRYPTED', AuditActor::system('console'), 'system', 'mfa', ['reencrypted' => $done, 'undecryptable' => $failed]),
        ));
        if ($failed > 0) {
            $io->warning(\sprintf('%d secret(s) could not be decrypted with the configured keys; those accounts must be reset (pal:users:reset-mfa).', $failed));
        }
        $io->success(\sprintf('%d secret(s) re-encrypted under the current key.', $done));

        return $failed > 0 ? Command::FAILURE : Command::SUCCESS;
    }
}
