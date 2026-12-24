"""Configure SQLite transactions, schema initialization, passwords and graph checkpoints."""

import sqlite3
from contextlib import closing, contextmanager
from functools import lru_cache
from pathlib import Path
from secrets import token_hex

from langgraph.checkpoint.sqlite import SqliteSaver
from passlib.context import CryptContext
from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from research_and_analyst.config.settings import Settings, get_settings
from research_and_analyst.database.models import ApplicationSecret, Base

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


@lru_cache(maxsize=4)
def session_factory(url: URL) -> sessionmaker:
    """Create a reusable SQLAlchemy session factory with SQLite transaction settings."""
    Path(url.database).parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        url, connect_args={"timeout": 30, "check_same_thread": False}
    )

    @event.listens_for(engine, "connect")
    def configure_sqlite(connection, _):
        connection.isolation_level = None
        connection.execute("PRAGMA foreign_keys=ON")

    @event.listens_for(engine, "begin")
    def begin_transaction(connection):
        # Serialize short application transactions, including read-modify-write operations.
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    return sessionmaker(bind=engine, expire_on_commit=False)


def initialize_database(settings: Settings):
    """Create missing tables and add columns required by existing databases."""
    sessions = session_factory(settings.sqlite_url())
    with sessions.kw["bind"].begin() as connection:
        Base.metadata.create_all(connection)
        # Existing SQLite databases predate editable research titles.
        if "title" not in {
            column["name"]
            for column in inspect(connection).get_columns("research_runs")
        }:
            connection.exec_driver_sql(
                "ALTER TABLE research_runs ADD COLUMN title VARCHAR(300)"
            )
        user_columns = {
            column["name"] for column in inspect(connection).get_columns("users")
        }
        if "email" not in user_columns:
            connection.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN email VARCHAR(254)"
            )
        if "photo" not in user_columns:
            connection.exec_driver_sql("ALTER TABLE users ADD COLUMN photo TEXT")
        report_columns = {
            column["name"]
            for column in inspect(connection).get_columns("report_versions")
        }
        if "approved_at" not in report_columns:
            connection.exec_driver_sql(
                "ALTER TABLE report_versions ADD COLUMN approved_at DATETIME"
            )
        if "evaluation_approved_at" not in report_columns:
            connection.exec_driver_sql(
                "ALTER TABLE report_versions ADD COLUMN evaluation_approved_at DATETIME"
            )
    return sessions


def load_jwt_signing_key(sessions) -> str:
    """Load the local signing key or create it once in a SQLite transaction."""
    with sessions.begin() as db:
        secret = db.get(ApplicationSecret, "jwt_signing_key")
        if secret is None:
            secret = ApplicationSecret(name="jwt_signing_key", value=token_hex(32))
            db.add(secret)
        return secret.value


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Check a plaintext password against its stored bcrypt hash."""
    return pwd_context.verify(plain_password, hashed_password)


@contextmanager
def sqlite_checkpointer(settings: Settings | None = None):
    """Open and initialize a LangGraph SQLite checkpoint saver."""
    config = settings or get_settings()
    config.checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(
        sqlite3.connect(config.checkpoint_path, timeout=30, check_same_thread=False)
    ) as conn:
        saver = SqliteSaver(conn)
        saver.setup()
        # Use rollback journaling for a single instance and its persistent volume.
        conn.execute("PRAGMA journal_mode=DELETE")
        yield saver
