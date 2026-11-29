import asyncio
import json
import pytest
from app.miniapp_worker_fence import WorkerWindowFence
from app.miniapp_window_owner import WindowOwner
from app.miniapp_window_lifecycle import WindowLifecycle
from app.runtime_lock import RuntimeLock
from tests.test_miniapp_admission import BOT,signed
from tests.test_miniapp_window_owner import pending,reserve

pytest_plugins=("tests.test_miniapp_admission",)


@pytest.fixture
def window(store,tmp_path):
    r,p,a,users=store
    actor,owner,sid=users[0];forum=-100111
    r.configure_external_shared(sid,forum)
    state=tmp_path/'external-state';state.mkdir(mode=0o700)
    acl=state/'worker-acl.json';acl.write_text(json.dumps({'sid':sid,'actor':actor,'forum':forum}));acl.chmod(0o600)
    token,key=pending(a,users[0])
    with WorkerWindowFence(p,state,sid=sid,actor=actor,owner=owner,forum=forum) as f:
        w=WindowOwner(a,verify_stopped=f.verify);reserve(w,key,users[0])
        yield r,a,token,w,f,WindowLifecycle(w,f)


async def test_completed_window_retires_before_releasing_worker(window):
    r,a,token,w,f,life=window
    async def operation(res):
        assert w.valid()
        with pytest.raises(BlockingIOError):RuntimeLock(f.state/'worker.lock')
    def retire(res):
        assert w._record()['state']=='STOPPING'
        assert f.verify(res.sid)
        return True
    assert await life.run(operate=operation,retire_and_verify=retire)=={
        'state':'RETIRED','reason':'COMPLETED','browser_launch_authorized':False}
    assert a.request_state(token,signed(),BOT)=='CANCELLED'
    with pytest.raises(PermissionError):await life.run(operate=operation,retire_and_verify=retire)


async def test_cancellation_stops_cooperative_adapter(window):
    r,a,token,w,f,life=window
    stopped=asyncio.Event()
    async def operation(res):
        a.request_state(token,signed(),BOT,cancel=True)
        try:await asyncio.sleep(60)
        finally:stopped.set()
    def retire(res):
        assert stopped.is_set() and f.verify(res.sid)
        return True
    result=await life.run(operate=operation,retire_and_verify=retire)
    assert result['reason']=='INVALID' and result['state']=='RETIRED'


async def test_operation_failure_and_retirement_failure(window):
    r,a,token,w,f,life=window
    async def operation(res):raise RuntimeError('synthetic operation failure')
    with pytest.raises(PermissionError,match='retirement unverified'):
        await life.run(operate=operation,retire_and_verify=lambda _:False)
    assert w._record()['state']=='STOPPING'
    assert not w.valid()
