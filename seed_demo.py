"""Load a read-only public demo or produce SQL for an empty hosted database."""

import argparse
import re
import secrets
from pathlib import Path

from sqlalchemy import text

from database import engine
from demo_mode import DEMO_EMAIL, demo_password, is_demo_mode
from security import hash_password

ROOT = Path(__file__).resolve().parent
SEED_SQL = ROOT / "seed_demo.sql"


def write_console_sql(output: Path, password_hash: str, staff_hash: str) -> None:
    # Only bcrypt's restricted alphabet may be interpolated into console SQL.
    for value in (password_hash, staff_hash):
        if not re.fullmatch(r"\$2b\$[0-9]{2}\$[./A-Za-z0-9]{53}", value):
            raise ValueError("Invalid bcrypt hash")

    migrations = [
        path for path in sorted((ROOT / "migrations").glob("*.sql"))
        if int(path.name[:3]) not in {1, 2}
    ]
    with output.open("x", encoding="utf-8") as script:
        script.write("-- ClientFlow public demo. Run all statements on an empty database.\nBEGIN;\n")
        for migration in migrations:
            contents = migration.read_text(encoding="utf-8")
            # Use one transaction for the import. The timeout directive from
            # pg_dump is optional and unavailable on PostgreSQL before 17.
            contents = re.sub(r"^(?:BEGIN;|COMMIT;|SET transaction_timeout = 0;)\s*$", "", contents, flags=re.M)
            contents = contents.replace(
                "SELECT pg_catalog.set_config('search_path', '', false);",
                "SET LOCAL search_path TO public;",
            )
            script.write(f"\n{contents}\nSET LOCAL search_path TO public;\n")
        script.write(
            f"\nSET LOCAL clientflow.demo_password_hash = '{password_hash}';\n"
            f"SET LOCAL clientflow.demo_staff_hash = '{staff_hash}';\n"
        )
        script.write(SEED_SQL.read_text(encoding="utf-8"))
        script.write("\nCOMMIT;\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-sql", type=Path, help="Write a full schema and demo data SQL file")
    args = parser.parse_args()

    if not args.write_sql and not is_demo_mode():
        parser.error("Set DEMO_MODE=true before seeding a database")
    password_hash = hash_password(demo_password())
    staff_hash = hash_password(secrets.token_urlsafe(32))

    if args.write_sql:
        write_console_sql(args.write_sql, password_hash, staff_hash)
        print(f"SQL script written to {args.write_sql}")
        return

    with engine.begin() as connection:
        connection.execute(
            text("SELECT set_config('clientflow.demo_password_hash', :login, true), "
                 "set_config('clientflow.demo_staff_hash', :staff, true)"),
            {"login": password_hash, "staff": staff_hash},
        )
        connection.exec_driver_sql(SEED_SQL.read_text(encoding="utf-8"))
    print(f"Public demo created. Login: {DEMO_EMAIL}")


if __name__ == "__main__":
    main()
