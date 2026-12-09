"""Migrations and storage behaviour. Runs on SQLite everywhere and on MySQL 8
when TEST_MYSQL_URL is set (the backend-mysql CI job)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import JSON, Column, DateTime, Float, Integer, MetaData, String, Table, inspect, select, text

from app.database import Screening, make_engine, make_sessionmaker, migrate


def table_state(engine):
    insp = inspect(engine)
    tables = set(insp.get_table_names())
    indexes = {i["name"] for i in insp.get_indexes("screenings")} if "screenings" in tables else set()
    return tables, indexes


def current_revision(engine) -> str | None:
    with engine.connect() as conn:
        return conn.execute(text("SELECT version_num FROM alembic_version")).scalar()


def test_migrations_build_the_schema(database_url):
    engine, _ = make_sessionmaker(database_url)
    tables, indexes = table_state(engine)
    assert {"screenings", "alembic_version"} <= tables
    assert {"ix_screenings_created_at", "ix_screenings_band"} <= indexes
    assert current_revision(engine) == "0002"


def test_migrating_twice_is_a_no_op(database_url):
    engine, _ = make_sessionmaker(database_url)
    migrate(engine)
    assert current_revision(engine) == "0002"


def test_downgrade_to_base_removes_the_table_and_upgrade_restores_it(database_url):
    engine = make_engine(database_url)
    migrate(engine)
    migrate_down(engine, "base")
    tables, _ = table_state(engine)
    assert "screenings" not in tables
    migrate(engine)
    assert current_revision(engine) == "0002"


def migrate_down(engine, revision: str) -> None:
    from alembic import command

    from app.database import alembic_config

    cfg = alembic_config(engine.url.render_as_string(hide_password=False))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, revision)


def test_a_database_from_create_all_is_adopted_not_recreated(database_url):
    """Databases made before migrations existed have the table but no
    alembic_version. Their rows must survive the switch."""
    engine = make_engine(database_url)
    legacy = MetaData()
    Table(
        "screenings",
        legacy,
        Column("id", Integer, primary_key=True),
        Column("created_at", DateTime(timezone=True), index=True, nullable=False),
        Column("answers", JSON, nullable=False),
        Column("score", Float, nullable=False),
        Column("band", String(16), nullable=False),
        Column("top_factors", JSON, nullable=False),
    )
    legacy.create_all(engine)
    with engine.begin() as conn:
        conn.execute(
            legacy.tables["screenings"].insert(),
            {
                "created_at": datetime(2026, 11, 1, 9, 30),
                "answers": {"age": 50},
                "score": 0.2,
                "band": "low",
                "top_factors": [],
            },
        )

    _, Session = make_sessionmaker(database_url)
    assert current_revision(engine) == "0002"
    with Session() as s:
        row = s.scalars(select(Screening)).one()
    assert row.answers == {"age": 50}
    assert row.created_at == datetime(2026, 11, 1, 9, 30, tzinfo=timezone.utc)


def test_timestamps_come_back_timezone_aware_in_utc(database_url):
    _, Session = make_sessionmaker(database_url)
    toronto = timezone(timedelta(hours=-5))
    written = datetime(2026, 12, 8, 21, 15, 30, 123456, tzinfo=toronto)
    with Session() as s:
        s.add(Screening(created_at=written, answers={}, score=0.1, band="low", top_factors=[]))
        s.commit()
    with Session() as s:
        row = s.scalars(select(Screening)).one()
    assert row.created_at.tzinfo == timezone.utc
    assert row.created_at == written  # same instant, microseconds kept
    assert row.created_at.hour == 2  # 21:15 at UTC-5 is 02:15 UTC the next day


def test_naive_timestamps_are_refused(database_url):
    _, Session = make_sessionmaker(database_url)
    with Session() as s:
        s.add(Screening(created_at=datetime(2026, 12, 8), answers={}, score=0.1, band="low", top_factors=[]))
        with pytest.raises(Exception, match="timezone-aware"):
            s.commit()


def test_json_columns_round_trip(database_url):
    _, Session = make_sessionmaker(database_url)
    answers = {"age": 61, "sex": "female", "current_smoker": True, "bmi": 27.5}
    factors = [{"feature": "age", "contribution": 0.31}]
    with Session() as s:
        s.add(Screening(answers=answers, score=0.42, band="moderate", top_factors=factors))
        s.commit()
    with Session() as s:
        row = s.scalars(select(Screening)).one()
    assert row.answers == answers
    assert row.top_factors == factors


def test_same_second_saves_keep_their_order(database_url):
    """Needs microsecond timestamps: on MySQL that's migration 0002's DATETIME(6)."""
    _, Session = make_sessionmaker(database_url)
    base = datetime(2026, 12, 8, 12, 0, 0, tzinfo=timezone.utc)
    with Session() as s:
        for i, us in enumerate([300, 100, 200]):
            s.add(
                Screening(
                    created_at=base + timedelta(microseconds=us),
                    answers={"n": i},
                    score=0.1,
                    band="low",
                    top_factors=[],
                )
            )
        s.commit()
    with Session() as s:
        order = [r.answers["n"] for r in s.scalars(select(Screening).order_by(Screening.created_at))]
    assert order == [1, 2, 0]


def test_mysql_engine_recovers_dropped_connections():
    engine = make_engine("mysql+pymysql://u:p@localhost/db")
    assert engine.pool._pre_ping is True
    assert engine.pool._recycle == 3600
