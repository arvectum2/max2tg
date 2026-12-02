"""Real stopped gateway/worker state, synthetic messenger boundaries."""
import sqlite3,tempfile,shutil
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest
from app.capsule_registry import CapsuleRegistry
from app.shared_onboarding import SharedOnboarding
from app.worker_secrets import install_worker_secret
from app.worker_provision import prepare_worker,check_worker
from app.shared_gateway_runtime import SharedGatewayRuntime
from app.isolated_worker_runtime import IsolatedWorkerRuntime
from app.max_client import MaxMessage
from app.recovery_manifest import RecoveryAnchor
from app.coordinated_backup import capture_delivery_state,materialize_verified,GATEWAY,WORKER,quiesce_miniapp_for_backup
from app.restored_start_gate import launch_verified_restore
from app.encrypted_storage import create_key
from app.encrypted_credentials import install_encrypted_worker
from app.encrypted_backup import encrypt_snapshot,materialize_encrypted
from app.runtime_lock import RuntimeLock
from tests.test_shared_onboarding import bot
from tests.test_shared_gateway_ipc import FakeMaxClient,_telegram_update

class Max(FakeMaxClient):
    def on_message(self,callback):self.callback=callback
    async def telegram_echo_tg_id(self,msg):return None

@pytest.mark.asyncio
@pytest.mark.parametrize("strict_binding",[False,True])
async def test_capture_and_materialize_real_stopped_runtime(tmp_path,strict_binding,monkeypatch):
    with tempfile.TemporaryDirectory(prefix='m2bk-',dir='/tmp') as short:
        base=Path(short);registry=CapsuleRegistry(base/'registry');o=SharedOnboarding(registry);b=bot();states={};channels={};workers=[];sessions=[]
        for i in range(2):
            actor=101+i;forum=-100001-i;req=f'{i+1:024x}';b=bot(actor,forum);sid=o.reserve(req,actor,forum);await o.verify_forum(req,b)
            folders=[base/f'{n}{i}' for n in ('state','channel','secret')]
            for p in folders:p.mkdir(mode=0o700)
            state,channel,secret=folders;install_worker_secret(secret,sid,{'session_id':sid,'MAX_TOKEN':'synthetic-private','MAX_DEVICE_ID':'synthetic'});key=o.ipc_key(req)
            assert prepare_worker(*folders,sid,actor,forum,key.read_bytes())
            def check(s,a,f,k):return check_worker(*folders,s,a,f,k.read_bytes())
            o.confirm_provisioned(req,check=check);await o.activate(req,b,check=check);o.plane.bind_topic(sid,42,77,actor)
            states[sid]=state;channels[sid]=channel;sessions.append((sid,actor,forum))
            workers.append(IsolatedWorkerRuntime(sid,state,channel,state/'key',forum,actor,Max()))
        output=base/'backups';restores=base/'restores';anchor_dir=base/'anchor'
        for p in (output,restores,anchor_dir):p.mkdir(mode=0o700)
        anchor=RecoveryAnchor(anchor_dir);b=bot();b.send_message=AsyncMock(side_effect=lambda **kw: NS(message_id=777,chat=NS(id=kw['chat_id']),message_thread_id=77));g=SharedGatewayRuntime(registry,b,channels=channels,external_only=True)
        def capture(name,workers=states,**kw):return capture_delivery_state(registry.root,workers,output,anchor,name=name,provisioning_stopped=True,**kw)
        try:
            await g.start()
            for w,(sid,actor,forum) in zip(workers,sessions):
                await w.start();assert await w.on_message(MaxMessage(chat_id=42,message_id='123',text='synthetic outgoing'))=='PENDING';await w.drain_once()
                assert await g.engine.accept(_telegram_update(actor,actor,forum,77,'synthetic incoming'))=='ACKED'
            await g.drain_once()
            for w in workers:await w.drain_once()
            assert g.egress.counts()=={'SENT':2};assert g.inbox.counts()=={'ACKED':2}
            with pytest.raises(BlockingIOError):capture('snapshot-running')
        finally:await g.close()
        # Gateway stopped but worker locks still held.
        try:
            with pytest.raises(BlockingIOError):capture('snapshot-worker-running')
        finally:
            for w in workers:await w.close()
            registry.close()
        assert not list(output.iterdir())
        provision=RuntimeLock(registry.root/'shared-provisioning.lock',shared=True)
        try:
            with pytest.raises(BlockingIOError):capture('snapshot-provisioning')
        finally:provision.close()
        with pytest.raises(PermissionError,match='every external capsule'):capture('snapshot-partial',workers={sessions[0][0]:states[sessions[0][0]]})
        assert not list(output.iterdir())
        # Refuse to snapshot an invitation even if its wall-clock expiry
        # has passed. This is a disposable fixture, not a live registry.
        from app.miniapp_admission import MiniAppAdmission
        from app.telegram_control_plane import TelegramControlPlane
        rr=CapsuleRegistry(registry.root)
        try:
            sid,actor,_=sessions[0]
            rr.set_active(sid,False)
            admission=MiniAppAdmission(TelegramControlPlane(rr))
            admission.issue(actor,admission.plane.owner(actor),sid)
            rr.db.execute('UPDATE miniapp_grants SET expires=0')
            with pytest.raises(PermissionError,match='Unrevoked Mini App invitation'):
                capture('snapshot-pending-admission')
            assert not list(output.iterdir()) and not anchor.path.exists()
            with pytest.raises(PermissionError):quiesce_miniapp_for_backup(registry.root,states,anchor,provisioning_stopped=True,operator_approved=False)
            with pytest.raises(PermissionError):quiesce_miniapp_for_backup(registry.root,{sid:states[sid]},anchor,provisioning_stopped=True,operator_approved=True)
            assert quiesce_miniapp_for_backup(registry.root,states,anchor,provisioning_stopped=True,operator_approved=True)=={'revoked_invitations':1,'cancelled_requests':0}
            assert quiesce_miniapp_for_backup(registry.root,states,anchor,provisioning_stopped=True,operator_approved=True)=={'revoked_invitations':0,'cancelled_requests':0}
            rr.set_active(sid,True)
        finally:rr.close()
        target,record=capture('snapshot-001');assert len(record['manifest'])==11
        restored,evidence=materialize_verified(target,restores,anchor,name='snapshot-restore');assert evidence['members']==11 and evidence['structural_only']
        assert not any('secret' in n or n.endswith('key') for n in record['manifest'])
        for p in restored.iterdir():assert b'synthetic-private' not in p.read_bytes()
        with closing(sqlite3.connect((restored/'gateway-inbox.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute("SELECT count(*) FROM telegram_ingress WHERE status='ACKED'").fetchone()[0]==2
        for sid,_,_ in sessions:
            with closing(sqlite3.connect((restored/f'{sid}-to-telegram.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True)) as db:assert db.execute("SELECT telegram_id FROM worker_telegram_intents WHERE status='SENT'").fetchone()[0]==777
        with pytest.raises(FileExistsError):materialize_verified(target,restores,anchor,name='snapshot-restore')
        # Actual reconstructed runtime layout, independent retained secrets/keys.
        archive_dir=base/'archive';archive_dir.mkdir(mode=0o700);archive_keys=base/'archive-keys';archive_keys.mkdir(mode=0o700);bk=archive_keys/'backup.key';create_key(bk,'backup:'+record['epoch']);archive=archive_dir/'snapshot.enc';assert encrypt_snapshot(target,archive,bk,anchor)['members']==11
        restored,_=materialize_encrypted(archive,bk,restores,anchor,name='snapshot-encrypted-restore')
        newroot=base/'newregistry';newroot.mkdir(mode=0o700);(newroot/'tenants').mkdir(mode=0o700)
        for n in GATEWAY:shutil.copy2(restored/f'gateway-{n}',newroot/n)
        for n in ('shared-gateway.lock','shared-provisioning.lock'):(newroot/n).touch(mode=0o600)
        layout={};secret_keys={}
        for i,(sid,actor,forum) in enumerate(sessions):
            state=base/f'newstate{i}';channel=base/f'newchannel{i}';secret=base/f'newsecret{i}'
            for p in (state,channel,secret):p.mkdir(mode=0o700)
            for n in WORKER:shutil.copy2(restored/f'{sid}-{n}',state/n)
            (state/'worker.lock').touch(mode=0o600);shutil.copy2(states[sid]/'key',state/'key')
            capsule=newroot/'tenants'/sid;capsule.mkdir(mode=0o700);shutil.copy2(state/'key',capsule/'telegram-ipc.key')
            key_dir=base/f'newkeys{i}';key_dir.mkdir(mode=0o700);kp=key_dir/'worker.key';create_key(kp,'max:'+sid);install_encrypted_worker(secret,sid,{'session_id':sid,'MAX_TOKEN':'synthetic-private','MAX_DEVICE_ID':'synthetic'},kp);secret_keys[sid]=kp;layout[sid]=(state,channel,secret)
        async def start():
            assert anchor._load()['dirty']
            rr=CapsuleRegistry(newroot);gg=SharedGatewayRuntime(rr,b,channels={sid:p[1] for sid,p in layout.items()},external_only=True);ww=[]
            try:
                await gg.start()
                for sid,actor,forum in sessions:
                    state,channel,_=layout[sid];w=IsolatedWorkerRuntime(sid,state,channel,state/'key',forum,actor,Max());ww.append(w);await w.start()
                    await w.on_message(MaxMessage(chat_id=42,message_id='123',text='synthetic outgoing'));await w.drain_once()
                await gg.drain_once();assert gg.egress.counts()=={'SENT':2};assert gg.inbox.counts()=={'ACKED':2};return 'started'
            finally:
                for w in ww:await w.close()
                await gg.close();rr.close()
        unexpected=AsyncMock(side_effect=AssertionError('Must not start'))
        k=layout[sessions[0][0]][0]/'key';original=k.read_bytes();k.write_bytes(b'z'*32)
        with pytest.raises(PermissionError,match='IPC key mismatch'):await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
        k.write_bytes(original)
        sidecar=newroot/'inbox.sqlite3-wal';sidecar.touch(mode=0o600)
        with pytest.raises(PermissionError,match='sidecar'):await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
        sidecar.unlink()
        corrupt=newroot/'inbox.sqlite3';original=corrupt.read_bytes();corrupt.write_bytes(original+b'x')
        with pytest.raises(PermissionError,match='differs'):await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
        corrupt.write_bytes(original);unexpected.assert_not_awaited();assert not anchor._load()['dirty']
        # Even a structurally valid old checkpoint with its own clean
        # anchor cannot reintroduce an unrevoked invitation.
        unsafe=base/'legacy-snapshot';shutil.copytree(restored,unsafe)
        unsafe_anchor_dir=base/'legacy-anchor';unsafe_anchor_dir.mkdir(mode=0o700)
        unsafe_anchor=RecoveryAnchor(unsafe_anchor_dir)
        with closing(sqlite3.connect(unsafe/'gateway-capsules.sqlite3',isolation_level=None)) as db:
            sid,actor,_=sessions[0]
            owner=db.execute('SELECT user_id FROM capsules WHERE session_id=?',(sid,)).fetchone()[0]
            db.execute('INSERT INTO miniapp_grants VALUES(?,?,?,?,?,NULL)',('a'*64,str(actor),owner,sid,0))
            db.execute('PRAGMA journal_mode=DELETE')
        unsafe_anchor.capture(unsafe,set(record['manifest']),quiescent=True)
        shutil.copy2(unsafe/'gateway-capsules.sqlite3',newroot/'capsules.sqlite3')
        try:
            with pytest.raises(PermissionError,match='Unrevoked Mini App invitation'):
                await launch_verified_restore(unsafe_anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
            unexpected.assert_not_awaited()
            assert not unsafe_anchor._load()['dirty']
        finally:shutil.copy2(restored/'gateway-capsules.sqlite3',newroot/'capsules.sqlite3')
        # A clock-less legacy snapshot is not safe merely because its own
        # independent anchor is clean and its grants are quiescent.
        legacy=base/'clockless-snapshot';shutil.copytree(restored,legacy)
        legacy_anchor_dir=base/'clockless-anchor';legacy_anchor_dir.mkdir(mode=0o700)
        legacy_anchor=RecoveryAnchor(legacy_anchor_dir)
        with closing(sqlite3.connect(legacy/'gateway-capsules.sqlite3',isolation_level=None)) as db:
            db.execute('DROP TABLE miniapp_clock_floor')
            db.execute('PRAGMA journal_mode=DELETE')
        legacy_anchor.capture(legacy,set(record['manifest']),quiescent=True)
        shutil.copy2(legacy/'gateway-capsules.sqlite3',newroot/'capsules.sqlite3')
        try:
            with pytest.raises(PermissionError,match='recovery schema'):
                await launch_verified_restore(legacy_anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
            unexpected.assert_not_awaited()
            assert not legacy_anchor._load()['dirty']
            from app.coordinated_backup import migrate_verified_legacy_admission
            import time
            lr=legacy_anchor._load()
            migration_states={sid:parts[0] for sid,parts in layout.items()}
            now=int(time.time())+1
            def migrate(states=migration_states,**overrides):
                kw=dict(provisioning_stopped=True,operator_approved=True,
                        expected_epoch=lr['epoch'],expected_generation=lr['generation'],
                        trusted_history_ceiling=now,trusted_now=now)
                kw.update(overrides)
                return migrate_verified_legacy_admission(newroot,states,legacy_anchor,**kw)
            with pytest.raises(PermissionError,match='clean legacy anchor'):
                migrate(expected_generation=lr['generation']+1)
            with pytest.raises(PermissionError,match='Incomplete legacy checkpoint'):
                migrate({sessions[0][0]:migration_states[sessions[0][0]]})
            held=RuntimeLock(migration_states[sessions[0][0]]/'worker.lock')
            try:
                with pytest.raises(BlockingIOError):migrate()
            finally:held.close()
            member=newroot/'inbox.sqlite3';original=member.read_bytes()
            member.write_bytes(original+b'x')
            try:
                with pytest.raises(PermissionError,match='differs from anchor'):migrate()
            finally:member.write_bytes(original)
            assert not legacy_anchor._load()['dirty']
            from app.miniapp_admission_guard import AdmissionGuard
            guard_dir=base/'migration-guard';guard_dir.mkdir(mode=0o700)
            guard=AdmissionGuard(guard_dir,newroot)
            with guard.locked():
                with pytest.raises(BlockingIOError):migrate(admission_guard=guard)
            for suffix in ('-wal','-shm','-journal'):
                sidecar=newroot/('capsules.sqlite3'+suffix)
                sidecar.write_bytes(b'synthetic sidecar')
                before=(newroot/'capsules.sqlite3').read_bytes()
                with pytest.raises(PermissionError,match='sidecar'):migrate(admission_guard=guard)
                assert sidecar.read_bytes()==b'synthetic sidecar'
                assert (newroot/'capsules.sqlite3').read_bytes()==before
                assert not legacy_anchor._load()['dirty'] and not guard.path.exists()
                sidecar.unlink()
                sidecar.symlink_to(base/'synthetic-missing-target')
                with pytest.raises(PermissionError,match='sidecar'):migrate(admission_guard=guard)
                assert sidecar.is_symlink() and not legacy_anchor._load()['dirty']
                sidecar.unlink()
            guard.path.write_text('{}')
            with pytest.raises(PermissionError,match='Existing admission guard'):
                migrate(admission_guard=guard)
            assert not legacy_anchor._load()['dirty']
            guard.path.unlink()
            result=migrate(admission_guard=guard)
            assert result==dict(cancelled_requests=0,revoked_invitations=0,proof_after=now)
            assert legacy_anchor._load()['dirty']
            with closing(sqlite3.connect(newroot/'capsules.sqlite3')) as db:
                from app.miniapp_admission import clock_record
                assert clock_record(db)==(now,now)
                with guard.locked():assert not guard._check(db)['dirty']
            with closing(sqlite3.connect((newroot/'capsules.sqlite3').as_uri()+'?mode=ro&immutable=1',uri=True)) as db:
                from app.miniapp_admission import guard_binding
                assert guard_binding(db)==guard._load()['binding']
            with pytest.raises(PermissionError,match='clean legacy anchor'):migrate()
            with pytest.raises(PermissionError,match='Dirty anchor'):
                await launch_verified_restore(legacy_anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
            unexpected.assert_not_awaited()
            # Even a failed migration after the dirty write must not enable
            # rollback to the old authority or silently clean the anchor.
            shutil.copy2(legacy/'gateway-capsules.sqlite3',newroot/'capsules.sqlite3')
            faildir=base/'clockless-failed-anchor';faildir.mkdir(mode=0o700)
            failanchor=RecoveryAnchor(faildir)
            fr=failanchor.capture(legacy,set(record['manifest']),quiescent=True)
            with pytest.raises(PermissionError,match='Historical|historical'):
                migrate_verified_legacy_admission(newroot,migration_states,failanchor,
                    provisioning_stopped=True,operator_approved=True,
                    expected_epoch=fr['epoch'],expected_generation=fr['generation'],
                    trusted_history_ceiling=now+1,trusted_now=now)
            assert failanchor._load()['dirty']
            assert (newroot/'capsules.sqlite3').read_bytes()==(legacy/'gateway-capsules.sqlite3').read_bytes()
            with pytest.raises(PermissionError,match='Dirty anchor'):
                await launch_verified_restore(failanchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
            unexpected.assert_not_awaited()
            # Migration committed but final guard publication failed. Both
            # independent barriers must prevent startup, not auto-reconcile.
            shutil.copy2(legacy/'gateway-capsules.sqlite3',newroot/'capsules.sqlite3')
            postdir=base/'post-migration-anchor';postdir.mkdir(mode=0o700)
            postanchor=RecoveryAnchor(postdir)
            pr=postanchor.capture(legacy,set(record['manifest']),quiescent=True)
            postguarddir=base/'post-migration-guard';postguarddir.mkdir(mode=0o700)
            postguard=AdmissionGuard(postguarddir,newroot)
            import app.miniapp_admission_guard as guard_module
            publish=guard_module._publish
            def fail_clean(path,data):
                if path==postguard.path and not data['dirty']:
                    raise OSError('synthetic final guard failure')
                return publish(path,data)
            with monkeypatch.context() as mp:
                mp.setattr(guard_module,'_publish',fail_clean)
                with pytest.raises(OSError,match='synthetic final guard failure'):
                    migrate_verified_legacy_admission(newroot,migration_states,postanchor,
                        provisioning_stopped=True,operator_approved=True,
                        expected_epoch=pr['epoch'],expected_generation=pr['generation'],
                        trusted_history_ceiling=now,trusted_now=now,admission_guard=postguard)
            assert postanchor._load()['dirty'] and postguard._load()['dirty']
            with pytest.raises(PermissionError,match='Dirty anchor'):
                await launch_verified_restore(postanchor,newroot,layout,secret_keys=secret_keys,start=unexpected,admission_guard=postguard)
            unexpected.assert_not_awaited()
        finally:shutil.copy2(restored/'gateway-capsules.sqlite3',newroot/'capsules.sqlite3')
        # Account binding must be authenticated before burning the restore anchor.
        from app.encrypted_storage import install_envelope
        sid=sessions[0][0];pin=layout[sid][2]/'account.enc'
        with pytest.raises(ValueError,match='binding policy'):
            await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected,require_account_binding=1)
        with pytest.raises(PermissionError,match='Encrypted account binding required'):
            await launch_verified_restore(anchor,newroot,layout,secret_keys={},start=unexpected,require_account_binding=True)
        with pytest.raises(PermissionError,match='MAX account binding required'):
            await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected,require_account_binding=True)
        pin.write_bytes(b'INVALID SYNTHETIC ENVELOPE');pin.chmod(0o600)
        with pytest.raises(ValueError):
            await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
        pin.unlink()
        unexpected.assert_not_awaited()
        assert not anchor._load()['dirty']
        if strict_binding:
            for i,(sid,_,_) in enumerate(sessions):
                install_envelope(layout[sid][2]/'account.enc',str(100+i).encode(),secret_keys[sid],'max:'+sid,'account-binding')
        assert await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=start,require_account_binding=strict_binding)=='started'
        with pytest.raises(PermissionError,match='Dirty anchor'):await launch_verified_restore(anchor,newroot,layout,secret_keys=secret_keys,start=unexpected)
        unexpected.assert_not_awaited()
        with pytest.raises(PermissionError,match='Dirty epoch'):capture('snapshot-dirty')
        assert not (output/'snapshot-dirty').exists()
        with pytest.raises(PermissionError):materialize_verified(target,restores,anchor,name='snapshot-denied')
        assert not (restores/'snapshot-denied').exists()
        assert b.send_message.await_count==2
