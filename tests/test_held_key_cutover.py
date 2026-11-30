from pathlib import Path
from unittest.mock import AsyncMock,patch
import pytest

from app.bound_key_generation import prepare_bound_generation
from app.deployment_plan import build_plan,HOLD,verify_stopped_container
from app.encrypted_credentials import install_encrypted_worker,load_encrypted_worker
from app.encrypted_storage import create_key
from app.held_key_cutover import HeldKeyCutover
from app.max_account_binding import bind_initial,bound_viewer
from app.runtime_lock import RuntimeLock
from app.worker_provision import prepare_worker
from tests.test_deployment_plan import evidence as inspect_evidence

SID='a'*24; OTHER='b'*24; NAME='generation-'+'c'*24


@pytest.fixture
async def selection(tmp_path):
    root=tmp_path.resolve()
    data,keys,backup,control=[root/n for n in ('data','keys','backup','control')]
    for p in (data,keys,backup,control):p.mkdir(mode=0o700)
    params=dict(deployment='d'*24,image='sha256:'+'1'*64,sids=[SID,OTHER],
                data=data,keys=keys,backup=backup)
    base=build_plan(**params)
    for spec in base['services'].values():
        for m in spec['volumes']:Path(m['source']).mkdir(parents=True,exist_ok=True,mode=0o700)
    state=data/'workers'/SID/'state';source=data/'workers'/SID/'secret'
    channel=data/'channels'/SID;old=keys/'workers'/SID/'worker.key'
    create_key(old,'max:'+SID)
    install_encrypted_worker(source,SID,{'session_id':SID,'MAX_TOKEN':'synthetic','MAX_DEVICE_ID':'fixture'},old)
    assert prepare_worker(state,channel,source,SID,101,-10001,b'x'*32,key_path=old)
    await bind_initial(state,source,SID,old,probe=AsyncMock(return_value=100))
    parent=data/'generations'/SID;parent.mkdir(parents=True,mode=0o700)
    new=keys/'generations'/SID/'worker.key';new.parent.mkdir(parents=True,mode=0o700)
    create_key(new,'max:'+SID)
    args=(state,source,parent,SID,old,new)
    receipt=prepare_bound_generation(*args,name=NAME,operator_approved=True)
    return HeldKeyCutover(control,**params,state=state,source=source,parent=parent,
        sid=SID,old_key=old,new_key=new,name=NAME,evidence=receipt)


def apply(s,action,rev,**kw):
    return s.apply(action,expected_revision=rev,**(
        dict(operator_approved=True,verify_stopped=lambda:True,verify_no_effects=lambda:True)|kw))


def test_complete_held_plan_switch_and_terminal_rollback(selection):
    s=selection
    original=apply(s,'initialize',0)
    switched=apply(s,'cutover',1)
    assert switched==s.inspect()
    assert switched['revision']==2 and switched['live_launch_authorized'] is False
    role='worker-'+SID
    for name,spec in switched['plan']['services'].items():
        assert spec['command']==HOLD and spec['network_mode']=='none'
        assert verify_stopped_container(spec,inspect_evidence(spec))['live_launch_authorized'] is False
        if name!=role:assert spec==original['plan']['services'][name]
    mounts={m['target']:m for m in switched['plan']['services'][role]['volumes']}
    folder=Path(mounts['/secret']['source']);key=Path(mounts['/keys']['source'])/'worker.key'
    assert folder==Path(s.args[2])/NAME and key==s.args[-1]
    assert bound_viewer(folder,SID,key,required=True)==100
    assert load_encrypted_worker(folder,SID,key)['session_id']==SID
    rolled=apply(s,'rollback',2)
    assert rolled['plan']==original['plan'] and rolled['revision']==3
    with pytest.raises(PermissionError):apply(s,'cutover',3)


def test_stale_concurrent_and_unverified_transition(selection):
    s=selection
    apply(s,'initialize',0);before=s.path.read_bytes()
    for kw in ({'verify_stopped':lambda:False},{'verify_no_effects':lambda:False},
               {'operator_approved':False},{'verify_stopped':lambda:1}):
        with pytest.raises(PermissionError):apply(s,'cutover',1,**kw)
    with pytest.raises(PermissionError):apply(s,'cutover',0)
    lock=RuntimeLock(s.args[0]/'worker.lock')
    try:
        with pytest.raises(BlockingIOError):apply(s,'cutover',1)
    finally:lock.close()
    assert s.path.read_bytes()==before
    apply(s,'cutover',1)
    with pytest.raises(PermissionError):apply(s,'rollback',2,verify_no_effects=lambda:False)
    assert s.inspect()['phase']=='TARGET'


def test_publication_failure_and_ambiguous_receipt(selection):
    import app.held_key_cutover as module
    s=selection;apply(s,'initialize',0);before=s.path.read_bytes()
    with patch.object(module,'_publish',side_effect=OSError('before publish')):
        with pytest.raises(OSError):apply(s,'cutover',1)
    assert s.path.read_bytes()==before
    real=module._publish
    def lost(*args):
        real(*args);raise OSError('lost receipt')
    with patch.object(module,'_publish',side_effect=lost):
        with pytest.raises(OSError):apply(s,'cutover',1)
    assert s.inspect()['phase']=='TARGET'
    with pytest.raises(PermissionError):apply(s,'cutover',1)
    assert apply(s,'rollback',2)['phase']=='ROLLED_BACK'


def test_tampered_record_and_pair_fail_closed(selection):
    s=selection;apply(s,'initialize',0)
    before=s.path.read_bytes()
    s.path.write_bytes(before.replace(b'"revision":1',b'"revision":true'))
    with pytest.raises(PermissionError):apply(s,'cutover',1)
    s.path.write_bytes(before)
    p=Path(s.args[2])/NAME/'account.enc'
    blob=p.read_bytes();p.write_bytes(blob[:-1]+bytes([blob[-1]^1]))
    with pytest.raises(ValueError):apply(s,'cutover',1)
    assert s.path.read_bytes()==before
