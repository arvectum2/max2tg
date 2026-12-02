"""Additional synthetic checks for current schema and recoverable SQL faults."""
import sqlite3
import pytest
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission,clock_record
from app.miniapp_backup_fence import assert_admission_quiescent
from app.miniapp_window_owner import WindowOwner
from tests.test_miniapp_admission import NOW,BOT,signed
from tests.test_miniapp_window_owner import pending,reserve

pytest_plugins=("tests.test_miniapp_admission",)

@pytest.mark.parametrize('object_name,statement',[
    ('trigger',"DROP TRIGGER miniapp_window_blocks_activation"),
    ('index',"DROP INDEX miniapp_window_exclusive"),
    ('extra',"CREATE TRIGGER extra_request BEFORE INSERT ON miniapp_requests BEGIN SELECT 1; END"),
])
def test_schema_drift_blocks_runtime_and_backup(store,object_name,statement):
    r,p,a,users=store
    WindowOwner(a,verify_stopped=lambda _:True)
    r.db.execute(statement)
    with pytest.raises(PermissionError):MiniAppAdmission(p,clock=lambda:NOW)
    with pytest.raises(PermissionError):a.issue(*users[0])
    with pytest.raises(PermissionError):WindowOwner(a,verify_stopped=lambda _:True)
    with pytest.raises(PermissionError):assert_admission_quiescent(r.db)

def test_recoverable_read_fault_floor_survives_reopen(store):
    r,p,a,users=store;token=a.issue(*users[0]);a.clock=lambda:NOW+121
    def deny(action,arg1,arg2,db,source):
        return sqlite3.SQLITE_DENY if action==sqlite3.SQLITE_READ and arg1=='miniapp_grants' else sqlite3.SQLITE_OK
    r.db.set_authorizer(deny)
    try:
        with pytest.raises(sqlite3.DatabaseError):a.redeem(token,signed(stamp=NOW+121),BOT)
    finally:r.db.set_authorizer(None)
    reg=CapsuleRegistry(r.root)
    try:
        b=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW+1)
        assert clock_record(reg.db)[0]==NOW+121
        with pytest.raises(PermissionError):b.redeem(token,signed(stamp=NOW+1),BOT)
    finally:reg.close()

def test_busy_window_check_is_terminal(store):
    r,p,a,users=store;_,key=pending(a,users[0])
    w=WindowOwner(a,verify_stopped=lambda _:True);reserve(w,key,users[0])
    other=sqlite3.connect(r.db_path,isolation_level=None)
    try:
        other.execute('BEGIN IMMEDIATE');r.db.execute('PRAGMA busy_timeout=25')
        with pytest.raises(sqlite3.OperationalError):w.valid()
    finally:other.rollback();other.close()
    assert not w.valid()
    assert w.retire(retire_and_verify=lambda _:True)['state']=='RETIRED'
