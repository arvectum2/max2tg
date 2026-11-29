"""Local actual-kernel rehearsal of hosted fault-only cgroup helper.

No delegated cgroup here: the local same-UID supervisor stops its two exact
children after lease loss. The hosted fixture exercises CohortGuard instead.
"""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from app.controller_lease import ControllerLease
from app.linux_namespace_gate import prepare_fresh_policy
from app.operator_pin_rotation import NamespaceHandle, _start
from tests.linux_joint_cohort_fixture import receive, drive_live
from tests.linux_live_cohort_fault_fixture import FAULTS,live_controller,live_broker
from tests.linux_observed_controller_fixture import pins
from tests.linux_veth_fixture import DROP, call, isolated, unprivileged


async def supervise(control,root,children,readers):
    stop=asyncio.Event()
    with ControllerLease(readers[0],stop,seconds=2) as broker,ControllerLease(readers[1],stop,seconds=2) as controller:
        await asyncio.wait_for(asyncio.gather(broker.ready.wait(),controller.ready.wait()),3)
        assert broker.valid() and controller.valid()
        assert all(p.poll() is None for p in children)
        (root/'admitted').touch(exist_ok=False)
        deadline=time.monotonic()+1
        while not (root/'broker-ready').exists():
            assert time.monotonic()<deadline
            await asyncio.sleep(.02)
        data=json.dumps({'broker':children[0].pid,'controller':children[1].pid}).encode('ascii')
        assert control.send(data)==len(data)
        (root/'rotate-now').touch(exist_ok=False)
        await asyncio.wait_for(stop.wait(),5)
        assert any(lease.reason=='LEASE_EXPIRED' for lease in (broker,controller))
        assert all(p.poll() is None for p in children)
        assert (root/'controller-fenced').read_text()=='IN_FLIGHT'
        assert (root/'broker-fenced').is_file()
        for p in children:p.kill()
        for p in children:assert p.wait(timeout=3)==-9
        print('LOCAL LEASE RETIREMENT PASS: two exact fenced children killed; no cgroup claim',flush=True)


def supervisor(fd):
    unprivileged();isolated([],{'lo'})
    with socket.socket(fileno=fd) as control,tempfile.TemporaryDirectory(prefix='live-operator-local-') as root:
        root=Path(root);control.settimeout(5)
        ob,binding,expiry=receive(control)
        mu,mb,me=receive(control);qu,qb,qe=receive(control)
        assert mb==qb==binding and me==qe==expiry
        nonce=control.recv(49).decode('ascii')
        wb,wc=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        children=[];readers=[]
        try:
            for role,endpoints in (('broker',(qu,wb)),('controller',(ob,mu,wc))):
                rd,wr=os.pipe();readers.append(rd)
                try:
                    p=subprocess.Popen([sys.executable,'-B','-m','tests.linux_live_operator_crash_fixture',role,
                        str(wr),str(root/'admitted'),*map(lambda s:str(s.fileno()),endpoints),
                        json.dumps(binding),str(expiry),nonce],pass_fds=(wr,*map(lambda s:s.fileno(),endpoints)))
                    children.append(p)
                finally:os.close(wr)
                for s in endpoints:s.close()
            asyncio.run(supervise(control,root,children,readers))
            readers.clear()
        finally:
            for p in children:
                if p.poll() is None:p.kill()
                p.wait(timeout=3)
            for fd in readers:
                try:os.close(fd)
                except OSError:pass
            for s in (ob,mu,qu,wb,wc):s.close()


def scenario(fault):
    keeper=subprocess.Popen(['unshare','--net','sleep','25'])
    child=None;handle=None;a=b=None
    try:
        for _ in range(50):
            if os.readlink('/proc/self/ns/net')!=os.readlink(f'/proc/{keeper.pid}/ns/net'):break
            time.sleep(.05)
        else:raise AssertionError('No fresh namespace')
        ns=['nsenter','-t',str(keeper.pid),'-n','--']
        call(*ns,'ip','link','set','lo','up')
        isolated(ns,{'lo'})
        st=os.stat(f'/proc/{keeper.pid}/ns/net')
        handle=NamespaceHandle(keeper.pid,expected=(st.st_dev,st.st_ino))
        expiry=int(time.time())+20
        assert handle.retired() and prepare_fresh_policy(pins(expiry),observe=handle.observe,
            install=lambda batch:call(*ns,'nft','-f','-',data=batch))['verified']
        a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        child=subprocess.Popen([*ns,*DROP,sys.executable,'-B','-m','tests.linux_live_operator_crash_fixture','supervisor',str(b.fileno())],pass_fds=(b.fileno(),))
        b.close()
        started=_start(child.pid)
        def owned(pids):
            # Called in the forked mutation worker, not the supervisor parent.
            # Popen.poll() there cannot waitpid its sibling.
            if _start(child.pid)!=started:return False
            if not pids:return True
            for pid in pids.values():
                status=Path(f'/proc/{pid}/status').read_text()
                if int(status.split('PPid:')[1].splitlines()[0])!=child.pid:return False
                if set(status.split('Uid:')[1].splitlines()[0].split())!={'65532'}:return False
            return True
        with tempfile.TemporaryDirectory(prefix='local-live-fence-') as folder:
            total=drive_live(a,handle,'unused',folder,expiry,fault,local_owned=owned)
            assert type(total) is int and total>=3
            print('LIVE MUTATION OBSERVATIONS',total,flush=True)
        assert child.wait(timeout=6)==0
        print('ACTUAL OPERATOR LOSS PASS',fault,flush=True)
    finally:
        if a is not None:a.close()
        if b is not None:b.close()
        if child is not None and child.poll() is None:
            # Only the exact supervisor child, same UID helper, no CAP_KILL.
            fd=os.pidfd_open(child.pid)
            try:subprocess.run([*DROP,sys.executable,'-c','import signal,sys;signal.pidfd_send_signal(int(sys.argv[1]),signal.SIGKILL)',str(fd)],pass_fds=(fd,),check=True,timeout=3)
            finally:os.close(fd)
            child.wait(timeout=3)
        if handle is not None:handle.close()
        keeper.terminate();keeper.wait(timeout=3)


if __name__=='__main__':
    if len(sys.argv)==1:
        isolated([],{'lo'})
        assert os.getuid()==0
        for fault in FAULTS:scenario(fault)
    else:
        role=sys.argv[1]
        if role=='supervisor':supervisor(int(sys.argv[2]))
        elif role=='controller':live_controller(int(sys.argv[2]),sys.argv[3],*map(int,sys.argv[4:7]),sys.argv[7],int(sys.argv[8]),sys.argv[9])
        else:
            assert role=='broker'
            asyncio.run(live_broker(int(sys.argv[2]),sys.argv[3],*map(int,sys.argv[4:6]),sys.argv[6],int(sys.argv[7]),sys.argv[8]))
