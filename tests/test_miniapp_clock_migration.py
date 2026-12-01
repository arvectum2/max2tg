"""Synthetic legacy migration and clock writer contention; no live services."""
import hashlib
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission,clock_record
from app.miniapp_backup_fence import assert_admission_quiescent
from app.miniapp_clock_migration import migrate_legacy_admission
from app.miniapp_window_owner import WindowOwner
from tests.test_miniapp_admission import NOW,BOT,signed
from tests.test_miniapp_window_owner import pending,reserve

pytest_plugins=("tests.test_miniapp_admission",)

LEGACY_DDL="\n        CREATE TABLE IF NOT EXISTS miniapp_grants(\n          token_hash TEXT PRIMARY KEY,\n          actor TEXT NOT NULL,\n          owner TEXT NOT NULL REFERENCES accounts(user_id),\n          sid TEXT NOT NULL REFERENCES capsules(session_id),\n          expires REAL NOT NULL,\n          consumed REAL\n        );\n        CREATE TABLE IF NOT EXISTS miniapp_used_proofs(\n          proof TEXT PRIMARY KEY,\n          expires REAL NOT NULL\n        );\n        CREATE TABLE IF NOT EXISTS miniapp_requests(\n          grant_hash TEXT PRIMARY KEY REFERENCES miniapp_grants(token_hash) ON DELETE CASCADE,\n          proof TEXT NOT NULL,\n          expires REAL NOT NULL,\n          state TEXT NOT NULL CHECK(state IN ('WAITING','CANCELLED'))\n        );\n        "
WINDOW_DDL="\n        CREATE TABLE IF NOT EXISTS miniapp_window_claims(\n            claim TEXT PRIMARY KEY,\n            sid TEXT NOT NULL REFERENCES capsules(session_id),\n            owner TEXT NOT NULL REFERENCES accounts(user_id),\n            actor TEXT NOT NULL,\n            grant_hash TEXT NOT NULL UNIQUE,\n            state TEXT NOT NULL CHECK(state IN ('RESERVED','STOPPING','RETIRED')),\n            created REAL NOT NULL\n        );\n        CREATE UNIQUE INDEX IF NOT EXISTS miniapp_window_exclusive\n          ON miniapp_window_claims(sid) WHERE state!='RETIRED';\n        CREATE TRIGGER IF NOT EXISTS miniapp_window_blocks_activation\n          BEFORE UPDATE OF desired_active ON capsules\n          WHEN NEW.desired_active=1 AND EXISTS(\n              SELECT 1 FROM miniapp_window_claims\n              WHERE sid=NEW.session_id AND state!='RETIRED')\n          BEGIN\n            SELECT RAISE(ABORT,'Authorization window retirement required');\n          END;\n        "

@pytest.fixture
def legacy(tmp_path):
    r=CapsuleRegistry(tmp_path/'legacy');p=TelegramControlPlane(r)
    users=[]
    try:
        for actor in (111,222):
            owner=r.create_account();p.claim_owner(actor,p.generate_claim(owner))
            users.append((actor,owner,r.create_capsule(owner)))
        r.db.executescript(LEGACY_DDL)
        key=hashlib.sha256(('A'*43).encode()).hexdigest()
        proof='b'*64
        r.db.execute("INSERT INTO miniapp_grants VALUES(?,?,?,?,?,?)",(key,str(users[0][0]),*users[0][1:],NOW+120,NOW))
        r.db.execute("INSERT INTO miniapp_used_proofs VALUES(?,?)",(proof,NOW+120))
        r.db.execute("INSERT INTO miniapp_requests VALUES(?,?,?,'WAITING')",(key,proof,NOW+120))
        r.db.execute("INSERT INTO miniapp_grants VALUES(?,?,?,?,?,NULL)",('c'*64,str(users[1][0]),*users[1][1:],NOW+120))
        yield r,p,users,key
    finally:r.close()


def migrate(r,**kwargs):
    args=dict(operator_approved=True,writers_stopped=True,trusted_history_ceiling=NOW,trusted_now=NOW)
    args.update(kwargs)
    return migrate_legacy_admission(r.db,**args)


def test_exact_legacy_cutover_blocks_old_and_pruned_proofs(legacy):
    r,p,users,key=legacy
    old=[tuple(x) for x in r.db.execute('SELECT * FROM miniapp_used_proofs')]
    assert migrate(r)==dict(cancelled_requests=1,revoked_invitations=1,proof_after=NOW)
    assert [tuple(x) for x in r.db.execute('SELECT * FROM miniapp_used_proofs')]==old
    assert r.db.execute('SELECT state FROM miniapp_requests').fetchone()[0]=='CANCELLED'
    assert_admission_quiescent(r.db)
    a=MiniAppAdmission(p,clock=lambda:NOW+1)
    for user in users:
        token=a.issue(*user)
        with pytest.raises(PermissionError,match='predates'):
            a.redeem(token,signed(user[0],stamp=NOW,query_id='pruned'),BOT)
        assert a.redeem(token,signed(user[0],stamp=NOW+1,query_id='fresh'),BOT)['identity_verified']
    assert clock_record(r.db)==(NOW+1,NOW)
    with pytest.raises(PermissionError):migrate(r)


