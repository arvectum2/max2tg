"""Bounded admission lock acquisition; never retry an authority mutation."""
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import pytest
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from app.miniapp_entry import MiniAppEntry,redeem_request
from tests.test_miniapp_admission import NOW,BOT,signed
from tests.test_miniapp_window_owner import pending,reserve

pytest_plugins=('tests.test_miniapp_admission_guard',)


def test_four_clients_bounded_contention(tmp_path):
    r=CapsuleRegistry(tmp_path/'registry');p=TelegramControlPlane(r)
    users=[]
    for actor in (101,102,103,104):
        owner=r.create_account();p.claim_owner(actor,p.generate_claim(owner))
        users.append((actor,owner,r.create_capsule(owner)))
    raw=MiniAppAdmission(p,clock=lambda:NOW)
    WindowOwner(raw,verify_stopped=lambda _:False)
    root=tmp_path/'guard';root.mkdir(mode=0o700)
    g=AdmissionGuard(root,r.root);g.provision(r.db,operator_approved=True,writers_stopped=True)
    a=GuardedMiniAppAdmission(p,g,clock=lambda:NOW)
    started=time.monotonic()
    for i in range(400):a.issue(*users[i%4])
    sequential=time.monotonic()-started
    r.close()
    ready=threading.Barrier(4);setup=threading.Lock()
    def run(user):
        with setup:
            rr=CapsuleRegistry(r.root)
            aa=GuardedMiniAppAdmission(TelegramControlPlane(rr),AdmissionGuard(root,rr.root),clock=lambda:NOW)
        try:
            ready.wait(timeout=10);ok=denied=0
            for _ in range(100):
                try:aa.issue(*user);ok+=1
                except BlockingIOError:denied+=1
            return ok,denied
        finally:rr.close()
    started=time.monotonic()
    with ThreadPoolExecutor(max_workers=4) as pool:results=list(pool.map(run,users))
    elapsed=time.monotonic()-started
    r=CapsuleRegistry(r.root)
    try:
        with g.locked():
            assert not g._check(r.db)['dirty']
            rows={tuple(x) for x in r.db.execute('SELECT actor,owner,sid FROM miniapp_grants WHERE consumed IS NULL')}
            assert rows=={(str(u[0]),u[1],u[2]) for u in users}
        print(json.dumps({'sequential_pass':400,'sequential_seconds':round(sequential,3),'attempts':400,'results':results,'elapsed':round(elapsed,3)}))
        assert all(ok>=95 for ok,_ in results)
    finally:r.close()


def test_contended_http_unavailable_no_mutation(guarded):
    r,p,users,g,a=guarded
    token=a.issue(*users[0]);entry=MiniAppEntry(a,origin='https://test.example')
    body=json.dumps({'grant':token,'initData':signed()}).encode()
    before=g._load();start=time.monotonic()
    with g.locked():
        code,result=redeem_request(entry,BOT,origin=entry.origin,content_type='application/json',body=body)
    assert code==503 and result['browser_launch_authorized'] is False
    assert .20<=time.monotonic()-start<1
    assert g._load()==before
    assert r.db.execute('SELECT consumed FROM miniapp_grants').fetchone()[0] is None
    assert redeem_request(entry,BOT,origin=entry.origin,content_type='application/json',body=body)[0]==200


def test_window_check_remains_fail_fast(guarded):
    r,p,users,g,a=guarded
    _,key=pending(a,users[0]);w=WindowOwner(a,verify_stopped=lambda _:True)
    reserve(w,key,users[0])
    with g.locked():
        started=time.monotonic()
        with pytest.raises(BlockingIOError):w.valid()
        assert time.monotonic()-started<.15
    assert not w.valid()
    assert w.retire(retire_and_verify=lambda _:True)['state']=='RETIRED'
