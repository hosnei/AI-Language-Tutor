"""SQLite backups, safe while the app is running.

    python -m app.tools.backup                    # new backup in <DATA_DIR>/backups, keep 14
    python -m app.tools.backup --keep 30
    python -m app.tools.backup restore FILE.db.gz  # only while the app is stopped

A backup uses SQLite's online backup API (a consistent snapshot even mid-write),
checks the copy's integrity, then gzips it as `sprechstunde-YYYYMMDD-HHMMSS.db.gz`.
"""

from __future__ import annotations

import argparse
import gzip
import shutil
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import get_settings

PREFIX = "sprechstunde-"
SUFFIX = ".db.gz"


def sqlite_path(database_url: str) -> Path:
    if not database_url.startswith("sqlite") or ":///" not in database_url:
        raise ValueError("backups only support a SQLite file database")
    path = database_url.split(":///", 1)[1]
    if ":memory:" in path:
        raise ValueError("backups only support a SQLite file database")
    return Path(path)


def _check(db: Path) -> None:
    with sqlite3.connect(db) as conn:
        result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    if result != "ok":
        raise RuntimeError(f"integrity check failed for {db}: {result}")


def backup(db: Path, out_dir: Path, keep: int = 14, now: datetime | None = None) -> Path:
    if not db.is_file():
        raise FileNotFoundError(db)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    target = out_dir / f"{PREFIX}{stamp}{SUFFIX}"

    with tempfile.TemporaryDirectory(dir=out_dir) as tmp:
        copy = Path(tmp) / "copy.db"
        source = sqlite3.connect(db)
        dest = sqlite3.connect(copy)
        try:
            source.backup(dest)
        finally:
            dest.close()
            source.close()
        _check(copy)
        partial = Path(tmp) / "partial.gz"
        with copy.open("rb") as raw, gzip.open(partial, "wb", compresslevel=6) as packed:
            shutil.copyfileobj(raw, packed)
        partial.replace(target)

    for old in sorted(out_dir.glob(f"{PREFIX}*{SUFFIX}"))[:-keep] if keep > 0 else []:
        old.unlink()
    return target


def restore(archive: Path, db: Path) -> Path | None:
    """Replace the database with a backup. The previous file is kept next to it."""
    if not archive.is_file():
        raise FileNotFoundError(archive)
    db.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=db.parent) as tmp:
        copy = Path(tmp) / "restored.db"
        with gzip.open(archive, "rb") as packed, copy.open("wb") as raw:
            shutil.copyfileobj(packed, raw)
        _check(copy)
        previous = None
        if db.exists():
            previous = db.with_name(f"{db.name}.before-restore")
            db.replace(previous)
        for extra in ("-wal", "-shm"):  # belong to the replaced database
            db.with_name(db.name + extra).unlink(missing_ok=True)
        copy.replace(db)
    return previous


def main(argv: list[str] | None = None) -> int:
    settings = get_settings()
    parser = argparse.ArgumentParser(prog="python -m app.tools.backup", description=__doc__)
    parser.add_argument("action", nargs="?", choices=["backup", "restore"], default="backup")
    parser.add_argument("file", nargs="?", type=Path, help="archive to restore")
    parser.add_argument("--dir", type=Path, default=settings.data_dir / "backups")
    parser.add_argument("--keep", type=int, default=14, help="backups to keep (0 = all)")
    args = parser.parse_args(argv)

    db = sqlite_path(settings.database_url)
    if args.action == "restore":
        if args.file is None:
            parser.error("restore needs the archive to restore")
        previous = restore(args.file, db)
        print(
            f"restored {args.file} -> {db}"
            + (f" (previous kept as {previous})" if previous else "")
        )
    else:
        target = backup(db, args.dir, args.keep)
        print(f"backup {target} ({target.stat().st_size // 1024} KiB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