@pytest.mark.parametrize('bad',[dict(operator_approved=False),dict(writers_stopped=1),dict(trusted_history_ceiling=None),dict(trusted_history_ceiling=NOW+1),dict(trusted_history_ceiling=NOW-1),dict(trusted_now=float('nan'))])
def test_migration_rejects_unproven_boundary(legacy,bad):
    r,p,users,key=legacy
    with pytest.raises(PermissionError):migrate(r,**bad)
    assert r.db.execute("SELECT count(*) FROM sqlite_master WHERE name='miniapp_clock_floor'").fetchone()[0]==0
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==2
    assert r.db.execute('SELECT state FROM miniapp_requests').fetchone()[0]=='WAITING'

@pytest.mark.parametrize('state',['RESERVED','STOPPING','RETIRED'])
def test_exact_window_retirement_required(legacy,state):
    r,p,users,key=legacy
    r.db.executescript(WINDOW_DDL)
    actor,owner,sid=users[0]
    r.db.execute('INSERT INTO miniapp_window_claims VALUES(?,?,?,?,?,?,?)',('d'*48,sid,owner,str(actor),key,state,NOW))
    if state=='RETIRED':
        migrate(r)
        assert_admission_quiescent(r.db)
        assert r.db.execute('SELECT state FROM miniapp_window_claims').fetchone()[0]=='RETIRED'
    else:
        with pytest.raises(PermissionError,match='retirement'):migrate(r)
        assert r.db.execute('SELECT state FROM miniapp_requests').fetchone()[0]=='WAITING'


def test_extra_trigger_and_partial_schema_denied(legacy):
    r,p,users,key=legacy
    r.db.execute("CREATE TRIGGER altered BEFORE DELETE ON miniapp_grants BEGIN SELECT RAISE(ABORT,'synthetic'); END")
    with pytest.raises(PermissionError,match='schema object'):migrate(r)
    r.db.execute('DROP TRIGGER altered')
    r.db.execute('DROP TABLE miniapp_requests')
    with pytest.raises(PermissionError,match='schema'):migrate(r)


def test_migration_failure_atomic(legacy,monkeypatch):
    import app.miniapp_clock_migration as module
    r,p,users,key=legacy
    def fail(_):raise PermissionError('synthetic post-DDL failure')
    monkeypatch.setattr(module,'assert_admission_quiescent',fail)
    with pytest.raises(PermissionError,match='synthetic'):migrate(r)
    assert r.db.execute("SELECT count(*) FROM sqlite_master WHERE name='miniapp_clock_floor'").fetchone()[0]==0
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==2
    assert r.db.execute('SELECT state FROM miniapp_requests').fetchone()[0]=='WAITING'


def test_concurrent_window_checks_and_admission_writes(store):
    r,p,a,users=store
    _,key=pending(a,users[0])
    w=WindowOwner(a,verify_stopped=lambda _:True);reserve(w,key,users[0])
    barrier=Barrier(4)
    def writer():
        reg=CapsuleRegistry(r.root)
        try:
            other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW)
            barrier.wait(timeout=5)
            for _ in range(100):other.issue(*users[1])
            return 100
        finally:reg.close()
    start=time.monotonic()
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs=[pool.submit(writer) for _ in range(3)]
        barrier.wait(timeout=5)
        for _ in range(100):assert w.valid()
        assert sum(f.result(timeout=15) for f in jobs)==300
    print('400 SQLite operations elapsed_s',round(time.monotonic()-start,3))
    assert time.monotonic()-start<15
    assert r.db.execute('SELECT count(*) FROM miniapp_grants WHERE consumed IS NULL').fetchone()[0]==1
    assert w.retire(retire_and_verify=lambda _:True)['state']=='RETIRED'


def test_busy_writer_has_bounded_error_no_authority(store):
    r,p,a,users=store
    other=sqlite3.connect(r.db_path,isolation_level=None)
    try:
        other.execute('BEGIN IMMEDIATE')
        r.db.execute('PRAGMA busy_timeout=25')
        with pytest.raises(sqlite3.OperationalError,match='locked'):a.issue(*users[0])
        assert not r.db.in_transaction
    finally:other.rollback();other.close()
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==0


@pytest.mark.parametrize('with_windows',[False,True])
def test_migrate_to_guarded_window_schema(legacy,tmp_path,with_windows):
    from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
    r,p,users,key=legacy
    if with_windows:r.db.executescript(WINDOW_DDL)
    migrate(r,require_window_schema=True)
    root=tmp_path/'guard';root.mkdir(mode=0o700)
    guard=AdmissionGuard(root,r.root)
    guard.provision(r.db,operator_approved=True,writers_stopped=True)
    guard.assert_quiescent(r.db)
    a=GuardedMiniAppAdmission(p,guard,clock=lambda:NOW+1)
    token=a.issue(*users[0])
    with pytest.raises(PermissionError,match='predates'):
        a.redeem(token,signed(stamp=NOW),BOT)
    assert a.redeem(token,signed(stamp=NOW+1),BOT)['identity_verified']
    with pytest.raises(PermissionError):MiniAppAdmission(p)
