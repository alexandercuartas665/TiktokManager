from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from .config import get_settings

settings = get_settings()


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    if not database_url.startswith("sqlite:///"):
        return

    db_path = database_url.removeprefix("sqlite:///")
    if db_path in {"", ":memory:"}:
        return

    parent_dir = Path(db_path).expanduser().parent
    parent_dir.mkdir(parents=True, exist_ok=True)


_ensure_sqlite_parent_dir(settings.database_url)

connect_args: dict[str, bool] = {}
if settings.database_url.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)
Base = declarative_base()


def get_session() -> Session:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def init_db() -> None:
    from . import models  # noqa: F401

    Base.metadata.create_all(bind=engine)
    _run_lightweight_migrations()


def _run_lightweight_migrations() -> None:
    if not settings.database_url.startswith("sqlite"):
        return

    statements = [
        "ALTER TABLE social_accounts ADD COLUMN refresh_token_encrypted TEXT",
        "ALTER TABLE social_accounts ADD COLUMN client_key VARCHAR(255)",
        "ALTER TABLE social_accounts ADD COLUMN client_secret_encrypted TEXT",
        "ALTER TABLE social_accounts ADD COLUMN oauth_redirect_uri VARCHAR(2000)",
        "ALTER TABLE social_accounts ADD COLUMN oauth_state VARCHAR(255)",
        "ALTER TABLE social_accounts ADD COLUMN oauth_code_verifier_encrypted TEXT",
        "ALTER TABLE social_accounts ADD COLUMN business_id VARCHAR(255)",
        "ALTER TABLE social_accounts ADD COLUMN oauth_scope VARCHAR(1000)",
        "ALTER TABLE social_accounts ADD COLUMN token_expires_at DATETIME",
    ]

    with engine.begin() as connection:
        existing = {
            row[1]
            for row in connection.execute(text("PRAGMA table_info('social_accounts')")).fetchall()
        }

        if not existing:
            return

        for statement in statements:
            column_name = statement.split("ADD COLUMN", maxsplit=1)[1].strip().split(" ", maxsplit=1)[0]
            if column_name in existing:
                continue
            connection.execute(text(statement))
