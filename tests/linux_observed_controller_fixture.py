"""Actual kernel evidence for a capability-free GenerationController.

Only disposable network-none Docker, exact fresh namespace, synthetic pins.
No rotation, real upstream, delegated cgroup, or production launch.
"""
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import time

from app.controller_lease import FRAME
from app.egress_policy import EgressDenied
from app.generation_controller import GenerationController
from app.generation_ledger import GenerationLedger
from app.kernel_observer import KernelObserver, ReadOnlyNamespace
from app.linux_egress_policy import BrokerPins
from app.linux_namespace_gate import prepare_fresh_policy
from app.operator_pin_rotation import NamespaceHandle
from tests.linux_veth_fixture import DROP, call, isolated, unprivileged


def pins(expiry):
    return BrokerPins.parse({'max-text':['8.8.8.8'],'telegram':['9.9.9.9'],'expires_at':expiry})


def worker(fd,progress,binding,root,expiry):
    unprivileged()
    isolated([],{'lo'})
    ns=ReadOnlyNamespace(socket.socket(fileno=fd),expected=json.loads(binding))
    denied=[]
    try:
        with GenerationLedger(root,ns) as ledger:
            ledger.initialize(pins(expiry),operator_approved=True)
            c=GenerationController(ledger,send=lambda _:None,receive=lambda:None,
                stop_and_verify=lambda:denied.append(True) or False)
            for _ in range(2):
                c.renew_progress(progress)
            print('VERIFIED PROGRESS',flush=True)
            assert sys.stdin.buffer.read(1)==b'x'
            try:c.renew_progress(progress)
            except EgressDenied:pass
            else:raise AssertionError('Changed kernel accepted')
            assert c.failed and not ledger.usable and denied==[True]
            assert ledger.grant is None
            print('FOREIGN KERNEL DENIED; shutdown not certified',flush=True)
    finally:ns.close();os.close(progress)


def main():
    isolated([],{'lo'})
    assert os.getuid()==0 and 'NoNewPrivs:\t1' in Path('/proc/self/status').read_text()
    keeper=subprocess.Popen(['unshare','--net','sleep','25'])
    child=None;handle=None;rd=None;wr=None;left=None;right=None;observer=None;root=None
    try:
        for _ in range(50):
            if os.readlink('/proc/self/ns/net')!=os.readlink(f'/proc/{keeper.pid}/ns/net'):break
            time.sleep(.05)
        else:raise AssertionError('Namespace not created')
        ns=['nsenter','-t',str(keeper.pid),'-n','--']
        call(*ns,'ip','link','set','lo','up')
        isolated(ns,{'lo'})
        info=os.stat(f'/proc/{keeper.pid}/ns/net')
        handle=NamespaceHandle(keeper.pid,expected=(info.st_dev,info.st_ino))
        expiry=int(time.time())+20
        assert prepare_fresh_policy(pins(expiry),observe=handle.observe,
            install=lambda batch:call(*ns,'nft','-f','-',data=batch))['verified']
        root=call(*DROP,sys.executable,'-c',
            'import tempfile;print(tempfile.mkdtemp(prefix="observed-controller-"))').strip()
        left,right=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        rd,wr=os.pipe()
        observer=KernelObserver(left,handle)
        child=subprocess.Popen([*DROP,sys.executable,'-m','tests.linux_observed_controller_fixture',
            'worker',str(right.fileno()),str(wr),json.dumps(handle.binding()),root,str(expiry)],
            pass_fds=(right.fileno(),wr),stdin=subprocess.PIPE,stdout=subprocess.PIPE)
        right.close();right=None;os.close(wr);wr=None
        # One initial snapshot and one per explicit progress renewal.
        for _ in range(3):observer.once()
        assert select.select([child.stdout],[],[],3)[0]
        assert child.stdout.readline()==b'VERIFIED PROGRESS\n'
        assert select.select([rd],[],[],1)[0]
        data=os.read(rd,FRAME.size*2)
        assert len(data)==FRAME.size*2
        first,second=(FRAME.unpack(data[i:i+FRAME.size])[0] for i in (0,FRAME.size))
        assert 0<first<second<=time.monotonic_ns()
        # Deliberately add a harmless foreign table to this owned, unrouted
        # namespace; exact ruleset verification must reject even this.
        call(*ns,'nft','add','table','inet','fixture_foreign')
        child.stdin.write(b'x');child.stdin.flush()
        observer.once()
        out,_=child.communicate(timeout=4)
        assert child.returncode==0 and b'FOREIGN KERNEL DENIED' in out
        assert os.read(rd,FRAME.size)==b''
        assert any('table' in entry and entry['table']['name']=='fixture_foreign'
                   for entry in handle.observe()['nftables'])
        print('ACTUAL UNPRIVILEGED CONTROLLER PASS: 2 verified progress frames, foreign rules denied, no third frame',flush=True)
    finally:
        if observer is not None:observer.close()
        if left is not None:left.close()
        if right is not None:right.close()
        if rd is not None:os.close(rd)
        if wr is not None:os.close(wr)
        if child is not None and child.poll() is None:child.kill();child.wait(timeout=3)
        if root is not None:
            call(*DROP,sys.executable,'-c','import shutil,sys;shutil.rmtree(sys.argv[1])',root)
        if handle is not None:handle.close()
        keeper.terminate();keeper.wait(timeout=3)


if __name__=='__main__':
    if len(sys.argv)==1:main()
    else:
        assert sys.argv[1]=='worker'
        worker(int(sys.argv[2]),int(sys.argv[3]),sys.argv[4],sys.argv[5],int(sys.argv[6]))
