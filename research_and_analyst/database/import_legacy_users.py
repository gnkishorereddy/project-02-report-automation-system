import argparse
import sqlite3
from pathlib import Path

from sqlalchemy.dialects.sqlite import insert

from research_and_analyst.config.settings import get_settings
from research_and_analyst.database.db_config import initialize_database
from research_and_analyst.database.models import User


def import_users(path: Path) -> int:
    uri = path.resolve().as_uri() + "?mode=ro"
    source = sqlite3.connect(uri, uri=True)
    imported = 0
    try:
        with initialize_database(get_settings()).begin() as db:
            for username, hashed in source.execute(
                "SELECT username, password FROM users"
            ):
                if (
                    not isinstance(username, str)
                    or not username
                    or len(username) > 120
                    or not isinstance(hashed, str)
                    or not hashed.startswith(("$2a$", "$2b$", "$2y$"))
                ):
                    continue
                statement = insert(User).values(username=username, password=hashed)
                result = db.execute(
                    statement.on_conflict_do_nothing(index_elements=["username"])
                )
                imported += result.rowcount
    finally:
        source.close()
    return imported


def main():
    parser = argparse.ArgumentParser(
        description="Copy legacy account hashes into the research SQLite database."
    )
    parser.add_argument("sqlite_file", type=Path)
    args = parser.parse_args()
    print(f"Imported {import_users(args.sqlite_file)} accounts.")


if __name__ == "__main__":
    main()
