"""Schema migrations: the database the app migrates to must match `tables.py` exactly.

If you change a table and this fails, add a migration: `make migration m="what changed"`.
"""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import inspect, text

from app.db.engine import alembic_config, create_engine, init_db
from app.db.tables import Base, SessionRow, TurnRow


def _url(tmp_path) -> str:
    return f"sqlite+aiosqlite:///{tmp_path}/m.db"


def _diff(conn) -> list:
    context = MigrationContext.configure(conn, opts={"compare_type": True})
    return compare_metadata(context, Base.metadata)


def _head() -> str:
    return ScriptDirectory.from_config(alembic_config()).get_current_head()


async def _version(engine) -> str:
    async with engine.connect() as conn:
        return (await conn.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()


def test_single_head():
    heads = ScriptDirectory.from_config(alembic_config()).get_heads()
    assert len(heads) == 1, f"several migration heads, merge them: {heads}"


async def test_fresh_database_matches_models(tmp_path):
    engine = create_engine(_url(tmp_path))
    await init_db(engine)
    async with engine.connect() as conn:
        diff = await conn.run_sync(_diff)
    assert diff == [], f"tables.py and the migrations differ, add a migration: {diff}"
    assert await _version(engine) == _head()
    await engine.dispose()


async def test_init_is_idempotent(tmp_path):
    engine = create_engine(_url(tmp_path))
    await init_db(engine)
    await init_db(engine)
    assert await _version(engine) == _head()
    await engine.dispose()


async def test_database_from_before_migrations_is_upgraded_in_place(tmp_path):
    """A database made by the old `create_all`, before the journey tables existed."""
    engine = create_engine(_url(tmp_path))
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[SessionRow.__table__, TurnRow.__table__]
        )
        await conn.execute(
            text(
                "INSERT INTO sessions (id, learner_id, scenario_id, level, explain_lang, status,"
                " created_at, updated_at) VALUES ('s1', 'l1', 'sich-vorstellen', 'A1', 'fr',"
                " 'active', '2026-10-01', '2026-10-01')"
            )
        )

    await init_db(engine)

    async with engine.connect() as conn:
        tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
        diff = await conn.run_sync(_diff)
        kept = (await conn.execute(text("SELECT count(*) FROM sessions"))).scalar_one()
    assert {"users", "evaluations", "review_cards", "alembic_version"} <= tables
    assert diff == []
    assert kept == 1
    assert await _version(engine) == _head()
    await engine.dispose()
