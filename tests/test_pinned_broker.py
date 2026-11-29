import asyncio,socket,time,tempfile
from unittest.mock import AsyncMock
from pathlib import Path
import pytest
from app.pinned_broker import PinnedBroker
from app.linux_egress_policy import BrokerPins

SID='a'*24


def pins(seconds=60):return BrokerPins.parse({'max-text':['8.8.8.8'],'telegram':['9.9.9.9'],'expires_at':int(time.time())+seconds})


@pytest.fixture
def channels():
    with tempfile.TemporaryDirectory(prefix='m2pin-',dir='/tmp') as d:
        root=Path(d).resolve();result={SID:root/'max','telegram':root/'tg'}
        for p in result.values():p.mkdir(mode=0o700)
        yield result


async def request(path,host):
    r,w=await asyncio.open_unix_connection(str(path/'proxy.sock'));w.write(f'CONNECT {host}:443 HTTP/1.1\r\nHost: {host}\r\n\r\n'.encode());await w.drain();return r,w,await asyncio.wait_for(r.readuntil(b'\r\n\r\n'),2)


@pytest.mark.asyncio
async def test_roles_expiry_and_live_tunnel_shutdown(channels):
    calls=[]
    async def echo(r,w):
        try:
            while data:=await r.read(32):w.write(data);await w.drain()
        finally:w.close();await w.wait_closed()
    listener=await asyncio.start_server(echo,'127.0.0.1',0)
    async def dial(*args,**kw):
        calls.append((args,kw));return await asyncio.open_connection('127.0.0.1',listener.sockets[0].getsockname()[1])
    broker=PinnedBroker(pins(5),channels,dial=dial);stop=asyncio.Event();task=asyncio.create_task(broker.serve(stop));writers=[];readers=[]
    try:
        await asyncio.wait_for(broker.ready.wait(),2)
        for role,host in ((SID,'api.telegram.org'),('telegram','api.oneme.ru')):
            r,w,head=await request(channels[role],host);writers.append(w);assert b'403' in head
        assert not calls
        for role,host,ip in ((SID,'api.oneme.ru','8.8.8.8'),('telegram','api.telegram.org','9.9.9.9')):
            r,w,head=await request(channels[role],host);writers.append(w);readers.append(r);assert b'200' in head;w.write(b'echo');await w.drain();assert await r.readexactly(4)==b'echo';assert calls[-1]==((ip,443),{'family':socket.AF_INET,'flags':socket.AI_NUMERICHOST})
        assert await asyncio.wait_for(task,6)=='EXPIRED'
        for r in readers:assert await asyncio.wait_for(r.read(),2)==b''
        assert not broker.ready.is_set() and not any((p/'proxy.sock').exists() for p in channels.values())
        assert not any(s.tasks for s in broker.servers.values())
        with pytest.raises(PermissionError):await broker.serve(stop)
    finally:
        stop.set();await asyncio.gather(task,return_exceptions=True)
        for w in writers:w.close();await w.wait_closed()
        listener.close();await listener.wait_closed()


def test_bad_layout_refused(channels):
    with pytest.raises(PermissionError):PinnedBroker(pins(),{SID:channels[SID],'telegram':channels[SID]})
    with pytest.raises(ValueError):PinnedBroker(pins(),{SID:channels[SID]})
    link=channels[SID].parent/'link';link.symlink_to(channels[SID])
    with pytest.raises(PermissionError):PinnedBroker(pins(),{SID:link,'telegram':channels['telegram']})
    (channels[SID]/'foreign').touch()
    with pytest.raises(PermissionError):PinnedBroker(pins(),channels)


@pytest.mark.asyncio
async def test_partial_startup_rolls_back_without_touching_foreign_file(channels):
    dial=AsyncMock();broker=PinnedBroker(pins(),channels,dial=dial)
    p=channels['telegram']/'proxy.sock';p.write_text('foreign')
    with pytest.raises(PermissionError):await broker.serve(asyncio.Event())
    assert not (channels[SID]/'proxy.sock').exists() and p.read_text()=='foreign';assert not broker.ready.is_set();dial.assert_not_awaited()


