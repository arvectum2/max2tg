"""Offline negative tests for observed clock continuity, never live accounts."""
import pytest
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_backup_fence import assert_admission_quiescent
from app.miniapp_window_owner import WindowOwner
from tests.test_miniapp_admission import NOW,BOT,signed
from tests.test_miniapp_window_owner import pending,reserve

pytest_plugins=("tests.test_miniapp_admission",)


@pytest.mark.parametrize("damage",["missing_table","missing_row","bad_value"])
def test_reopen_and_backup_deny_lost_floor(store,damage):
    r,p,a,users=store
    if damage=="missing_table":
        r.db.execute("DROP TABLE miniapp_clock_floor")
    elif damage=="missing_row":
        r.db.execute("DELETE FROM miniapp_clock_floor")
    else:
        r.db.execute("PRAGMA ignore_check_constraints=ON")
        r.db.execute("UPDATE miniapp_clock_floor SET observed=0")
    with pytest.raises(PermissionError):MiniAppAdmission(p,clock=lambda:NOW)
    with pytest.raises(PermissionError):assert_admission_quiescent(r.db)
    assert r.db.execute("SELECT count(*) FROM miniapp_grants").fetchone()[0]==0


def test_legacy_reopen_does_not_modify_authority(store):
    r,p,a,users=store
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    before=[tuple(row) for row in r.db.execute("SELECT * FROM miniapp_used_proofs")]
    r.db.execute("DROP TABLE miniapp_clock_floor")
    with pytest.raises(PermissionError):MiniAppAdmission(p,clock=lambda:NOW)
    assert r.db.execute("SELECT count(*) FROM sqlite_master WHERE name='miniapp_clock_floor'").fetchone()[0]==0
    assert [tuple(row) for row in r.db.execute("SELECT * FROM miniapp_used_proofs")]==before
    assert r.db.execute("SELECT state FROM miniapp_requests").fetchone()[0]=="WAITING"


def test_expired_reservation_denial_records_floor_after_reopen(store):
    r,p,a,users=store;_,key=pending(a,users[0])
    a.clock=lambda:NOW+121
    with pytest.raises(PermissionError):reserve(WindowOwner(a,verify_stopped=lambda _:True),key,users[0])
    reg=CapsuleRegistry(r.root)
    try:
        other=MiniAppAdmission(TelegramControlPlane(reg),clock=lambda:NOW+1)
        with pytest.raises(PermissionError):reserve(WindowOwner(other,verify_stopped=lambda _:True),key,users[0])
        assert reg.db.execute("SELECT observed FROM miniapp_clock_floor").fetchone()[0]==NOW+121
        assert reg.db.execute("SELECT count(*) FROM miniapp_window_claims").fetchone()[0]==0
    finally:reg.close()


def test_expiry_during_fence_check_records_latest_observation(store):
    r,p,a,users=store;_,key=pending(a,users[0])
    def stopped(_):
        a.clock=lambda:NOW+121
        return True
    with pytest.raises(PermissionError):reserve(WindowOwner(a,verify_stopped=stopped),key,users[0])
    a.clock=lambda:NOW+1
    with pytest.raises(PermissionError):reserve(WindowOwner(a,verify_stopped=lambda _:True),key,users[0])
    assert r.db.execute("SELECT observed FROM miniapp_clock_floor").fetchone()[0]==NOW+121


def test_invalid_window_cannot_revive_and_retirement_still_works(store):
    r,p,a,users=store;_,key=pending(a,users[0]);mono=[100.]
    w=WindowOwner(a,verify_stopped=lambda _:True,clock=lambda:mono[0]);reserve(w,key,users[0])
    assert w.valid()
    a.clock=lambda:NOW-1
    assert not w.valid()
    a.clock=lambda:NOW+1
    assert not w.valid()
    assert w.retire(retire_and_verify=lambda _:True)["state"]=="RETIRED"


def test_monotonic_rollback_cannot_extend_window(store):
    r,p,a,users=store;_,key=pending(a,users[0]);mono=[100.]
    w=WindowOwner(a,verify_stopped=lambda _:True,clock=lambda:mono[0]);reserve(w,key,users[0])
    mono[0]=110.;assert w.valid()
    mono[0]=109.;assert not w.valid()
    mono[0]=111.;assert not w.valid()
    assert w.retire(retire_and_verify=lambda _:True)["state"]=="RETIRED"


def test_backup_copy_preserves_observed_floor(store,tmp_path):
    r,p,a,users=store
    token=a.issue(*users[0]);a.redeem(token,signed(),BOT)
    a.request_state(token,signed(),BOT,cancel=True)
    a.clock=lambda:NOW+121
    with pytest.raises(PermissionError):a.request_state(token,signed(stamp=NOW+121),BOT)
    assert_admission_quiescent(r.db)
    copy=CapsuleRegistry(tmp_path/"copy")
    try:
        r.db.backup(copy.db)
        assert_admission_quiescent(copy.db)
        restored=MiniAppAdmission(TelegramControlPlane(copy),clock=lambda:NOW+1)
        with pytest.raises(PermissionError):restored.issue(*users[0])
        restored.clock=lambda:NOW+121
        fresh=restored.issue(*users[0])
        with pytest.raises(PermissionError):restored.redeem(fresh,signed(),BOT)
    finally:copy.close()


@pytest.mark.parametrize("value",[10**500,1e300,0])
def test_out_of_range_wall_clock_denied(store,value):
    r,p,a,users=store;a.clock=lambda:value
    with pytest.raises(PermissionError):a.issue(*users[0])
