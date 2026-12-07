<?php

declare(strict_types=1);

namespace App\Identity\Command;

use App\Audit\AuditActor;
use App\Identity\Local\LocalAccountService;
use App\Identity\Local\MfaService;
use App\Platform\Database\Row;
use Doctrine\DBAL\Connection;
use Symfony\Component\Console\Attribute\AsCommand;
use Symfony\Component\Console\Command\Command;
use Symfony\Component\Console\Input\InputArgument;
use Symfony\Component\Console\Input\InputInterface;
use Symfony\Component\Console\Output\OutputInterface;
use Symfony\Component\Console\Style\SymfonyStyle;

/**
 * Removes a local account's authenticator app from the server side, so it must set up a new
 * one at its next sign-in. The recovery path when the only administrator has lost both their
 * phone and their recovery codes; otherwise use Administration › Users. Audited
 * USER_MFA_RESET by the console actor.
 */
#[AsCommand(name: 'pal:users:reset-mfa', description: 'Remove the authenticator app from a local account (it must enrol again)')]
final class ResetLocalMfaCommand extends Command
{
    public function __construct(
        private readonly Connection $connection,
        private readonly MfaService $mfa,
    ) {
        parent::__construct();
    }

    protected function configure(): void
    {
        $this->addArgument('username', InputArgument::REQUIRED, 'The local username');
    }

    protected function execute(InputInterface $input, OutputInterface $output): int
    {
        $io = new SymfonyStyle($input, $output);
        $argument = $input->getArgument('username');
        $username = LocalAccountService::normalizeUsername(\is_string($argument) ? $argument : '');
        $id = $this->connection->fetchOne('SELECT id FROM app_user WHERE username = ?', [$username]);
        if (false === $id) {
            $io->error('No local account has that username.');

            return Command::FAILURE;
        }
        $this->mfa->reset(AuditActor::system('console'), Row::scalarString($id));
        $io->success('Authenticator app removed. The account must set up a new one at its next sign-in.');

        return Command::SUCCESS;
    }
}
