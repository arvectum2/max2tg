"""Offline owner-link tests using real independent SQLite connections."""
import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane


@pytest.fixture
def registry(tmp_path):
    r=CapsuleRegistry(tmp_path/'registry')
    try:yield r,TelegramControlPlane(r)
    finally:r.close()


def test_claim_single_use_and_no_raw_storage(registry):
    r,p=registry;user=r.create_account();code=p.generate_claim(user)
    row=r.db.execute('SELECT * FROM tg_claims').fetchone()
    assert row['code_hash']==hashlib.sha256(code.encode()).hexdigest()
    assert code not in tuple(row)
    assert p.claim_owner(111,code)==user
    assert p.owner(111)==user
    for actor in (111,222):
        with pytest.raises(ValueError):p.claim_owner(actor,code)
    assert p.owner(222) is None


@pytest.mark.parametrize('actors',[(111,111),(111,222)])
def test_concurrent_claim_has_exactly_one_success(registry,actors):
    r,p=registry;user=r.create_account();code=p.generate_claim(user)
    barrier=Barrier(2)
    def attempt(actor):
        other=CapsuleRegistry(r.root)
        try:
            plane=TelegramControlPlane(other)
            barrier.wait(timeout=5)
            try:return actor,plane.claim_owner(actor,code)
            except ValueError:return actor,None
        finally:other.close()
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,actors))
    winners=[actor for actor,result in results if result==user]
    assert len(winners)==1 and p.owner(winners[0])==user
    assert r.db.execute('SELECT COUNT(*) FROM tg_owners').fetchone()[0]==1
    assert r.db.execute('SELECT consumed_at FROM tg_claims').fetchone()[0] is not None


def test_insert_failure_rolls_back_consumption(registry):
    r,p=registry;user=r.create_account();code=p.generate_claim(user)
    r.db.execute("CREATE TRIGGER injected_abort BEFORE INSERT ON tg_owners BEGIN SELECT RAISE(ABORT,'synthetic failure'); END")
    with pytest.raises(sqlite3.IntegrityError):p.claim_owner(111,code)
    assert p.owner(111) is None
    assert r.db.execute('SELECT consumed_at FROM tg_claims').fetchone()[0] is None
    r.db.execute('DROP TRIGGER injected_abort')
    assert p.claim_owner(111,code)==user


def test_conflicting_owner_does_not_consume_claim(registry):
    r,p=registry;one=r.create_account();two=r.create_account()
    assert p.claim_owner(111,p.generate_claim(one))==one
    code=p.generate_claim(two)
    with pytest.raises(PermissionError):p.claim_owner(111,code)
    assert p.claim_owner(222,code)==two
    assert p.owner(111)==one and p.owner(222)==two


def test_expiry_is_checked_inside_write_transaction(registry,monkeypatch):
    r,p=registry;user=r.create_account();code=p.generate_claim(user)
    r.db.execute('UPDATE tg_claims SET expires_at=100')
    monkeypatch.setattr('app.telegram_control_plane.time.time',lambda:100)
    with pytest.raises(ValueError):p.claim_owner(111,code)
    assert not r.db.in_transaction and p.owner(111) is None
    assert r.db.execute('SELECT consumed_at FROM tg_claims').fetchone()[0] is None
