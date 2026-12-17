from __future__ import annotations

import multiprocessing
import sqlite3
from pathlib import Path

import pytest

from anvil.core import db
from anvil.core.db import Migration, MigrationError


def test_open_sets_wal_busy_timeout_and_foreign_keys(tmp_path: Path) -> None:
    conn = db.open_db(tmp_path / "a.db")
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == db.BUSY_TIMEOUT_MS
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_bundled_migrations_apply_once(tmp_path: Path) -> None:
    conn = db.open_db(tmp_path / "a.db")
    first = db.migrate(conn)
    assert [m.version for m in first] == list(range(1, len(first) + 1))
    assert db.migrate(conn) == []
    version = conn.execute("SELECT value FROM meta WHERE key = 'board_version'").fetchone()
    assert version[0] == "0"


def test_a_failing_migration_leaves_nothing_behind(tmp_path: Path) -> None:
    conn = db.open_db(tmp_path / "a.db")
    broken = [Migration(1, "ok", "CREATE TABLE a (x INT);"),
              Migration(2, "bad", "CREATE TABLE b (x INT);\nINSERT INTO nowhere VALUES (1);")]
    with pytest.raises(sqlite3.OperationalError):
        db.migrate(conn, broken)
    assert db.applied_versions(conn) == [1]
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "b" not in tables


def test_a_gap_in_numbering_is_refused() -> None:
    with pytest.raises(MigrationError, match="0003 found where 0002"):
        db.check_sequence([Migration(1, "a", ""), Migration(3, "c", "")])


def test_a_database_from_newer_code_is_refused(tmp_path: Path) -> None:
    conn = db.open_db(tmp_path / "a.db")
    db.migrate(conn, [Migration(1, "a", "CREATE TABLE a (x INT);"),
                      Migration(2, "b", "CREATE TABLE b (x INT);")])
    with pytest.raises(MigrationError, match="newer Anvil"):
        db.pending(conn, [Migration(1, "a", "")])


def insert_then_fail(conn: sqlite3.Connection) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO t VALUES (1)")
        raise RuntimeError("boom")


def test_transaction_rolls_back_on_error(tmp_path: Path) -> None:
    conn = db.open_db(tmp_path / "a.db")
    conn.execute("CREATE TABLE t (x INT)")
    with pytest.raises(RuntimeError):
        insert_then_fail(conn)
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 0


def test_split_statements_keeps_semicolons_inside_strings() -> None:
    sql = "-- note\nCREATE TABLE t (x TEXT);\nINSERT INTO t VALUES ('a;b');\n"
    assert db.split_statements(sql) == ["CREATE TABLE t (x TEXT);",
                                        "INSERT INTO t VALUES ('a;b');"]


def test_split_statements_refuses_an_unterminated_one() -> None:
    with pytest.raises(MigrationError, match="unterminated"):
        db.split_statements("CREATE TABLE t (x INT)")


def _open_and_migrate(target: str) -> int:
    conn = db.open_db(Path(target))
    try:
        db.migrate(conn)
        return len(db.applied_versions(conn))
    finally:
        conn.close()


def test_concurrent_first_opens_of_a_fresh_database_all_succeed(tmp_path: Path) -> None:
    target = str(tmp_path / "fresh" / "anvil.db")
    context = multiprocessing.get_context("spawn")
    with context.Pool(6) as pool:
        counts = pool.map(_open_and_migrate, [target] * 6)
    assert counts == [len(db.bundled_migrations())] * 6
