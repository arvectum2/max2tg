"""Disposable hosted joint acceptance, no external networking.

Root coordinator owns only its fresh transient private-network unit.
The delegated non-root supervisor receives one private observation endpoint.
No command RPC, rotation authority or live APIs.
"""
import array
import json
import os
from pathlib import Path
import re
import select
import socket
import struct
import subprocess
import sys
import tempfile
import time

from app.kernel_observer import KernelObserver, _binding
from app.linux_namespace_gate import prepare_fresh_policy
from app.operator_pin_rotation import NamespaceHandle
from tests.linux_delegated_cgroup_fixture import main as cohort_main, membership
from tests.linux_observed_controller_fixture import pins

UNIT=re.compile(r'max2tg-acceptance-[0-9]+-[0-9]+\.service')
FAULTS=('observer_eof','observer_foreign')
INT=array.array('i').itemsize


def peer(sock):
    return struct.unpack('3i',sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))


def transfer(sock,endpoint,binding,expiry):
    payload=json.dumps({'binding':_binding(binding),'expiry':expiry},sort_keys=True).encode('ascii')
    assert 0<len(payload)<=1024
    assert sock.sendmsg([payload],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,
        array.array('i',[endpoint.fileno()]))])==len(payload)


def receive(sock):
    data,anc,flags,_=sock.recvmsg(1024,socket.CMSG_SPACE(INT),socket.MSG_CMSG_CLOEXEC)
    fds=[]
    try:
        for level,kind,raw in anc:
            assert (level,kind)==(socket.SOL_SOCKET,socket.SCM_RIGHTS)
            a=array.array('i');a.frombytes(raw[:len(raw)-len(raw)%INT]);fds.extend(a)
            assert len(raw)%INT==0
        assert not flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC)
        assert len(anc)==len(fds)==1 and fds[0]>2
        def unique(pairs):
            result={}
            for k,v in pairs:
                assert k not in result
                result[k]=v
            return result
        value=json.loads(data.decode('ascii'),object_pairs_hook=unique)
        assert set(value)=={'binding','expiry'} and type(value['expiry']) is int
        binding=_binding(value['binding'])
        pins(value['expiry'])
        endpoint=socket.socket(fileno=fds[0])
        fds.pop()
        try:
            assert endpoint.family==socket.AF_UNIX
            assert endpoint.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_SEQPACKET
            endpoint.getpeername()
        except BaseException:endpoint.close();raise
        return endpoint,binding,value['expiry']
    finally:
        for fd in fds:os.close(fd)


def supervisor(unit,path,parent_pid,fault):
    assert os.getuid()!=0 and UNIT.fullmatch(unit) and fault in FAULTS
    assert membership()=='/system.slice/'+unit
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as control:
        control.settimeout(5)
        control.connect(path)
        pid,uid,_=peer(control)
        assert (pid,uid)==(parent_pid,0)
        endpoint,binding,expiry=receive(control)
        with endpoint:
            assert binding['pid']==os.getpid()
            ns=os.stat('/proc/self/ns/net')
            assert binding['namespace']==[ns.st_dev,ns.st_ino]
            cohort_main(unit,fault,observed=(endpoint,control,binding,expiry))


def show(unit,key):
    return subprocess.run(['systemctl','show',unit,'-p',key,'--value'],
        check=True,capture_output=True,text=True,timeout=5).stdout.strip()


def coordinator(unit,uid,gid,fault):
    assert sys.platform=='linux' and os.getuid()==0 and UNIT.fullmatch(unit)
    assert uid>0 and gid>0 and fault in FAULTS
    assert show(unit,'LoadState')=='not-found'
    child=None;handle=None;observer=None;owned=False
    with tempfile.TemporaryDirectory(prefix='m2tg-joint-') as root:
        os.chmod(root,0o711)
        path=str(Path(root)/'bootstrap.sock')
        with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as listener:
            listener.bind(path);os.chown(path,uid,gid);os.chmod(path,0o600)
            listener.listen(1);listener.settimeout(8)
            try:
                child=subprocess.Popen(['systemd-run',f'--unit={unit}','--wait','--pipe','--collect',
                    f'--property=User={uid}',f'--property=Group={gid}',
                    '--property=Delegate=yes','--property=NoNewPrivileges=yes',
                    '--property=CapabilityBoundingSet=','--property=PrivateNetwork=yes',
                    '--property=RuntimeMaxSec=45s','--property=TasksMax=16',
                    '--property=MemoryMax=128M','--property=CPUQuota=100%',
                    f'--property=WorkingDirectory={Path.cwd()}',
                    sys.executable,'-B','-m','tests.linux_joint_cohort_fixture',
                    'supervisor',unit,path,str(os.getpid()),fault],stdin=subprocess.DEVNULL)
                control,_=listener.accept()
                with control:
                    control.settimeout(2)
                    pid,puid,pgid=peer(control)
                    assert puid==uid and pgid==gid and pid==int(show(unit,'MainPID'))
                    assert Path(f'/proc/{pid}/cgroup').read_text().strip()=='0::/system.slice/'+unit
                    owned=True
                    ns=os.stat(f'/proc/{pid}/ns/net')
                    handle=NamespaceHandle(pid,expected=(ns.st_dev,ns.st_ino))
                    links=json.loads(subprocess.run(
                        ['/usr/bin/nsenter',f'--net=/proc/self/fd/{handle.fd}','--',
                         '/usr/sbin/ip','-j','link'],pass_fds=(handle.fd,),
                        check=True,capture_output=True,text=True,timeout=4).stdout)
                    assert {link['ifname'] for link in links}=={'lo'} and handle.retired(), 'Fresh private namespace must have only local loopback'
                    expiry=int(time.time())+40
                    assert prepare_fresh_policy(pins(expiry),observe=handle.observe,
                        install=lambda batch:handle._nft(['-f','-'],data=batch))['verified']
                    left,right=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
                    with left,right:
                        observer=KernelObserver(left,handle)
                        transfer(control,right,handle.binding(),expiry)
                        right.close()
                        admitted=False;post=0;total=0
                        deadline=time.monotonic()+15
                        while time.monotonic()<deadline:
                            readable=select.select([left,control],[],[],1)[0]
                            if control in readable:
                                assert not admitted and control.recv(1)==b'A'
                                admitted=True
                            if left in readable:
                                if admitted and post>=1:
                                    if fault=='observer_foreign':
                                        handle._nft(['add','table','inet','fixture_foreign'])
                                        observer.once()
                                    observer.close()
                                    break
                                observer.once();total+=1
                                if admitted:post+=1
                        else:raise AssertionError('Joint fixture did not reach admitted fault')
                        assert admitted and total>=3 and post==1
                    assert child.wait(timeout=10)==0
                    assert show(unit,'LoadState')=='not-found'
                    assert not (Path('/sys/fs/cgroup/system.slice')/unit).exists()
                    print(f'JOINT OBSERVED COHORT PASS: {fault}; {total} fresh observations; service removed',flush=True)
            finally:
                if observer is not None:observer.close()
                if handle is not None:handle.close()
                if child is not None and child.poll() is None:
                    # Stop only the exact unit whose service PID and ownership
                    # were verified; otherwise rely on its bounded runtime.
                    if owned:
                        subprocess.run(['systemctl','stop',unit],check=False,timeout=10)
                    child.wait(timeout=50)


if __name__=='__main__':
    if len(sys.argv)==6 and sys.argv[1]=='supervisor':
        supervisor(sys.argv[2],sys.argv[3],int(sys.argv[4]),sys.argv[5])
    else:
        assert len(sys.argv)==5
        coordinator(sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),sys.argv[4])