@pytest.mark.asyncio
async def test_expiry_during_dial_closes_upstream(channels):
    broker=PinnedBroker(pins(),channels);broker._accepting=True;broker._deadline=time.monotonic()+10
    writer=AsyncMock();writer.close=lambda:None
    async def dial(*_,**kw):broker._deadline=time.monotonic()-1;return None,writer
    broker._dial=dial
    with pytest.raises(PermissionError):await broker._connect('max-text','api.oneme.ru:443')
    writer.wait_closed.assert_awaited_once()


async def test_guarded_broker_preclosed_lifeline_never_admits(channels):
    import os
    rd,wr=os.pipe()
    os.close(wr)
    broker=PinnedBroker(pins(),channels)
    stop=asyncio.Event()
    assert await broker.serve_guarded(stop,lifeline_fd=rd)==('STOPPED','EOF')
    assert stop.is_set() and not broker.ready.is_set()
    assert all(not (p/'proxy.sock').exists() for p in channels.values())


async def test_guarded_broker_lifeline_loss_after_ready(channels):
    import os
    rd,wr=os.pipe()
    broker=PinnedBroker(pins(),channels)
    stop=asyncio.Event()
    task=asyncio.create_task(broker.serve_guarded(stop,lifeline_fd=rd))
    try:
        await asyncio.wait_for(broker.ready.wait(),2)
        os.close(wr);wr=None
        assert await asyncio.wait_for(task,2)==('STOPPED','EOF')
        assert not broker.ready.is_set() and not broker._streams
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
    finally:
        if wr is not None:os.close(wr)
        stop.set()
        await asyncio.gather(task,return_exceptions=True)


async def test_leased_broker_never_admits_without_initial_renewal(channels):
    import os
    rd,wr=os.pipe()
    broker=PinnedBroker(pins(),channels)
    stop=asyncio.Event()
    task=asyncio.create_task(broker.serve_leased(stop,lease_fd=rd,seconds=1))
    try:
        await asyncio.sleep(.05)
        assert not broker.ready.is_set()
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
        assert await asyncio.wait_for(task,2)==('STOPPED','LEASE_EXPIRED')
        assert not broker.ready.is_set()
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
    finally:
        os.close(wr)
        stop.set()
        await asyncio.gather(task,return_exceptions=True)


async def test_leased_broker_expires_with_writer_open(channels):
    import os
    from app.controller_lease import renew
    rd,wr=os.pipe()
    broker=PinnedBroker(pins(),channels)
    stop=asyncio.Event()
    task=asyncio.create_task(broker.serve_leased(stop,lease_fd=rd,seconds=1))
    try:
        renew(wr)
        await asyncio.wait_for(broker.ready.wait(),.5)
        assert await asyncio.wait_for(task,2)==('STOPPED','LEASE_EXPIRED')
        assert not broker.ready.is_set() and not broker._streams
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
    finally:
        os.close(wr)
        stop.set()
        await asyncio.gather(task,return_exceptions=True)


async def test_actual_service_loop_reports_progress_and_stops(channels):
    import os
    from app.controller_lease import ControllerLease
    rd,wr=os.pipe()
    b=PinnedBroker(pins(),channels)
    stop=asyncio.Event()
    watchdog_stop=asyncio.Event()
    try:
        with ControllerLease(rd,watchdog_stop,seconds=1) as lease:
            task=asyncio.create_task(b.serve(stop,progress_fd=wr))
            await asyncio.wait_for(lease.ready.wait(),.5)
            assert b.ready.is_set() and lease.valid()
            await asyncio.sleep(1.2)
            assert lease.valid()
            stop.set()
            assert await task=='STOPPED'
            await asyncio.wait_for(watchdog_stop.wait(),2)
            assert lease.reason=='LEASE_EXPIRED'
    finally:os.close(wr)


async def test_progress_writer_loss_closes_actual_service(channels):
    import os
    rd,wr=os.pipe()
    b=PinnedBroker(pins(),channels)
    os.close(rd)
    try:
        with pytest.raises(BrokenPipeError):
            await b.serve(asyncio.Event(),progress_fd=wr)
        assert not b.ready.is_set()
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
    finally:os.close(wr)


