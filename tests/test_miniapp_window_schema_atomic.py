"""Window schema installation must never expose a partial fence."""
import sqlite3

import pytest

from app.capsule_registry import CapsuleRegistry
from app.miniapp_admission import verify_current_schema
from app import miniapp_window_owner as window
from tests.test_miniapp_window_owner import pending, reserve

pytest_plugins = ("tests.test_miniapp_admission",)


def window_objects(db):
    return db.execute("SELECT name,type,sql FROM sqlite_master WHERE name GLOB 'miniapp_window_*' ORDER BY name").fetchall()


def test_window_constructor_schema_visibility(store):
    r, _, a, users = store
    _, key = pending(a, users[0])
    observer = CapsuleRegistry(r.root)
    seen = []
    def trace(sql):
        if sql.lstrip().startswith(("CREATE UNIQUE INDEX", "CREATE TRIGGER")):
            try:
                seen.append((verify_current_schema(observer.db), len(window_objects(observer.db))))
            except PermissionError:
                seen.append((False, -1))
    try:
        r.db.set_trace_callback(trace)
        w = window.WindowOwner(a, verify_stopped=lambda _: True)
        assert seen == [(True, 0), (True, 0)]
        assert len(window_objects(observer.db)) == 3
        assert verify_current_schema(observer.db, integrity=True)
        assert reserve(w, key, users[0])["browser_launch_authorized"] is False
    finally:
        r.db.set_trace_callback(None)
        observer.close()


@pytest.mark.parametrize("after", [1, 2, 3])
def test_partial_window_installation_rolls_back(store, monkeypatch, after):
    r, _, a, _ = store
    original = window.WINDOW_DDL
    statements = []
    buf = ""
    for line in original.splitlines(True):
        buf += line
        if sqlite3.complete_statement(buf):
            statements.append(buf)
            buf = ""
    assert len(statements) == 3 and not buf.strip()
    def fail(db):
        assert db.in_transaction
        for sql in statements[:after]:
            db.execute(sql)
        raise RuntimeError("injected schema installation failure")
    monkeypatch.setattr(window, "create_window_schema_in_transaction", fail)
    with pytest.raises(RuntimeError, match="injected"):
        window.WindowOwner(a, verify_stopped=lambda _: True)
    assert not r.db.in_transaction
    assert not window_objects(r.db)
    assert verify_current_schema(r.db, integrity=True)


def test_post_install_schema_verification_rolls_back(store, monkeypatch):
    r, _, a, _ = store
    original = window.create_window_schema_in_transaction
    def wrong(db):
        original(db)
        db.execute("CREATE TABLE miniapp_unrecognized(x INTEGER)")
    monkeypatch.setattr(window, "create_window_schema_in_transaction", wrong)
    with pytest.raises(PermissionError, match="Unrecognized"):
        window.WindowOwner(a, verify_stopped=lambda _: True)
    assert not r.db.in_transaction
    assert not window_objects(r.db)
    assert verify_current_schema(r.db, integrity=True)


def test_unknown_schema_not_repaired(store):
    r, _, a, _ = store
    r.db.execute("CREATE TABLE miniapp_unrecognized(x INTEGER)")
    with pytest.raises(PermissionError, match="Unrecognized"):
        window.WindowOwner(a, verify_stopped=lambda _: True)
    assert not window_objects(r.db)
    assert not r.db.in_transaction


def test_existing_transaction_not_committed_or_rolled_back(store):
    r, _, a, _ = store
    r.db.execute("BEGIN IMMEDIATE")
    try:
        with pytest.raises(sqlite3.OperationalError):
            window.WindowOwner(a, verify_stopped=lambda _: True)
        assert r.db.in_transaction
        assert not window_objects(r.db)
    finally:
        r.db.execute("ROLLBACK")


def test_window_constructor_preserves_busy_timeout(store):
    r, _, a, _ = store
    timeout = r.db.execute("PRAGMA busy_timeout").fetchone()[0]
    window.WindowOwner(a, verify_stopped=lambda _: True)
    assert r.db.execute("PRAGMA busy_timeout").fetchone()[0] == timeout == 1000
    assert not r.db.in_transaction
