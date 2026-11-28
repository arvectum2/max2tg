"""Actual stopped-only rotation, disposable network-none Linux.

No broker is started, no real API or account, no live rotation.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

from app.egress_policy import EgressDenied
from app.kernel_observer import _send
from app.linux_egress_policy import BrokerPins
from app.linux_namespace_gate import prepare_fresh_policy
from app.operator_pin_rotation import NamespaceHandle
from app.rotation_fence import RotationFence
from app.stopped_rotation_channel import StoppedRotationClient, StoppedRotationServer
from tests.linux_veth_fixture import DROP, call, isolated, unprivileged


def bundles(expiry):
    old=BrokerPins.parse({'max-text':['8.8.8.8'],'telegram':['9.9.9.9'],'expires_at':expiry})
    new=BrokerPins.parse(dict(old.record(),**{'max-text':['1.1.1.1'],'expires_at':expiry+20}))
    return old,new


def worker(fd,binding,expiry,nonce,mode):
    unprivileged()
    isolated([],{'lo'})
    old,new=bundles(expiry)
    with socket.socket(fileno=fd) as sock:
        client=StoppedRotationClient(sock,expected=json.loads(binding),current=old,
            replacement=new,nonce='0'*48 if mode=='wrong' else nonce)
        if mode=='lost_receipt':
            _send(sock,{'binding':client.binding,'grant':client.expected},4096)
            # The parent synchronizes on EOF before accepting a result.
            sock.shutdown(socket.SHUT_RDWR)
            return
        if mode=='success':
            result=client.execute()
            assert result['verified'] and not result['live_launch_authorized']
        else:
            try:client.execute()
            except EgressDenied:pass
            else:raise AssertionError('Denied request returned success')
        try:client.execute()
        except EgressDenied:pass
        else:raise AssertionError('Client replayed rotation')


def scenario(mode):
    keeper=subprocess.Popen(['unshare','--net','sleep','25'])
    child=None;handle=None
    try:
        for _ in range(50):
            if os.readlink('/proc/self/ns/net')!=os.readlink(f'/proc/{keeper.pid}/ns/net'):break
            time.sleep(.05)
        else:raise AssertionError('Namespace creation failed')
        ns=['nsenter','-t',str(keeper.pid),'-n','--']
        call(*ns,'ip','link','set','lo','up')
        info=os.stat(f'/proc/{keeper.pid}/ns/net')
        handle=NamespaceHandle(keeper.pid,expected=(info.st_dev,info.st_ino))
        assert handle.retired()
        expiry=int(time.time())+20
        old,new=bundles(expiry)
        assert prepare_fresh_policy(old,observe=handle.observe,
            install=lambda batch:call(*ns,'nft','-f','-',data=batch))['verified']
        checks=[]
        def stopped():
            checks.append(True)
            # No broker has been launched in this test. The keeper stays in
            # its unrouted namespace and the trusted owner prevents new starts.
            return handle.retired() and not (mode=='lost_stop' and len(checks)>1)
        with tempfile.TemporaryDirectory(prefix='stopped-rotation-') as root:
            a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
            with a,b:
                server=StoppedRotationServer(a,root,handle,old,new,
                    operator_approved=True,verify_stopped=stopped)
                nonce=server.expected['nonce']
                child=subprocess.Popen([*DROP,sys.executable,'-B','-m',
                    'tests.linux_stopped_rotation_fixture','worker',str(b.fileno()),
                    json.dumps(handle.binding()),str(expiry),nonce,mode],pass_fds=(b.fileno(),))
                b.close()
                if mode=='success':
                    evidence=server.serve_once()
                    assert evidence['state']=='KERNEL_VERIFIED' and evidence['matches']==['replacement']
                else:
                    try:server.serve_once()
                    except (EgressDenied,OSError):pass
                    else:raise AssertionError('Failed rotation reported success')
                assert child.wait(timeout=4)==0
                try:server.serve_once()
                except EgressDenied:pass
                else:raise AssertionError('Server replayed rotation')
            with RotationFence(root,handle) as retained:
                evidence=retained.inspect()
                applied=mode in ('success','lost_receipt')
                assert evidence['state']==('KERNEL_VERIFIED' if applied else 'ARMED')
                assert evidence['matches']==(['replacement'] if applied else ['current'])
                assert not evidence['live_launch_authorized'] and not evidence['automatic_retry']
                try:retained.arm(old,new)
                except EgressDenied:pass
                else:raise AssertionError('Retained fence rearmed')
            print('STOPPED ROTATION PASS',mode,evidence['state'],evidence['matches'],flush=True)
    finally:
        if child is not None and child.poll() is None:
            # Exact child only, same UID helper, no CAP_KILL added.
            fd=os.pidfd_open(child.pid)
            try:subprocess.run([*DROP,sys.executable,'-c',
                'import signal,sys;signal.pidfd_send_signal(int(sys.argv[1]),signal.SIGKILL)',
                str(fd)],pass_fds=(fd,),check=True,timeout=3)
            finally:os.close(fd)
            child.wait(timeout=3)
        if handle is not None:handle.close()
        keeper.terminate();keeper.wait(timeout=3)


if __name__=='__main__':
    if len(sys.argv)==1:
        isolated([],{'lo'})
        assert os.getuid()==0 and 'NoNewPrivs:\t1' in Path('/proc/self/status').read_text()
        for mode in ('success','wrong','lost_stop','lost_receipt'):scenario(mode)
    else:
        assert sys.argv[1]=='worker'
        worker(int(sys.argv[2]),sys.argv[3],int(sys.argv[4]),sys.argv[5],sys.argv[6])