async def test_gated_progress_cannot_admit_early_and_revocation_is_terminal(channels):
    import os
    from app.controller_lease import ControllerLease
    rd,wr=os.pipe()
    dial=AsyncMock()
    b=PinnedBroker(pins(),channels,dial=dial)
    stop=asyncio.Event()
    gate=asyncio.Event()
    try:
        with ControllerLease(rd,asyncio.Event(),seconds=2) as lease:
            task=asyncio.create_task(b.serve(stop,progress_fd=wr,admission=gate))
            await asyncio.wait_for(lease.ready.wait(),1)
            assert not b.ready.is_set() and lease.valid()
            r,w,head=await request(channels[SID],'api.oneme.ru')
            assert b'403' in head
            w.close();await w.wait_closed()
            dial.assert_not_awaited()
            gate.set()
            await asyncio.wait_for(b.ready.wait(),1)
            assert lease.valid()
            gate.clear()
            r,w,head=await request(channels[SID],'api.oneme.ru')
            assert b'403' in head
            w.close();await w.wait_closed()
            dial.assert_not_awaited()
            assert await asyncio.wait_for(task,1)=='STOPPED'
            assert not b.ready.is_set()
            gate.set()
            with pytest.raises(PermissionError):await b.serve(stop)
    finally:
        os.close(wr)


async def test_gate_without_progress_denied(channels):
    b=PinnedBroker(pins(),channels)
    with pytest.raises(ValueError):
        await b.serve(asyncio.Event(),admission=asyncio.Event())
    assert all(not (p/'proxy.sock').exists() for p in channels.values())


async def test_initially_open_gate_denied(channels):
    import os
    rd,wr=os.pipe()
    b=PinnedBroker(pins(),channels)
    gate=asyncio.Event();gate.set()
    try:
        with pytest.raises(ValueError):
            await b.serve(asyncio.Event(),progress_fd=wr,admission=gate)
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
    finally:os.close(rd);os.close(wr)


async def test_rotation_drains_inflight_dial_before_kernel_callback(channels):
    from app.egress_policy import EgressDenied
    entered=asyncio.Event();exited=asyncio.Event();updates=[]
    old=pins()
    new=BrokerPins.parse(dict(old.record(),**{'max-text':['1.1.1.1'],'expires_at':old.expires_at+20}))
    async def dial(*args,**kwargs):
        entered.set()
        try:await asyncio.Event().wait()
        finally:exited.set()
    b=PinnedBroker(old,channels,dial=dial);stop=asyncio.Event()
    service=asyncio.create_task(b.serve(stop))
    inflight=None
    try:
        await asyncio.wait_for(b.ready.wait(),1)
        inflight=asyncio.create_task(b._connect('max-text','api.oneme.ru:443'))
        await asyncio.wait_for(entered.wait(),1)
        async def update(a,z):
            assert (a,z)==(old,new) and exited.is_set() and inflight.done()
            assert not b._dials and not b.ready.is_set()
            with pytest.raises(EgressDenied):await b._connect('telegram','api.telegram.org:443')
            updates.append(True)
            return {'verified':True,'pins':2,'rotated':True,'live_launch_authorized':False}
        await b.rotate(new,verified_update=update)
        assert updates==[True] and b.ready.is_set() and b.pins==new
        assert isinstance(inflight.exception(),EgressDenied)
    finally:
        stop.set()
        if inflight is not None:await asyncio.gather(inflight,return_exceptions=True)
        await asyncio.gather(service,return_exceptions=True)


