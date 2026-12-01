"""Synthetic Telegram signatures and real SQLite, no network or credentials."""
import hashlib
import hmac
import json
from urllib.parse import urlencode
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_identity import validate_init_data
from app.miniapp_admission import MiniAppAdmission

NOW=1800000000
BOT='123456:synthetic-only-token'


def signed(actor=111,stamp=NOW,**overrides):
    fields={'auth_date':str(stamp),'query_id':'synthetic-query','user':json.dumps({'id':actor,'first_name':'Test'})}
    fields.update(overrides)
    key=hmac.new(b'WebAppData',BOT.encode(),hashlib.sha256).digest()
    data='\n'.join(k+'='+v for k,v in sorted(fields.items()))
    fields['hash']=hmac.new(key,data.encode(),hashlib.sha256).hexdigest()
    return urlencode(fields)


@pytest.fixture
def store(tmp_path):
    r=CapsuleRegistry(tmp_path/'registry');p=TelegramControlPlane(r)
    users=[]
    try:
        for actor in (111,222):
            user=r.create_account();p.claim_owner(actor,p.generate_claim(user))
            users.append((actor,user,r.create_capsule(user)))
        yield r,p,MiniAppAdmission(p,clock=lambda:NOW),users
    finally:r.close()


def test_valid_signature_and_no_personal_data():
    i=validate_init_data(signed(),BOT,now=NOW)
    assert i.actor==111 and i.issued_at==NOW and len(i.proof)==64
    assert 'Test' not in repr(i)


@pytest.mark.parametrize('raw',[
    signed(stamp=NOW-121),signed(stamp=NOW+1),signed(actor=True),signed(actor=-1),
    signed(user='{"id":111,"id":222}'),signed(user='{"id":111,"is_bot":true}'),
    signed()+'&user=%7B%7D',signed().replace('synthetic-query','tampered'),
    signed(query_id='line\nbreak'),signed()+'&bad=%GG','', 'x'*16385
])
def test_invalid_identity(raw):
    with pytest.raises(PermissionError,match='Invalid or expired'):
        validate_init_data(raw,BOT,now=NOW)


def test_wrong_bot_signature():
    with pytest.raises(PermissionError):validate_init_data(signed(),'other-token',now=NOW)


def test_exact_owner_one_use_and_no_browser_authority(store):
    r,p,a,users=store;actor,owner,sid=users[0]
    token=a.issue(*users[0])
    assert token not in tuple(r.db.execute('SELECT * FROM miniapp_grants').fetchone())
    with pytest.raises(PermissionError):a.redeem(token,signed(222),BOT)
    result=a.redeem(token,signed(),BOT)
    assert result==dict(owner=owner,sid=sid,actor=actor,identity_verified=True,browser_launch_authorized=False)
    assert not r.get(sid)['desired_active']
    with pytest.raises(PermissionError):a.redeem(token,signed(),BOT)
    with pytest.raises(PermissionError):a.redeem(a.issue(*users[0]),signed(),BOT)


def test_reissue_and_expiry(store):
    r,p,a,users=store
    first=a.issue(*users[0]);second=a.issue(*users[0])
    with pytest.raises(PermissionError):a.redeem(first,signed(),BOT)
    a.clock=lambda:NOW+120
    with pytest.raises(PermissionError):a.redeem(second,signed(stamp=NOW+120),BOT)


def test_cross_owner_and_state_changed(store):
    r,p,a,users=store
    actor,owner,sid=users[0]
    with pytest.raises(PermissionError):a.issue(actor,owner,users[1][2])
    token=a.issue(*users[0])
    r.db.execute("UPDATE capsules SET desired_active=1 WHERE session_id=?",(sid,))
    with pytest.raises(PermissionError):a.redeem(token,signed(),BOT)
    assert r.db.execute('SELECT consumed FROM miniapp_grants').fetchone()[0] is None


def test_revoked_onboarding_denied(store):
    from app.shared_onboarding import SharedOnboarding
    r,p,a,_=store
    o=SharedOnboarding(r);sid=o.reserve('a'*24,333,-100333);owner=p.owner(333)
    token=a.issue(333,owner,sid)
    o.revoke('a'*24)
    with pytest.raises(PermissionError):a.redeem(token,signed(333),BOT)
    with pytest.raises(PermissionError):a.issue(333,owner,sid)


def test_concurrent_redemption_exactly_one(store):
    r,p,a,users=store;token=a.issue(*users[0]);barrier=Barrier(2)
    def attempt(_):
        reg=CapsuleRegistry(r.root)
        try:
            other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW)
            barrier.wait(timeout=5)
            try:return other.redeem(token,signed(),BOT)
            except PermissionError:return None
        finally:reg.close()
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,range(2)))
    assert sum(x is not None for x in results)==1
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_used_proofs').fetchone()[0]==1


