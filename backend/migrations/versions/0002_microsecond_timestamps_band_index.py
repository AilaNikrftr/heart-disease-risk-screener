"""Microsecond timestamps on MySQL and an index on band.

MySQL's plain DATETIME drops fractional seconds, so two screenings saved in the
same second tie on created_at. DATETIME(6) keeps microseconds. SQLite stores
timestamps as text with microseconds already, so only the index applies there.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().dialect.name == "mysql":
        op.alter_column(
            "screenings",
            "created_at",
            type_=mysql.DATETIME(fsp=6),
            existing_type=mysql.DATETIME(),
            existing_nullable=False,
        )
    op.create_index("ix_screenings_band", "screenings", ["band"])


def downgrade() -> None:
    op.drop_index("ix_screenings_band", table_name="screenings")
    if op.get_bind().dialect.name == "mysql":
        op.alter_column(
            "screenings",
            "created_at",
            type_=mysql.DATETIME(),
            existing_type=mysql.DATETIME(fsp=6),
            existing_nullable=False,
        )