async def test_uncooperative_dial_prevents_kernel_mutation(channels):
    from app.egress_policy import EgressDenied
    entered=asyncio.Event();cancelled=asyncio.Event();release=asyncio.Event()
    old=pins();new=BrokerPins.parse(dict(old.record(),expires_at=old.expires_at+20))
    async def dial(*args,**kwargs):
        entered.set()
        try:await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set();await release.wait();raise
    b=PinnedBroker(old,channels,dial=dial);stop=asyncio.Event()
    service=asyncio.create_task(b.serve(stop));inflight=None
    update=AsyncMock()
    try:
        await asyncio.wait_for(b.ready.wait(),1)
        inflight=asyncio.create_task(b._connect('max-text','api.oneme.ru:443'))
        await asyncio.wait_for(entered.wait(),1)
        with pytest.raises(EgressDenied,match='Unverified dial quiescence'):
            await b.rotate(new,verified_update=update)
        assert cancelled.is_set() and b._failed and not b.ready.is_set()
        update.assert_not_awaited()
        assert await asyncio.wait_for(service,2)=='ROTATION_FAILED'
    finally:
        release.set();stop.set()
        if inflight is not None:await asyncio.gather(inflight,return_exceptions=True)
        await asyncio.gather(service,return_exceptions=True)


async def test_leased_wait_cannot_be_bypassed_by_another_entrypoint(channels):
    import os
    from app.controller_lease import renew
    rd,wr=os.pipe();other_rd,other_wr=os.pipe()
    b=PinnedBroker(pins(),channels)
    stop=asyncio.Event()
    task=asyncio.create_task(b.serve_leased(stop,lease_fd=rd,seconds=5))
    try:
        await asyncio.sleep(0)
        assert b._used and b._lease is not None
        with pytest.raises(PermissionError):await b.serve(asyncio.Event())
        with pytest.raises(PermissionError):await b.serve_guarded(asyncio.Event(),lifeline_fd=other_rd)
        with pytest.raises(PermissionError):await b.serve_leased(asyncio.Event(),lease_fd=other_rd,seconds=5)
        # Denial must not consume a foreign descriptor.
        os.fstat(other_rd)
        assert not b.ready.is_set()
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
        renew(wr);await asyncio.wait_for(b.ready.wait(),1)
        stop.set();assert await asyncio.wait_for(task,1)==('STOPPED',None)
    finally:
        stop.set()
        await asyncio.gather(task,return_exceptions=True)
        os.close(wr);os.close(other_rd);os.close(other_wr)


@pytest.mark.parametrize('pre_stopped',[True,False])
async def test_leased_external_stop_does_not_wait_for_first_heartbeat(channels,pre_stopped):
    import os
    rd,wr=os.pipe()
    b=PinnedBroker(pins(),channels);stop=asyncio.Event()
    if pre_stopped:stop.set()
    task=asyncio.create_task(b.serve_leased(stop,lease_fd=rd,seconds=30))
    try:
        await asyncio.sleep(0);stop.set()
        assert await asyncio.wait_for(task,.5)==('STOPPED',None)
        assert not b.ready.is_set()
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
        with pytest.raises(OSError):os.fstat(rd)
        with pytest.raises(PermissionError):await b.serve(asyncio.Event())
    finally:
        stop.set();await asyncio.gather(task,return_exceptions=True);os.close(wr)


async def test_cancel_initial_lease_wait_consumes_service_and_closes_reader(channels):
    import os
    rd,wr=os.pipe()
    b=PinnedBroker(pins(),channels);stop=asyncio.Event()
    task=asyncio.create_task(b.serve_leased(stop,lease_fd=rd,seconds=30))
    try:
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert stop.is_set() and not b.ready.is_set()
        assert all(not (p/'proxy.sock').exists() for p in channels.values())
        with pytest.raises(OSError):os.fstat(rd)
        with pytest.raises(PermissionError):await b.serve(asyncio.Event())
    finally:
        if not task.done():task.cancel()
        await asyncio.gather(task,return_exceptions=True);os.close(wr)


@pytest.mark.parametrize('method',['guarded','leased'])
async def test_invalid_control_descriptor_consumes_lifetime(channels,method):
    from app.egress_policy import EgressDenied
    b=PinnedBroker(pins(),channels);stop=asyncio.Event()
    with pytest.raises(EgressDenied):
        if method=='guarded':await b.serve_guarded(stop,lifeline_fd=0)
        else:await b.serve_leased(stop,lease_fd=0,seconds=2)
    assert stop.is_set() and not b.ready.is_set()
    with pytest.raises(PermissionError):await b.serve(asyncio.Event())
    assert all(not (p/'proxy.sock').exists() for p in channels.values())
