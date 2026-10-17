from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta

import pytest

from app.tools.backup import backup, restore, sqlite_path


def _db(path, rows: int):
    with sqlite3.connect(path) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE IF NOT EXISTS t (x INTEGER)")
        conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    conn.close()


def _count(path) -> int:
    with sqlite3.connect(path) as conn:
        n = conn.execute("SELECT count(*) FROM t").fetchone()[0]
    conn.close()
    return n


def test_sqlite_path():
    assert str(sqlite_path("sqlite+aiosqlite:////data/sprechstunde.db")) in (
        "/data/sprechstunde.db",
        "\\data\\sprechstunde.db",
    )
    with pytest.raises(ValueError):
        sqlite_path("postgresql+asyncpg://u@h/db")
    with pytest.raises(ValueError):
        sqlite_path("sqlite+aiosqlite:///:memory:")


def test_backup_restore_round_trip_and_rotation(tmp_path):
    db = tmp_path / "app.db"
    _db(db, 5)
    out = tmp_path / "backups"
    start = datetime(2026, 10, 1, 3, 0, tzinfo=UTC)
    archives = [backup(db, out, keep=3, now=start + timedelta(days=d)) for d in range(5)]

    kept = sorted(p.name for p in out.glob("*.db.gz"))
    assert kept == [p.name for p in archives[-3:]]  # oldest ones rotated away
    assert archives[-1].name == "sprechstunde-20261005-030000.db.gz"

    _db(db, 10)  # the live database moves on
    previous = restore(archives[-1], db)
    assert _count(db) == 5
    assert previous is not None and _count(previous) == 15


def test_backup_refuses_missing_database(tmp_path):
    with pytest.raises(FileNotFoundError):
        backup(tmp_path / "missing.db", tmp_path / "out")
