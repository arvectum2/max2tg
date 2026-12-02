"""Disposable independent guard tests. No runtime or real credentials."""
import sqlite3
import pytest
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from tests.test_miniapp_admission import NOW,BOT,signed
from tests.test_miniapp_window_owner import pending,reserve

pytest_plugins=("tests.test_miniapp_admission",)


@pytest.fixture
def guarded(store,tmp_path):
    r,p,a,users=store
    WindowOwner(a,verify_stopped=lambda _:True)
    root=tmp_path/'independent-guard';root.mkdir(mode=0o700)
    g=AdmissionGuard(root,r.root)
    g.provision(r.db,operator_approved=True,writers_stopped=True)
    return r,p,users,g,GuardedMiniAppAdmission(p,g,clock=lambda:NOW)


def test_normal_and_denied_operations_keep_guard_consistent(guarded):
    r,p,users,g,a=guarded
    token=a.issue(*users[0])
    with pytest.raises(PermissionError):a.redeem(token,signed(222),BOT)
    assert not g._load()['dirty']
    a.redeem(token,signed(),BOT)
    a.clock=lambda:NOW+121
    with pytest.raises(PermissionError):a.request_state(token,signed(stamp=NOW+121),BOT)
    assert not g._load()['dirty'] and g._load()['observed']==NOW+121
    a.clock=lambda:NOW+1
    with pytest.raises(PermissionError):a.issue(*users[0])
    assert not g._load()['dirty']


@pytest.mark.parametrize('fault',['update','commit'])
def test_clock_persistence_failure_quarantines_across_reopen(guarded,fault):
    r,p,users,g,a=guarded
    token=a.issue(*users[0]);a.clock=lambda:NOW+121
    def deny(action,arg1,arg2,db,source):
        bad=(action==sqlite3.SQLITE_UPDATE and arg1=='miniapp_clock_floor') if fault=='update' else (action==sqlite3.SQLITE_TRANSACTION and arg1=='COMMIT')
        return sqlite3.SQLITE_DENY if bad else sqlite3.SQLITE_OK
    r.db.set_authorizer(deny)
    try:
        with pytest.raises(sqlite3.DatabaseError):a.redeem(token,signed(stamp=NOW+121),BOT)
    finally:r.db.set_authorizer(None)
    assert g._load()['dirty']
    a.clock=lambda:NOW+1
    with pytest.raises(PermissionError,match='reconciliation'):a.redeem(token,signed(stamp=NOW+1),BOT)
    reopened=CapsuleRegistry(r.root)
    try:
        with pytest.raises(PermissionError,match='reconciliation'):
            GuardedMiniAppAdmission(TelegramControlPlane(reopened),AdmissionGuard(g.root,r.root),clock=lambda:NOW+1)
    finally:reopened.close()


def test_guard_denies_total_schema_loss_without_reinitializing(guarded):
    r,p,users,g,a=guarded
    a.issue(*users[0])
    for name in ('miniapp_window_claims','miniapp_requests','miniapp_grants','miniapp_used_proofs','miniapp_clock_floor'):
        r.db.execute('DROP TABLE '+name)
    with pytest.raises(PermissionError):GuardedMiniAppAdmission(p,g,clock=lambda:NOW)
    with pytest.raises(PermissionError):a.issue(*users[0])
    assert r.db.execute("SELECT count(*) FROM sqlite_master WHERE name GLOB 'miniapp_*' AND type='table'").fetchone()[0]==0


def test_guard_missing_refuses_to_recreate(guarded):
    r,p,users,g,a=guarded
    g.path.unlink()
    with pytest.raises(PermissionError):GuardedMiniAppAdmission(p,g,clock=lambda:NOW)
    with pytest.raises(PermissionError):a.issue(*users[0])
    assert not g.path.exists()


def test_guard_intent_published_before_clock_read(guarded,monkeypatch):
    import app.miniapp_admission_guard as module
    r,p,users,g,a=guarded
    seen=[]
    a.clock=lambda:seen.append(True) or NOW
    def fail(path,data):raise OSError('synthetic guard write failure')
    monkeypatch.setattr(module,'_publish',fail)
    with pytest.raises(OSError):a.issue(*users[0])
    assert not seen
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==0


def test_crash_intent_and_lock_exclusion(guarded):
    r,p,users,g,a=guarded
    with g.locked():
        with pytest.raises(BlockingIOError):a.issue(*users[0])
    with pytest.raises(RuntimeError):
        with g.operation(r.db):
            raise RuntimeError('synthetic interruption after durable intent')
    assert g._load()['dirty']
    with pytest.raises(PermissionError):a.issue(*users[0])


