"""Offline synthetic admission/retirement recovery boundaries."""
import hashlib
import sqlite3

import pytest

from app.miniapp_backup_fence import assert_admission_quiescent,revoke_pending_admissions
from app.miniapp_window_owner import WindowOwner
from tests.test_miniapp_admission import BOT,signed

pytest_plugins=("tests.test_miniapp_admission",)


def test_pending_grant_and_request_are_not_recoverable(store):
    r,p,a,users=store
    assert_admission_quiescent(r.db)
    token=a.issue(*users[0])
    with pytest.raises(PermissionError,match='invitation'):assert_admission_quiescent(r.db)
    r.db.execute('UPDATE miniapp_grants SET expires=0')
    with pytest.raises(PermissionError,match='invitation'):assert_admission_quiescent(r.db)
    # New explicit invitation replaces the expired one.
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    with pytest.raises(PermissionError,match='request'):assert_admission_quiescent(r.db)
    r.db.execute('UPDATE miniapp_requests SET expires=0')
    with pytest.raises(PermissionError,match='request'):assert_admission_quiescent(r.db)


def test_cancelled_request_does_not_certify_window_retirement(store):
    r,p,a,users=store;actor,owner,sid=users[0]
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    w=WindowOwner(a,verify_stopped=lambda _:True)
    w.reserve(hashlib.sha256(token.encode()).hexdigest(),actor=actor,owner=owner,sid=sid,operator_approved=True)
    a.request_state(token,signed(),BOT,cancel=True)
    with pytest.raises(PermissionError,match='retirement'):assert_admission_quiescent(r.db)
    def retire(_):
        with pytest.raises(PermissionError,match='retirement'):assert_admission_quiescent(r.db)
        return True
    w.retire(retire_and_verify=retire)
    assert_admission_quiescent(r.db)


def test_legacy_and_unknown_or_partial_schema():
    db=sqlite3.connect(':memory:')
    try:
        assert_admission_quiescent(db)
        db.execute('CREATE TABLE miniapp_grants(x)')
        with pytest.raises(PermissionError,match='schema'):assert_admission_quiescent(db)
        db.execute('CREATE TABLE miniapp_requests(x)')
        db.execute('CREATE TABLE miniapp_used_proofs(x)')
        with pytest.raises(PermissionError,match='schema'):assert_admission_quiescent(db)
    finally:db.close()

def test_explicit_revocation_preserves_replay_proofs(store):
    r,p,a,users=store
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    a.issue(*users[1])
    proofs=[tuple(row) for row in r.db.execute('SELECT * FROM miniapp_used_proofs')]
    with pytest.raises(PermissionError):revoke_pending_admissions(r.db,operator_approved=False)
    assert revoke_pending_admissions(r.db,operator_approved=True)=={'revoked_invitations':1,'cancelled_requests':1}
    assert [tuple(row) for row in r.db.execute('SELECT * FROM miniapp_used_proofs')]==proofs
    assert a.request_state(token,signed(),BOT)=='CANCELLED'
    assert_admission_quiescent(r.db)


def test_revocation_cannot_clear_unverified_window(store):
    r,p,a,users=store;actor,owner,sid=users[0]
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    w=WindowOwner(a,verify_stopped=lambda _:True)
    w.reserve(hashlib.sha256(token.encode()).hexdigest(),actor=actor,owner=owner,sid=sid,operator_approved=True)
    a.issue(*users[1])
    with pytest.raises(PermissionError,match='retirement'):revoke_pending_admissions(r.db,operator_approved=True)
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_grants WHERE consumed IS NULL').fetchone()[0]==1
    assert w.valid()
    with pytest.raises(PermissionError):w.retire(retire_and_verify=lambda _:False)
    with pytest.raises(PermissionError,match='retirement'):revoke_pending_admissions(r.db,operator_approved=True)
    assert w._record()['state']=='STOPPING'
