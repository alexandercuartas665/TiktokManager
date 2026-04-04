import json
import os
from pathlib import Path
from urllib.parse import quote_plus

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, declarative_base, sessionmaker

from .config import get_settings

settings = get_settings()


def _build_database_url_from_json(config_file: str) -> str | None:
    config_path = Path(config_file).expanduser()
    if not config_path.exists():
        return None

    try:
        payload = json.loads(config_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None

    if not isinstance(payload, dict):
        return None

    active = str(payload.get("active") or "sqlite").strip().lower()
    if active in {"postgres", "postgresql"}:
        postgres = payload.get("postgres")
        if not isinstance(postgres, dict):
            return None
        direct_url = str(postgres.get("url") or "").strip()
        if direct_url:
            return direct_url

        host = str(postgres.get("host") or "localhost").strip()
        port = int(postgres.get("port") or 5432)
        database = str(postgres.get("database") or "").strip()
        user = str(postgres.get("user") or "").strip()
        password = str(postgres.get("password") or "").strip()
        if not database or not user:
            return None
        driver = str(postgres.get("driver") or "postgresql+psycopg2").strip()
        password_safe = quote_plus(password)
        return f"{driver}://{user}:{password_safe}@{host}:{port}/{database}"

    sqlite = payload.get("sqlite")
    if isinstance(sqlite, dict):
        direct_url = str(sqlite.get("url") or "").strip()
        if direct_url:
            return direct_url
        db_path = str(sqlite.get("path") or "./data/redcontact_business_v2.db").strip()
        if db_path.startswith("sqlite:///"):
            return db_path
        return f"sqlite:///{db_path}"
    return "sqlite:///./data/redcontact_business_v2.db"


def _resolve_database_url() -> str:
    explicit_env_url = (os.getenv("DATABASE_URL") or "").strip()
    if explicit_env_url:
        return explicit_env_url

    if settings.database_config_enabled:
        from_json = _build_database_url_from_json(settings.database_config_file)
        if from_json:
            return from_json

    fallback = (settings.database_url or "").strip()
    if fallback:
        return fallback
    return "sqlite:///./data/redcontact_business_v2.db"


ACTIVE_DATABASE_URL = _resolve_database_url()


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    if not database_url.startswith("sqlite:///"):
        return

    db_path = database_url.removeprefix("sqlite:///")
    if db_path in {"", ":memory:"}:
        return

    parent_dir = Path(db_path).expanduser().parent
    parent_dir.mkdir(parents=True, exist_ok=True)


_ensure_sqlite_parent_dir(ACTIVE_DATABASE_URL)

connect_args: dict[str, bool] = {}
if ACTIVE_DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}

engine = create_engine(ACTIVE_DATABASE_URL, connect_args=connect_args, future=True)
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
    if not ACTIVE_DATABASE_URL.startswith("sqlite"):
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
