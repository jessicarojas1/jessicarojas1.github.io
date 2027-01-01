"""Operator commands: python -m app.cli <command>."""

from __future__ import annotations

import argparse
import base64
import getpass
import os
import sys


def main() -> int:
    parser = argparse.ArgumentParser(prog="signet")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("gen-key", help="Print a random 32-byte key, base64 encoded")
    boot = sub.add_parser("bootstrap", help="Create the organization and first administrator")
    boot.add_argument("--organization", default=os.environ.get("SIGNET_BOOTSTRAP_ORGANIZATION"))
    boot.add_argument("--email", default=os.environ.get("SIGNET_BOOTSTRAP_EMAIL"))
    boot.add_argument("--name", default=os.environ.get("SIGNET_BOOTSTRAP_NAME"))
    boot.add_argument(
        "--if-empty",
        action="store_true",
        help="Do nothing when an organization exists. Never asks for input",
    )
    lost = sub.add_parser("reset-mfa", help="Turn off two-step sign-in for a locked-out account")
    lost.add_argument("--email", required=True)
    sub.add_parser("verify-audit", help="Check the audit chain of every organization")
    args = parser.parse_args()
    if args.command == "gen-key":
        print(base64.b64encode(os.urandom(32)).decode())
        return 0

    from email_validator import EmailNotValidError, validate_email
    from sqlalchemy import func, select

    from app.core.context import Actor
    from app.core.db import system_session
    from app.models import Organization, User
    from app.services import audit, mfa, sessions
    from app.services.bootstrap import create_organization

    if args.command == "bootstrap":
        if args.if_empty:
            with system_session() as db:
                if db.scalar(select(func.count()).select_from(Organization)):
                    print("An organization exists already. Remove the SIGNET_BOOTSTRAP_ variables.")
                    return 0
        if not (args.organization and args.email and args.name):
            print("Give --organization, --email and --name.", file=sys.stderr)
            return 1
        try:
            validate_email(args.email, check_deliverability=False)
        except EmailNotValidError as exc:
            print(f"The email address is not valid: {exc}", file=sys.stderr)
            return 1
        password = os.environ.get("SIGNET_BOOTSTRAP_PASSWORD") or ""
        if not password and not args.if_empty:
            password = getpass.getpass("Temporary password (at least 14 characters): ")
        if len(password) < 14:
            print("The password needs at least 14 characters.", file=sys.stderr)
            return 1
        with system_session() as db:
            create_organization(db, args.organization, args.email, args.name, password)
        print(f"Created {args.organization}. {args.email} must change the password at sign-in.")
        return 0
    if args.command == "reset-mfa":
        with system_session() as db:
            user = db.scalars(
                select(User).where(func.lower(User.email) == args.email.lower())
            ).first()
            if user is None or not user.totp_enabled_at:
                print("No account with this email uses two-step sign-in.", file=sys.stderr)
                return 1
            mfa.clear(db, user)
            sessions.revoke_all(db, user.id)
            audit.record(db, Actor(org_id=user.org_id, type="system", label="Command line"),
                         "user.mfa_reset", "user", user.id)  # fmt: skip
        print(f"Two-step sign-in is off for {args.email}. They can sign in with their password.")
        return 0
    failed = False
    with system_session() as db:
        for org in db.scalars(select(Organization)):
            result = audit.verify(db, org.id)
            failed |= not result["ok"]
            print(f"{org.name}: {result}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