def test_pending_request_exact_proof_and_terminal_cancel(store):
    r,p,a,users=store;token=a.issue(*users[0])
    with pytest.raises(PermissionError):a.request_state(token,signed(),BOT)
    a.redeem(token,signed(),BOT)
    assert a.request_state(token,signed(),BOT)=='WAITING'
    for proof in (signed(222),signed(query_id='different')):
        with pytest.raises(PermissionError):a.request_state(token,proof,BOT,cancel=True)
    assert a.request_state(token,signed(),BOT,cancel=True)=='CANCELLED'
    assert a.request_state(token,signed(),BOT)=='CANCELLED'
    assert a.request_state(token,signed(),BOT,cancel=True)=='CANCELLED'
    assert not r.get(users[0][2])['desired_active']
    with pytest.raises(PermissionError):a.redeem(token,signed(),BOT)


def test_reissue_cancels_old_pending_request(store):
    r,p,a,users=store;first=a.issue(*users[0]);a.redeem(first,signed(),BOT)
    second=a.issue(*users[0]);a.redeem(second,signed(query_id='new'),BOT)
    assert a.request_state(first,signed(),BOT)=='CANCELLED'
    assert a.request_state(second,signed(query_id='new'),BOT)=='WAITING'
    a.clock=lambda:NOW+120
    with pytest.raises(PermissionError):a.request_state(second,signed(query_id='new'),BOT)


def test_pending_request_survives_restart_and_checks_current_eligibility(store):
    r,p,a,users=store;token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    reg=CapsuleRegistry(r.root)
    try:
        other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW)
        assert other.request_state(token,signed(),BOT)=='WAITING'
        r.db.execute("UPDATE capsules SET desired_active=1 WHERE session_id=?",(users[0][2],))
        with pytest.raises(PermissionError):other.request_state(token,signed(),BOT)
    finally:reg.close()


def test_request_insert_failure_rolls_back_redemption(store):
    import sqlite3
    r,p,a,users=store;token=a.issue(*users[0])
    # Fault after authority mutations without altering the verified DDL.
    def deny(action,arg1,arg2,db,source):
        return sqlite3.SQLITE_DENY if action==sqlite3.SQLITE_INSERT and arg1=='miniapp_requests' else sqlite3.SQLITE_OK
    r.db.set_authorizer(deny)
    try:
        with pytest.raises(sqlite3.DatabaseError):a.redeem(token,signed(),BOT)
    finally:r.db.set_authorizer(None)
    assert r.db.execute('SELECT consumed FROM miniapp_grants').fetchone()[0] is None
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_used_proofs').fetchone()[0]==0
    a.redeem(token,signed(),BOT)
    assert a.request_state(token,signed(),BOT)=='WAITING'


def test_clock_rollback_cannot_reuse_pruned_proof(store):
    r,p,a,users=store
    first=a.issue(*users[0]);a.redeem(first,signed(),BOT)
    a.clock=lambda:NOW+121
    second=a.issue(*users[0]);a.redeem(second,signed(stamp=NOW+121,query_id='advance'),BOT)
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_used_proofs WHERE expires=?',(NOW+120,)).fetchone()[0]==0
    reg=CapsuleRegistry(r.root)
    try:
        other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW+1)
        with pytest.raises(PermissionError):other.issue(*users[0])
    finally:reg.close()


def test_clock_rollback_cannot_revive_denied_expired_grant(store):
    r,p,a,users=store
    token=a.issue(*users[0])
    a.clock=lambda:NOW+121
    with pytest.raises(PermissionError):a.redeem(token,signed(stamp=NOW+121),BOT)
    a.clock=lambda:NOW+1
    with pytest.raises(PermissionError):a.redeem(token,signed(),BOT)
    assert r.db.execute('SELECT consumed FROM miniapp_grants').fetchone()[0] is None


def test_clock_rollback_cannot_revive_denied_expired_status(store):
    r,p,a,users=store
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    a.clock=lambda:NOW+121
    with pytest.raises(PermissionError):a.request_state(token,signed(stamp=NOW+121),BOT)
    a.clock=lambda:NOW+1
    with pytest.raises(PermissionError):a.request_state(token,signed(),BOT)


@pytest.mark.parametrize('value',[float('nan'),float('inf'),float('-inf'),-1,True,'1800000000'])
def test_clock_invalid_fails_closed(store,value):
    r,p,a,users=store;a.clock=lambda:value
    with pytest.raises(PermissionError):a.issue(*users[0])
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_grants').fetchone()[0]==0
