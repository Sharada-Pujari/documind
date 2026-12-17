"""Create an administrator account (the only way to get the first one).

Administrators cannot sign up through the public form. This command talks to the database directly, so it needs
shell access to the server: that is the trust boundary.

    python -m scripts.create_admin --email admin@company.com --name "Jane Admin"

The password is read from the ``ADMIN_PASSWORD`` environment variable (for automation) or prompted for without
echo; it is never accepted as a command-line argument (it would end up in the shell history and process list).
Use ``--promote`` to turn an existing employee into an administrator.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from sqlalchemy import select

from app.core.config import get_settings
from app.database.postgres import get_session_factory
from app.models.user import Role, User
from app.services import audit_service, user_service

MIN_LENGTH = 12


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create a DocuMind AI administrator.")
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", default="")
    parser.add_argument("--promote", action="store_true", help="promote an existing employee instead of creating one")
    args = parser.parse_args(argv)

    get_settings()  # fail early on a broken configuration
    session_factory = get_session_factory()
    with session_factory() as db:
        email = user_service.normalise_email(args.email)
        existing = db.scalar(select(User).where(User.email == email))

        if args.promote:
            if existing is None:
                print(f"No account with e-mail {email}.", file=sys.stderr)
                return 1
            existing.role = Role.ADMIN.value
            existing.token_version = (existing.token_version or 0) + 1  # sign out its old (employee) sessions
            db.commit()
            audit_service.record(db, "admin.promoted", existing, target_type="user", target_id=existing.id, target_label=email)
            print(f"{email} is now an administrator.")
            return 0

        if existing is not None:
            print(f"An account with e-mail {email} already exists. Use --promote to make it an administrator.", file=sys.stderr)
            return 1
        if not args.name.strip():
            print("--name is required when creating an account.", file=sys.stderr)
            return 1

        password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Password: ")
        if os.environ.get("ADMIN_PASSWORD") is None and getpass.getpass("Repeat password: ") != password:
            print("The passwords do not match.", file=sys.stderr)
            return 1
        if len(password) < MIN_LENGTH:
            print(f"Use at least {MIN_LENGTH} characters for an administrator password.", file=sys.stderr)
            return 1
        user = user_service.create_user(db, email, password, name=args.name.strip(), role=Role.ADMIN)
        audit_service.record(db, "admin.created", user, target_type="user", target_id=user.id, target_label=email)
        print(f"Administrator {email} created.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
