"""Alembic environment.

Two entry points:
- the app (`init_db`) passes its own connection in `config.attributes["connection"]`;
- the CLI (`alembic revision --autogenerate`, `alembic upgrade head`) connects to
  `DATABASE_URL` from the app settings.

`render_as_batch` makes ALTER TABLE work on SQLite (copy, alter, swap).
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

from app.db.tables import Base

target_metadata = Base.metadata


def run_on(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        render_as_batch=True,
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_from_settings() -> None:
    from app.core.config import get_settings
    from app.db.engine import create_engine

    engine = create_engine(get_settings().database_url)
    async with engine.begin() as conn:
        await conn.run_sync(run_on)
    await engine.dispose()


config = context.config
connection = config.attributes.get("connection")
if connection is not None:
    run_on(connection)
else:
    if config.config_file_name:
        fileConfig(config.config_file_name)
    asyncio.run(run_from_settings())