def test_guard_window_fault_latches_and_retirement_remains_possible(guarded):
    r,p,users,g,a=guarded
    _,key=pending(a,users[0])
    w=WindowOwner(a,verify_stopped=lambda _:True);reserve(w,key,users[0])
    assert w.valid()
    def deny(action,arg1,arg2,db,source):
        return sqlite3.SQLITE_DENY if action==sqlite3.SQLITE_READ and arg1=='miniapp_window_claims' else sqlite3.SQLITE_OK
    r.db.set_authorizer(deny)
    try:
        try:assert not w.valid()
        except sqlite3.DatabaseError:pass
    finally:r.db.set_authorizer(None)
    assert not w.valid()
    assert w.retire(retire_and_verify=lambda _:True)['state']=='RETIRED'


def test_stale_floor_and_wrong_registry_rejected(guarded,tmp_path):
    r,p,users,g,a=guarded
    a.clock=lambda:NOW+1
    a.issue(*users[0])
    r.db.execute('UPDATE miniapp_clock_floor SET observed=?',(NOW,))
    with pytest.raises(PermissionError,match='continuity'):a.issue(*users[0])
    wrong=tmp_path/'wrong';wrong.mkdir(mode=0o700)
    with pytest.raises(PermissionError):GuardedMiniAppAdmission(p,AdmissionGuard(g.root,wrong),clock=lambda:NOW)

def test_postcommit_guard_failure_leaves_quarantine(guarded,monkeypatch):
    import app.miniapp_admission_guard as module
    r,p,users,g,a=guarded
    real=module._publish
    def fail_clean(path,data):
        if path==g.path and not data['dirty']:raise OSError('synthetic final publish failure')
        return real(path,data)
    monkeypatch.setattr(module,'_publish',fail_clean)
    with pytest.raises(OSError):a.issue(*users[0])
    assert g._load()['dirty']
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==1
    with pytest.raises(PermissionError):a.issue(*users[0])


def test_guarded_checkpoint_rejects_missing_tables_and_pending_authority(guarded):
    r,p,users,g,a=guarded
    g.assert_quiescent(r.db)
    a.issue(*users[0])
    with pytest.raises(PermissionError):g.assert_quiescent(r.db)
    for name in ('miniapp_window_claims','miniapp_requests','miniapp_grants','miniapp_used_proofs','miniapp_clock_floor'):
        r.db.execute('DROP TABLE '+name)
    with pytest.raises(PermissionError):g.assert_quiescent(r.db)


def test_guard_corruption_rejected_without_repair(guarded):
    r,p,users,g,a=guarded
    g.path.write_text('{"version":1}')
    with pytest.raises(PermissionError):a.issue(*users[0])
    assert g.path.read_text()=='{"version":1}'


def test_binding_prevents_unguarded_runtime_and_reprovision(guarded):
    from app.miniapp_admission import MiniAppAdmission
    r,p,users,g,a=guarded
    with pytest.raises(PermissionError,match='Retained admission guard'):MiniAppAdmission(p)
    g.path.unlink()
    with pytest.raises(PermissionError,match='no reprovision'):
        g.provision(r.db,operator_approved=True,writers_stopped=True)
    assert not g.path.exists()


def test_binding_loss_and_replacement_denied(guarded):
    r,p,users,g,a=guarded
    r.db.execute("UPDATE admission_guard_binding SET binding=?",('b'*64,))
    with pytest.raises(PermissionError,match='continuity'):a.issue(*users[0])
    r.db.execute('DROP TABLE admission_guard_binding')
    with pytest.raises(PermissionError,match='continuity'):a.issue(*users[0])


def test_same_wall_clock_state_rollback_denied(guarded):
    r,p,users,g,a=guarded
    token=a.issue(*users[0])
    with sqlite3.connect(':memory:') as before:
        r.db.backup(before)
        a.redeem(token,signed(),BOT)
        assert g._load()['observed']==NOW
        before.backup(r.db)
    with pytest.raises(PermissionError,match='continuity'):
        a.redeem(token,signed(),BOT)


def test_clean_exact_retirement_advances_guard_state(guarded):
    r,p,users,g,a=guarded
    _,key=pending(a,users[0]);w=WindowOwner(a,verify_stopped=lambda _:True)
    reserve(w,key,users[0])
    before=g._load()['state_digest']
    assert w.retire(retire_and_verify=lambda _:True)['state']=='RETIRED'
    after=g._load()
    assert not after['dirty'] and after['state_digest']!=before
    g.assert_quiescent(r.db)
    a.issue(*users[0])
