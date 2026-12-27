"""Runs migrations with the database address from DATABASE_URL."""

import os

from alembic import context
from sqlalchemy import create_engine, pool

import app.models  # noqa: F401 - loads every table
from app.core.config import get_settings
from app.core.database import Base


def run() -> None:
    url = os.environ.get("DATABASE_URL") or get_settings().database_url
    engine = create_engine(url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


run()
