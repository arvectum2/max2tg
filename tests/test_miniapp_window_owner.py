import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from tests.test_miniapp_admission import BOT,NOW,signed

pytest_plugins=("tests.test_miniapp_admission",)


def pending(a,user,query='synthetic-query'):
    token=a.issue(*user)
    a.redeem(token,signed(user[0],query_id=query),BOT)
    return token,hashlib.sha256(token.encode()).hexdigest()


def reserve(w,key,user,approved=True):
    return w.reserve(key,actor=user[0],owner=user[1],sid=user[2],operator_approved=approved)


def test_window_reservation_exact_identity_and_one_shot(store):
    r,p,a,users=store;token,key=pending(a,users[0])
    for user,proof,approved in ((users[1],lambda _:True,True),(users[0],lambda _:False,True),
            (users[0],lambda _:1,True),(users[0],lambda _:True,False)):
        with pytest.raises(PermissionError):reserve(WindowOwner(a,verify_stopped=proof),key,user,approved)
    w=WindowOwner(a,verify_stopped=lambda _:True)
    assert reserve(w,key,users[0])=={'state':'RESERVED','browser_launch_authorized':False}
    assert w.valid()
    with pytest.raises(PermissionError):reserve(w,key,users[0])
    with pytest.raises(PermissionError):reserve(WindowOwner(a,verify_stopped=lambda _:True),key,users[0])
    assert not r.get(users[0][2])['desired_active']


def test_reissue_and_cancel_require_retirement_before_next_window(store):
    r,p,a,users=store;token,key=pending(a,users[0])
    w=WindowOwner(a,verify_stopped=lambda _:True);reserve(w,key,users[0])
    second,second_key=pending(a,users[0],'fresh')
    assert not w.valid()
    with pytest.raises(PermissionError):reserve(WindowOwner(a,verify_stopped=lambda _:True),second_key,users[0])
    seen=[]
    assert w.retire(retire_and_verify=lambda r:seen.append(r.sid) or True)['state']=='RETIRED'
    assert seen==[users[0][2]]
    z=WindowOwner(a,verify_stopped=lambda _:True);reserve(z,second_key,users[0])
    a.request_state(second,signed(query_id='fresh'),BOT,cancel=True)
    assert not z.valid()


def test_monotonic_expiry_even_with_wall_clock_rollback(store):
    r,p,a,users=store;_,key=pending(a,users[0]);clock=[50.]
    w=WindowOwner(a,verify_stopped=lambda _:True,clock=lambda:clock[0]);reserve(w,key,users[0])
    assert w.valid();clock[0]=170.;a.clock=lambda:NOW-1
    assert not w.valid()
    assert w.retire(retire_and_verify=lambda _:True)['state']=='RETIRED'


def test_failed_retirement_persists_and_blocks_after_reopen(store):
    r,p,a,users=store;_,key=pending(a,users[0])
    w=WindowOwner(a,verify_stopped=lambda _:True);reserve(w,key,users[0])
    with pytest.raises(PermissionError):w.retire(retire_and_verify=lambda _:False)
    assert not w.valid()
    with pytest.raises(PermissionError):w.retire(retire_and_verify=lambda _:True)
    _,next_key=pending(a,users[0],'fresh')
    reg=CapsuleRegistry(r.root)
    try:
        other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW)
        with pytest.raises(PermissionError):reserve(WindowOwner(other,verify_stopped=lambda _:True),next_key,users[0])
        assert reg.db.execute('SELECT state FROM miniapp_window_claims').fetchone()[0]=='STOPPING'
    finally:reg.close()


def test_concurrent_reservations_exactly_one(store):
    r,p,a,users=store;_,key=pending(a,users[0]);barrier=Barrier(2)
    def attempt(_):
        reg=CapsuleRegistry(r.root)
        try:
            other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW)
            w=WindowOwner(other,verify_stopped=lambda _:True)
            barrier.wait(timeout=5)
            try:return reserve(w,key,users[0])
            except PermissionError:return None
        finally:reg.close()
    with ThreadPoolExecutor(max_workers=2) as pool:result=list(pool.map(attempt,range(2)))
    assert sum(x is not None for x in result)==1
