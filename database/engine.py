"""Database engine configuration and session management with SQLite foreign keys enabled."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Generator

from sqlalchemy import create_engine, event
from sqlalchemy import inspect as sqlalchemy_inspect
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, declarative_base, scoped_session, sessionmaker

from config.settings import PROJECT_ROOT

Base = declarative_base()

DEFAULT_DB_REL_PATH = Path("data") / "inspection_desk.db"


@event.listens_for(Engine, "connect")
def _set_sqlite_pragma(dbapi_connection, connection_record):
    """Ensure SQLite foreign key constraints are enforced on every connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON;")
    cursor.close()


def get_database_url(db_path: Path | str | None = None) -> str:
    """Return standard SQLite URL for the specified or default file path."""
    if db_path is None:
        db_path = os.environ.get("GARMENT_DATABASE_URL") or None
    if db_path is None:
        target = PROJECT_ROOT / DEFAULT_DB_REL_PATH
    elif isinstance(db_path, str) and (db_path.startswith("sqlite:") or db_path == ":memory:"):
        return db_path if db_path.startswith("sqlite:") else f"sqlite:///{db_path}"
    else:
        target = Path(db_path)
        if not target.is_absolute():
            target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{target.as_posix()}"


def build_engine(db_url: str | None = None, echo: bool = False) -> Engine:
    """Create a new SQLAlchemy engine configured for SQLite."""
    url = db_url or get_database_url()
    return create_engine(
        url,
        echo=echo,
        connect_args={"check_same_thread": False},
        future=True,
    )


# Default application-wide engine and sessionmaker
_CURRENT_ENGINE: Engine | None = None
_SESSION_FACTORY: sessionmaker[Session] | None = None


def get_engine(db_url: str | None = None) -> Engine:
    """Retrieve or initialize the active SQLAlchemy Engine."""
    global _CURRENT_ENGINE, _SESSION_FACTORY
    if _CURRENT_ENGINE is None or db_url is not None:
        engine = build_engine(db_url)
        if db_url is None:
            _CURRENT_ENGINE = engine
            _SESSION_FACTORY = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
            return _CURRENT_ENGINE
        return engine
    return _CURRENT_ENGINE


def get_session_factory(engine: Engine | None = None) -> sessionmaker[Session]:
    """Retrieve session factory bound to the active or supplied engine."""
    global _SESSION_FACTORY
    eng = engine or get_engine()
    if _SESSION_FACTORY is None or engine is not None:
        factory = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
        if engine is None:
            _SESSION_FACTORY = factory
        return factory
    return _SESSION_FACTORY


@contextmanager
def get_db_session(engine: Engine | None = None) -> Generator[Session, None, None]:
    """Provide a transactional database session scope."""
    factory = get_session_factory(engine)
    session: Session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(engine: Engine | None = None) -> None:
    """Create all registered database tables if they do not exist."""
    # Import models to ensure registration on Base.metadata
    import database.models  # noqa: F401

    eng = engine or get_engine()
    Base.metadata.create_all(bind=eng)
    # Safe additive migration: preserve existing inspection history and label
    # pre-migration numeric measurements as cm (their historical storage unit).
    inspector = sqlalchemy_inspect(eng)
    if "inspection_measurements" in inspector.get_table_names():
        columns = {column["name"] for column in inspector.get_columns("inspection_measurements")}
        if "unit" not in columns:
            with eng.begin() as connection:
                connection.execute(text("ALTER TABLE inspection_measurements ADD COLUMN unit VARCHAR(16) NOT NULL DEFAULT 'cm'"))
    # Additive metadata migrations for Day 3. Existing rows keep their prior values.
    migrations = {
        "product_variants": {"reference_image_path": "VARCHAR(256)"},
        "inspections": {
            "inspection_session_id": "INTEGER REFERENCES inspection_sessions(id) ON DELETE SET NULL",
            "source_type": "VARCHAR(32) NOT NULL DEFAULT 'unknown'",
            "captured_at": "DATETIME",
            "processing_seconds": "FLOAT",
            "station_id": "INTEGER REFERENCES inspection_stations(id) ON DELETE SET NULL",
            "station_calibration_profile_id": "INTEGER REFERENCES station_calibration_profiles(id) ON DELETE SET NULL",
        },
        "accuracy_samples": {
            "signed_error_cm": "FLOAT",
            "measurement_source": "VARCHAR(16) NOT NULL DEFAULT 'AUTO'",
            "station_calibration_profile_id": "INTEGER REFERENCES station_calibration_profiles(id) ON DELETE SET NULL",
            "trial_group": "VARCHAR(64)",
        },
        "station_calibration_profiles": {
            "physical_verification_status": "VARCHAR(32) NOT NULL DEFAULT 'NOT_PHYSICALLY_VERIFIED'",
            "profile_status": "VARCHAR(32) NOT NULL DEFAULT 'UNVERIFIED'",
        },
        "inspection_sessions": {"demo_pixels_per_cm": "FLOAT"},
        "calibration_verification_events": {
            "verification_type": "VARCHAR(32) NOT NULL DEFAULT 'OPERATOR_ACKNOWLEDGMENT'",
            "reference_width_cm": "FLOAT",
            "reference_height_cm": "FLOAT",
            "measured_width_cm": "FLOAT",
            "measured_height_cm": "FLOAT",
            "max_error_cm": "FLOAT",
            "threshold_cm": "FLOAT",
        },
    }
    inspector = sqlalchemy_inspect(eng)
    with eng.begin() as connection:
        for table, columns_to_add in migrations.items():
            if table not in inspector.get_table_names():
                continue
            existing_columns = {column["name"] for column in inspector.get_columns(table)}
            for column, sql_type in columns_to_add.items():
                if column not in existing_columns:
                    connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
