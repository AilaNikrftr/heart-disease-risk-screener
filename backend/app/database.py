"""Storage for past screenings: SQLite by default, MySQL 8 in production.

The schema is owned by Alembic migrations (``backend/migrations``), not by
``create_all``, so the same versioned steps run on every database.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import JSON, DateTime, Float, Integer, String, create_engine, inspect
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.types import TypeDecorator

MIGRATIONS_DIR = Path(__file__).resolve().parent.parent / "migrations"
# The revision whose schema matches what the old create_all() built.
BASELINE_REVISION = "0001"


class UTCDateTime(TypeDecorator):
    """Stores timestamps as naive UTC and gives them back timezone-aware.

    MySQL's DATETIME has no timezone and SQLite stores text, so a value written
    as 10:00+02:00 would read back as a naive 10:00 on both. Converting to UTC
    on the way in and tagging UTC on the way out keeps reads correct and keeps
    ORDER BY created_at meaningful across clients in different timezones.
    """

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "mysql":
            # fsp=6 keeps microseconds; plain DATETIME rounds to whole seconds,
            # which makes "newest first" ambiguous for screenings saved together.
            return dialect.type_descriptor(mysql.DATETIME(fsp=6))
        return dialect.type_descriptor(DateTime())

    def process_bind_param(self, value: datetime | None, dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("created_at must be timezone-aware")
        return value.astimezone(timezone.utc).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect) -> datetime | None:
        return None if value is None else value.replace(tzinfo=timezone.utc)


class Base(DeclarativeBase):
    pass


class Screening(Base):
    __tablename__ = "screenings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=lambda: datetime.now(timezone.utc), index=True
    )
    answers: Mapped[dict] = mapped_column(JSON)
    score: Mapped[float] = mapped_column(Float)
    band: Mapped[str] = mapped_column(String(16), index=True)
    top_factors: Mapped[list] = mapped_column(JSON, default=list)


def make_engine(database_url: str) -> Engine:
    if database_url.startswith("sqlite"):
        return create_engine(database_url, connect_args={"check_same_thread": False})
    # MySQL closes idle connections after wait_timeout (8 h by default). Without
    # pre_ping and recycle, the first request after a quiet night fails with
    # "MySQL server has gone away".
    return create_engine(database_url, pool_pre_ping=True, pool_recycle=3600)


def alembic_config(database_url: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    # ConfigParser treats % as interpolation; URL-encoded passwords contain it.
    cfg.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    return cfg


def migrate(engine: Engine, revision: str = "head") -> None:
    """Bring the database to ``revision``.

    A database created by the old create_all() has the screenings table but no
    alembic_version row; it gets stamped at the baseline first so the upgrade
    doesn't try to create the table again.
    """
    cfg = alembic_config(engine.url.render_as_string(hide_password=False))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        tables = set(inspect(conn).get_table_names())
        if "screenings" in tables and "alembic_version" not in tables:
            command.stamp(cfg, BASELINE_REVISION)
        command.upgrade(cfg, revision)


def make_sessionmaker(database_url: str) -> tuple[Engine, sessionmaker]:
    engine = make_engine(database_url)
    migrate(engine)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)
