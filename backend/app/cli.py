"""Operator command line.

    python -m app.cli create-admin --email ops@hospital.example --name "Ops Admin"
    python -m app.cli verify-audit

``create-admin`` bootstraps the first administrator on a fresh deployment.
The password is read from stdin when stdin is not a terminal (``echo ... |``
or a secrets file), prompted for when it is, and generated and printed
exactly once when left empty. A generated password must be changed at first
sign-in, and admins must enrol TOTP before they can do anything else.

``verify-audit`` recomputes the audit hash chain and exits non-zero if it is
broken (suitable for a cron/monitoring check).

``reembed`` queues the job that fills chunk embeddings left empty by a change
of EMBEDDING_DIM (migration 0007) or embedding model (``--all``).
``--inline`` runs it in this process instead.
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
import uuid

from sqlalchemy import func, select

from app.core.passwords import generate_temporary_password, hash_password, password_problems
from app.db.models import AuditAction, User, UserRole
from app.db.session import get_sessionmaker


def _read_password() -> str:
    if not sys.stdin.isatty():
        return sys.stdin.readline().rstrip("\r\n")
    first = getpass.getpass("Password (leave empty to generate one): ")
    if not first:
        return ""
    second = getpass.getpass("Repeat password: ")
    if first != second:
        print("Passwords do not match.", file=sys.stderr)
        raise SystemExit(2)
    return first


def create_admin(email: str, name: str, password: str | None = None) -> int:
    email = email.strip().lower()
    if "@" not in email:
        print("--email must be an email address", file=sys.stderr)
        return 2
    supplied = _read_password() if password is None else password
    generated = not supplied
    if generated:
        supplied = generate_temporary_password()
    else:
        problems = password_problems(supplied, email=email, full_name=name)
        if problems:
            print("Password " + "; ".join(problems), file=sys.stderr)
            return 2

    from app.governance.audit import record_access

    session = get_sessionmaker()()
    try:
        exists = session.execute(
            select(User.id).where(func.lower(User.email) == email)
        ).first()
        if exists:
            print(f"A user with email {email} already exists.", file=sys.stderr)
            return 1
        user = User(
            id=uuid.uuid4(),
            email=email,
            full_name=name.strip(),
            role=UserRole.admin,
            hashed_password=hash_password(supplied),
            is_active=True,
            must_change_password=generated,
            failed_login_count=0,
            mfa_enabled=False,
        )
        session.add(user)
        session.flush()
        record_access(
            session,
            actor=None,
            action=AuditAction.user_create,
            resource_type="user",
            resource_id=user.id,
            reason="administrative",
            details={"role": "admin", "kind": "cli_bootstrap"},
        )
        session.commit()
    finally:
        session.close()

    print(f"Created admin {email}.")
    if generated:
        print("One-time password (shown once, change it at first sign-in):")
        print(supplied)
    print("Two-factor authentication must be set up at first sign-in.")
    return 0


def verify_audit() -> int:
    from app.governance.audit import verify_chain

    session = get_sessionmaker()()
    try:
        result = verify_chain(session)
    finally:
        session.close()
    print(json.dumps(result, default=str))
    return 0 if result["ok"] else 1


def reembed(all_chunks: bool, inline: bool) -> int:
    from app.core.config import assert_safe_for_environment
    from app.workers import tasks

    assert_safe_for_environment()
    if inline:
        print(json.dumps({"reembedded": tasks.run_reembed(all_chunks=all_chunks)}))
        return 0
    session = get_sessionmaker()()
    try:
        job_id = tasks.enqueue_reembed(session, all_chunks=all_chunks)
        session.commit()
    finally:
        session.close()
    print(json.dumps({"queued": True, "job_id": job_id}))
    return 0


def retention(dry_run: bool) -> int:
    from app.workers import tasks

    print(json.dumps(tasks.run_retention_pass(dry_run=dry_run), default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    ca = sub.add_parser("create-admin", help="create an administrator account")
    ca.add_argument("--email", required=True)
    ca.add_argument("--name", required=True)
    sub.add_parser("verify-audit", help="verify the audit-log hash chain")
    re = sub.add_parser("reembed", help="re-embed chunks with empty (or, with --all, every) embedding")
    re.add_argument("--all", action="store_true", dest="all_chunks")
    re.add_argument("--inline", action="store_true", help="run now instead of queueing")
    rt = sub.add_parser("retention", help="run the retention purge now (see docs/COMPLIANCE.md)")
    rt.add_argument("--dry-run", action="store_true", help="report what would be purged")
    args = parser.parse_args(argv)
    if args.command == "create-admin":
        return create_admin(args.email, args.name)
    if args.command == "verify-audit":
        return verify_audit()
    if args.command == "reembed":
        return reembed(args.all_chunks, args.inline)
    if args.command == "retention":
        return retention(args.dry_run)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
