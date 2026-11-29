"""Fault-only live mutation acceptance helpers, no external network.

Controller and broker keep their progress writers after fencing, so an
independent CohortGuard must retire the owned subtree. The mutation worker
really dies at the reviewed apply boundary, without killing the observer.
"""
import asyncio
import json
import os
from pathlib import Path
import signal
import socket
import time

from app.egress_policy import EgressDenied
from app.generation_controller import GenerationController
from app.generation_ledger import GenerationLedger
from app.live_mutation_channel import BrokerQuiescencePermit, ReviewedMutationNamespace
from app.operator_pin_rotation import frame, parse, request, read_receipt
from app.pinned_broker import PinnedBroker
from app.rotation_fence import RotationFence
from tests.linux_observed_controller_fixture import pins
from tests.linux_live_rotation_fixture import candidate
from tests.linux_bound_live_mutation_fixture import recv, send

FAULTS=('live_before_apply','live_after_apply')


def assert_unprivileged():
    status=Path('/proc/self/status').read_text()
    assert os.getuid()!=0 and 'NoNewPrivs:\t1' in status
    assert all(f'{key}:\t0000000000000000' in status
        for key in ('CapEff','CapPrm','CapBnd','CapInh','CapAmb'))
    # The private network is loopback-only; no upstream is used.


def live_controller(progress,gate,observer_fd,mutation_fd,wire_fd,binding,expiry,nonce):
    assert_unprivileged()
    root=Path(gate).parent
    folder=root/'live-ledger';folder.mkdir(mode=0o700)
    old=pins(expiry);new=candidate(old)
    ns=ReviewedMutationNamespace(socket.socket(fileno=observer_fd),
        socket.socket(fileno=mutation_fd),expected=json.loads(binding),
        current=old,replacement=new,nonce=nonce)
    failures=[]
    with socket.socket(fileno=wire_fd) as wire:
        wire.settimeout(3)
        try:
            with GenerationLedger(folder,ns) as ledger:
                ledger.initialize(old,operator_approved=True)
                c=GenerationController(ledger,send=lambda raw:send(wire,raw),
                    receive=lambda:recv(wire),stop_and_verify=lambda:failures.append(True) or False)
                deadline=time.monotonic()+5
                while not (root/'rotate-now').exists():
                    assert time.monotonic()<deadline
                    c.renew_progress(progress);time.sleep(.05)
                c.renew_progress(progress)
                try:c.rotate(old,new)
                except EgressDenied:
                    assert c.failed and not ledger.usable and ledger.grant is None and failures==[True]
                    retained=json.loads((folder/'generations.json').read_text())
                    assert retained['rotations'][-1]['state']=='IN_FLIGHT'
                    wire.close()
                    (root/'controller-fenced').write_text('IN_FLIGHT')
                    # Explicitly do not certify shutdown in the failed controller.
                    time.sleep(20)
                    raise AssertionError('Fenced live controller survived')
                else:raise AssertionError('Lost operator allowed adoption')
        finally:ns.close()


async def live_broker(progress,gate,permit_fd,wire_fd,binding,expiry,nonce):
    assert_unprivileged()
    root=Path(gate).parent
    channels={'a'*24:root/'actual-max','telegram':root/'actual-tg'}
    for p in channels.values():p.mkdir(mode=0o700)
    old=pins(expiry);new=candidate(old)
    async def deny_dial(*_a,**_kw):raise EgressDenied('No synthetic upstream')
    b=PinnedBroker(old,channels,dial=deny_dial)
    stop=asyncio.Event();admission=asyncio.Event()
    task=asyncio.create_task(b.serve(stop,progress_fd=progress,admission=admission))
    with socket.socket(fileno=wire_fd) as wire, socket.socket(fileno=permit_fd) as channel:
        wire.settimeout(3)
        permit=BrokerQuiescencePermit(channel,binding=json.loads(binding),current=old,replacement=new,nonce=nonce)
        try:
            deadline=time.monotonic()+5
            while not Path(gate).exists():
                assert time.monotonic()<deadline and not task.done() and not b.ready.is_set()
                await asyncio.sleep(.025)
            admission.set();await asyncio.wait_for(b.ready.wait(),2)
            (root/'broker-ready').touch(exist_ok=False)
            grant=parse(await asyncio.to_thread(recv,wire))
            assert set(grant)=={'nonce'}
            async def update(a,z):
                permit.send(b,a,z)
                send(wire,frame(request(grant['nonce'],a,z)))
                return read_receipt(await asyncio.to_thread(recv,wire),grant['nonce'],a,z)
            try:await b.rotate(new,verified_update=update)
            except (EgressDenied,OSError,AssertionError):
                assert b._failed and not b.ready.is_set() and not b._accepting and b.pins==old
                assert await asyncio.wait_for(task,1)=='ROTATION_FAILED'
                (root/'broker-fenced').touch(exist_ok=False)
                # Retain exact leaf membership and writer, but no renewals.
                await asyncio.sleep(20)
                raise AssertionError('Fenced live broker survived')
            else:raise AssertionError('Lost operator reopened broker')
        finally:
            stop.set();await asyncio.gather(task,return_exceptions=True)


def crash_operator(operator,handle,mode,close_fds):
    """Run only in fresh forked mutation process, after exclusive transfer."""
    assert mode in FAULTS
    for fd in close_fds:os.close(fd)
    apply=handle.apply_reviewed
    def crash(*args):
        if mode=='live_after_apply':apply(*args)
        # RotationFence has persisted IN_FLIGHT, but no receipt exists.
        os.kill(os.getpid(),signal.SIGKILL)
        raise AssertionError('SIGKILL returned')
    handle.apply_reviewed=crash
    operator.serve_once()
    raise AssertionError('Fault was not reached')


def verify_crashed_operator(folder,handle,mode,status,old,new):
    assert os.WIFSIGNALED(status) and os.WTERMSIG(status)==signal.SIGKILL
    with RotationFence(folder,handle) as retained:
        evidence=retained.inspect()
        assert evidence['state']=='IN_FLIGHT'
        assert evidence['matches']==(['current'] if mode=='live_before_apply' else ['replacement'])
        assert not evidence['automatic_retry'] and not evidence['live_launch_authorized']
        try:retained.arm(old,new)
        except EgressDenied:pass
        else:raise AssertionError('Crashed operator rearmed')
    print('OPERATOR SIGKILL FENCE PASS',mode,evidence['matches'],flush=True)
