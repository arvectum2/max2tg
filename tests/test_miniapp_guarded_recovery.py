"""Synthetic stopped cohort with independent admission guard and restore anchor."""
from contextlib import closing
import shutil
import sqlite3
from unittest.mock import AsyncMock
import pytest
from app.capsule_registry import CapsuleRegistry
from app.shared_onboarding import SharedOnboarding
from app.worker_secrets import install_worker_secret
from app.worker_provision import prepare_worker,check_worker
from app.shared_gateway_runtime import SharedGatewayRuntime
from app.isolated_worker_runtime import IsolatedWorkerRuntime
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from app.recovery_manifest import RecoveryAnchor
from app.coordinated_backup import capture_delivery_state,quiesce_miniapp_for_backup,GATEWAY,WORKER
from app.restored_start_gate import launch_verified_restore
from tests.test_shared_onboarding import bot,REQ,ACTOR,FORUM
from tests.test_coordinated_backup import Max


async def test_guarded_checkpoint_and_restore_refuse_omission(tmp_path):
    registry=CapsuleRegistry(tmp_path/'registry');o=SharedOnboarding(registry);b=bot()
    sid=o.reserve(REQ,ACTOR,FORUM);await o.verify_forum(REQ,b)
    state,channel,secret,guardroot,anchorroot,output=[tmp_path/n for n in ('state','channel','secret','guard','anchor','backup')]
    for p in (state,channel,secret,guardroot,anchorroot,output):p.mkdir(mode=0o700)
    install_worker_secret(secret,sid,{'session_id':sid,'MAX_TOKEN':'synthetic-private','MAX_DEVICE_ID':'synthetic'})
    key=o.ipc_key(REQ)
    assert prepare_worker(state,channel,secret,sid,ACTOR,FORUM,key.read_bytes())
    def check(s,a,f,k):return check_worker(state,channel,secret,s,a,f,k.read_bytes())
    o.confirm_provisioned(REQ,check=check)
    # No real MAX/Telegram calls; create only synthetic runtime state.
    gateway=SharedGatewayRuntime(registry,b,channels={sid:channel},external_only=True)
    worker=IsolatedWorkerRuntime(sid,state,channel,state/'key',FORUM,ACTOR,Max())
    worker.topics.set_topic(7000,100,"synthetic")
    await gateway.close();await worker.close()
    low=MiniAppAdmission(o.plane);WindowOwner(low,verify_stopped=lambda _:False)
    guard=AdmissionGuard(guardroot,registry.root);guard.provision(registry.db,operator_approved=True,writers_stopped=True)
    anchor=RecoveryAnchor(anchorroot)
    admission=GuardedMiniAppAdmission(o.plane,guard)
    admission.issue(ACTOR,o.plane.owner(ACTOR),sid)
    registry.close()
    states={sid:state}
    def capture(name,**kw):
        return capture_delivery_state(registry.root,states,output,anchor,name=name,provisioning_stopped=True,**kw)
    def quiesce(**kw):
        return quiesce_miniapp_for_backup(registry.root,states,anchor,provisioning_stopped=True,operator_approved=True,**kw)
    with pytest.raises(PermissionError,match='Retained admission guard'):capture('snapshot-missing')
    with pytest.raises(PermissionError,match='Retained admission guard'):quiesce()
    with pytest.raises(PermissionError,match='Unrevoked'):capture('snapshot-pending',admission_guard=guard)
    assert quiesce(admission_guard=guard)['revoked_invitations']==1
    target,record=capture('snapshot-safe',admission_guard=guard)
    # Restore into an empty layout at the retained logical path. Preserve the
    # stopped original, including WAL/SHM, rather than overlaying database files.
    oldroot=registry.root.with_name('registry-original')
    oldstate=state.with_name('state-original')
    registry.root.rename(oldroot);state.rename(oldstate)
    registry.root.mkdir(mode=0o700);state.mkdir(mode=0o700)
    shutil.copytree(oldroot/'tenants',registry.root/'tenants')
    shutil.copy2(oldstate/'key',state/'key')
    for n in ('shared-gateway.lock','shared-provisioning.lock'):
        (registry.root/n).touch(mode=0o600)
    (state/'worker.lock').touch(mode=0o600)
    for n in GATEWAY:shutil.copy2(target/f'gateway-{n}',registry.root/n)
    for n in WORKER:shutil.copy2(target/f'{sid}-{n}',state/n)
    layout={sid:(state,channel,secret)}
    start=AsyncMock(return_value='started')
    with pytest.raises(PermissionError,match='Retained admission guard'):
        await launch_verified_restore(anchor,registry.root,layout,start=start)
    start.assert_not_awaited()
    original=guard.path.read_bytes()
    guard.path.write_text('{}')
    with pytest.raises(PermissionError):
        await launch_verified_restore(anchor,registry.root,layout,start=start,admission_guard=guard)
    guard.path.write_bytes(original)
    start.assert_not_awaited();assert not anchor._load()['dirty']
    assert await launch_verified_restore(anchor,registry.root,layout,start=start,admission_guard=guard)=='started'
    start.assert_awaited_once();assert anchor._load()['dirty']
    with closing(sqlite3.connect(registry.db_path)) as db:
        assert db.execute('SELECT count(*) FROM admission_guard_binding').fetchone()[0]==1
