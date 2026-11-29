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
