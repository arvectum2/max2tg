from unittest.mock import AsyncMock,patch
import pytest

from app.bound_key_generation import prepare_bound_generation,verify_bound_generation
from app.encrypted_credentials import load_encrypted_worker
from app.encrypted_storage import create_key
from app.max_account_binding import bind_initial,bound_viewer,replace_bound_credentials
from app.runtime_lock import RuntimeLock
from app.worker_provision import prepare_worker
from tests.test_operator_sessions import layout

SID='a'*24
NAME='generation-'+'b'*24


@pytest.fixture
async def generation(tmp_path):
    state,channel,secret,key=layout(tmp_path,SID)
    assert prepare_worker(state,channel,secret,SID,101,-10001,b'x'*32,key_path=key)
    await bind_initial(state,secret,SID,key,probe=AsyncMock(return_value=100))
    parent=tmp_path/'generations';parent.mkdir(mode=0o700)
    keys=tmp_path/'new-keys';keys.mkdir(mode=0o700)
    new=keys/'worker.key';create_key(new,'max:'+SID)
    return state,secret,parent,SID,key,new


def prepare(args,**kw):
    return prepare_bound_generation(*args,name=NAME,operator_approved=True,**kw)


def verify(args,evidence):
    return verify_bound_generation(*args,name=NAME,expected=evidence,operator_approved=True)


def snapshot(folder):
    return {p.name:p.read_bytes() for p in folder.iterdir()}


def test_complete_pair_atomic_publication_and_old_generation_retained(generation):
    state,source,parent,sid,old,new=generation
    before=snapshot(source)
    evidence=prepare(generation);target=parent/NAME
    assert evidence['pair_verified'] is True and evidence['live_launch_authorized'] is False
    assert snapshot(source)==before
    assert set(snapshot(target))=={'max.enc','account.enc'}
    assert load_encrypted_worker(target,sid,new)==load_encrypted_worker(source,sid,old)
    assert bound_viewer(target,sid,new,required=True)==bound_viewer(source,sid,old,required=True)==100
    for path,key in ((target,old),(source,new)):
        with pytest.raises(ValueError):load_encrypted_worker(path,sid,key)
        with pytest.raises(ValueError):bound_viewer(path,sid,key,required=True)
    assert verify(generation,evidence)==evidence
    with pytest.raises(FileExistsError):prepare(generation)
    assert snapshot(source)==before and old.exists() and new.exists()


@pytest.mark.parametrize('fail_at',[1,2])
def test_interrupted_staging_keeps_original_and_publishes_nothing(generation,fail_at):
    import app.bound_key_generation as module
    state,source,parent,sid,old,new=generation
    before=snapshot(source);real=module._write;calls=0
    def write(*args,**kw):
        nonlocal calls
        calls+=1
        if calls==fail_at:raise OSError('synthetic write failure')
        return real(*args,**kw)
    with patch.object(module,'_write',side_effect=write):
        with pytest.raises(OSError):prepare(generation)
    assert not list(parent.iterdir())
    assert snapshot(source)==before
    assert bound_viewer(source,sid,old,required=True)==100
    assert prepare(generation)['pair_verified']


def test_lost_publication_receipt_requires_explicit_readback(generation):
    import app.bound_key_generation as module
    state,source,parent,sid,old,new=generation
    before=snapshot(source);real=module._sync
    def sync(path):
        if path==parent:raise OSError('synthetic lost publication receipt')
        real(path)
    with patch.object(module,'_sync',side_effect=sync):
        with pytest.raises(OSError):prepare(generation)
    assert snapshot(source)==before
    assert set(snapshot(parent/NAME))=={'max.enc','account.enc'}
    with pytest.raises(FileExistsError):prepare(generation)
    assert load_encrypted_worker(parent/NAME,sid,new)==load_encrypted_worker(source,sid,old)


async def test_stale_evidence_after_same_account_credential_replacement(generation):
    state,source,parent,sid,old,new=generation
    evidence=prepare(generation)
    candidate=dict(load_encrypted_worker(source,sid,old),MAX_TOKEN='synthetic-new-value')
    await replace_bound_credentials(state,source,sid,old,candidate,probe=AsyncMock(return_value=100))
    with pytest.raises(PermissionError,match='evidence mismatch'):verify(generation,evidence)


def test_lock_approval_tamper_and_wrong_scope(generation):
    state,source,parent,sid,old,new=generation
    with pytest.raises(PermissionError):prepare_bound_generation(*generation,name=NAME,operator_approved=False)
    lock=RuntimeLock(state/'worker.lock')
    try:
        with pytest.raises(BlockingIOError):prepare(generation)
    finally:lock.close()
    assert not list(parent.iterdir())
    evidence=prepare(generation)
    p=parent/NAME/'account.enc';blob=p.read_bytes();p.write_bytes(blob[:-1]+bytes([blob[-1]^1]))
    with pytest.raises(ValueError):verify(generation,evidence)
    p.write_bytes(blob)
    with pytest.raises(PermissionError):verify(generation,dict(evidence,source_kid='0'*32))
    assert verify(generation,evidence)==evidence


@pytest.mark.parametrize('point',['stage','published'])
def test_actual_abrupt_process_exit_preserves_old_complete_generation(generation,point):
    import subprocess,sys
    state,source,parent,sid,old,new=generation
    before=snapshot(source)
    script="""
import os,sys
from pathlib import Path
import app.bound_key_generation as m
state,source,parent,sid,old,new,name,point=sys.argv[1:]
if point=='stage':
    real=m._write
    def write(*args,**kw):
        real(*args,**kw)
        os._exit(77)
    m._write=write
else:
    real=m._sync
    def sync(path):
        real(path)
        if path==Path(parent):os._exit(77)
    m._sync=sync
m.prepare_bound_generation(state,source,parent,sid,old,new,name=name,operator_approved=True)
"""
    result=subprocess.run([sys.executable,'-B','-c',script,*map(str,generation),NAME,point],
                          capture_output=True,timeout=10)
    assert result.returncode==77
    assert snapshot(source)==before
    assert bound_viewer(source,sid,old,required=True)==100
    lock=RuntimeLock(state/'worker.lock');lock.close()
    if point=='stage':
        assert not (parent/NAME).exists()
        assert all(p.name.startswith('.generation-') for p in parent.iterdir())
        # A fresh explicit operation never promotes an interrupted stage.
        assert prepare(generation)['pair_verified']
    else:
        assert set(snapshot(parent/NAME))=={'max.enc','account.enc'}
        assert load_encrypted_worker(parent/NAME,sid,new)==load_encrypted_worker(source,sid,old)
        with pytest.raises(FileExistsError):prepare(generation)


async def test_new_and_old_complete_generations_use_existing_isolated_loader(generation):
    from app.isolated_transport import isolated_max_client
    state,source,parent,sid,old,new=generation
    evidence=prepare(generation);target=parent/NAME
    assert verify(generation,evidence)==evidence
    # Construction only: no socket, network, external account or send.
    for folder,key in ((target,new),(source,old)):
        async with isolated_max_client(state/'absent.sock',folder,sid,key_path=key,require_account_binding=True) as client:
            assert client._expected_viewer==100
            assert client.token==load_encrypted_worker(folder,sid,key)['MAX_TOKEN']
    for folder,key in ((target,old),(source,new)):
        with pytest.raises(ValueError):
            async with isolated_max_client(state/'absent.sock',folder,sid,key_path=key,require_account_binding=True):pass
