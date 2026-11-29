"""Actual separate capability-free controller/broker and durable operator.

Only the existing disposable network-none veth harness. No cgroup claim,
production launch, external networking or general mutation interface.
"""
import asyncio
import json
import os
from pathlib import Path
import select
import socket
import ssl
import subprocess
import sys
import tempfile
import threading

from app.egress_policy import EgressDenied
from app.generation_controller import GenerationController
from app.generation_ledger import GenerationLedger
from app.kernel_observer import KernelObserver
from app.live_mutation_channel import BrokerQuiescencePermit, LiveMutationOperator, ReviewedMutationNamespace
from app.operator_pin_rotation import NamespaceHandle, digest, frame, parse, request, read_receipt
from app.pinned_broker import PinnedBroker
from app.rotation_fence import RotationFence
from tests.linux_live_rotation_fixture import candidate
from tests.linux_observed_controller_fixture import pins
from tests.linux_veth_fixture import DROP, IPS, call, denied, isolated, unprivileged
from tests.pinned_broker_linux_fixture import request as connect_request


def recv(sock):
    data,anc,flags,_=sock.recvmsg(1024)
    assert data and not anc and not flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC)
    parse(data)
    return data


def send(sock,data):
    parse(data)
    assert sock.send(data)==len(data)


def control(observer_fd,mutation_fd,wire_fd,binding,expiry,nonce,folder):
    unprivileged()
    isolated([],{'lo','m2server'})
    old=pins(expiry);new=candidate(old)
    with socket.socket(fileno=wire_fd) as wire:
        wire.settimeout(3)
        ns=ReviewedMutationNamespace(socket.socket(fileno=observer_fd),
            socket.socket(fileno=mutation_fd),expected=binding,current=old,replacement=new,nonce=nonce)
        try:
            with GenerationLedger(folder,ns) as ledger:
                ledger.initialize(old,operator_approved=True)
                controller=GenerationController(ledger,send=lambda raw:send(wire,raw),
                    receive=lambda:recv(wire),stop_and_verify=lambda:False)
                result=controller.rotate(old,new)
                assert result['state']=='ADOPTED' and result['generation'] in result['matching_generations']
                assert not controller.failed and ns.used and ledger.usable
                print('UNPRIVILEGED CONTROLLER ADOPTED PASS',flush=True)
        finally:ns.close()


async def broker(permit_fd,wire_fd,binding,expiry,nonce,cert):
    unprivileged()
    isolated([],{'lo','eth0'})
    info=os.stat('/proc/self/ns/net')
    assert [info.st_dev,info.st_ino]==binding['namespace']
    old=pins(expiry);new=candidate(old)
    with socket.socket(fileno=wire_fd) as wire, socket.socket(fileno=permit_fd) as permission:
        wire.settimeout(3)
        permit=BrokerQuiescencePermit(permission,binding=binding,current=old,replacement=new,nonce=nonce)
        ctx=ssl.create_default_context(cafile=cert+'/cert.pem')
        with tempfile.TemporaryDirectory(prefix='bound-live-') as folder:
            channels={k:Path(folder)/str(i) for i,k in enumerate(('a'*24,'telegram'))}
            for p in channels.values():p.mkdir(mode=0o700)
            b=PinnedBroker(old,channels)
            stop=asyncio.Event();task=asyncio.create_task(b.serve(stop))
            writers=[]
            async def connect(role,host):
                r,w,head=await connect_request(channels[role],host)
                writers.append(w);assert b'200' in head
                await w.start_tls(ctx,server_hostname=host,ssl_handshake_timeout=2)
                return r,w
            async def echo(r,w,payload):
                w.write(payload);await w.drain()
                assert await asyncio.wait_for(r.readexactly(len(payload)),2)==payload
            try:
                await asyncio.wait_for(b.ready.wait(),2)
                mr,mw=await connect('a'*24,'api.oneme.ru')
                tr,tw=await connect('telegram','api.telegram.org')
                await echo(mr,mw,b'old');await echo(tr,tw,b'retained')
                grant=parse(await asyncio.to_thread(recv,wire))
                assert set(grant)=={'nonce'}
                async def update(a,z):
                    assert (a,z)==(old,new) and not b.ready.is_set() and not b._dials
                    permit.send(b,a,z)
                    send(wire,frame(request(grant['nonce'],a,z)))
                    return read_receipt(await asyncio.to_thread(recv,wire),grant['nonce'],a,z)
                await b.rotate(new,verified_update=update)
                assert b.pins==new and b.ready.is_set()
                try:assert await asyncio.wait_for(mr.read(),2)==b''
                except (ConnectionResetError,ssl.SSLEOFError):pass
                await denied(IPS[0],443)
                nr,nw=await connect('a'*24,'api.oneme.ru')
                await echo(nr,nw,b'new');await echo(tr,tw,b'same retained')
                send(wire,frame({'nonce':grant['nonce'],'digest':digest(new),'ready':True}))
                print('BOUND LIVE TLS PASS: revoked closed, retained and new TLS verified',flush=True)
            finally:
                stop.set();await asyncio.wait_for(task,3)
                for w in writers:
                    w.close()
                    try:await asyncio.wait_for(w.wait_closed(),.5)
                    except (OSError,TimeoutError):pass


def controller(ns,cert,old):
    info=os.stat(f'/proc/{int(ns[2])}/ns/net')
    handle=NamespaceHandle(int(ns[2]),expected=(info.st_dev,info.st_ino))
    children=[];sockets=[];thread=None;halt=threading.Event();errors=[];observer=None;operator=None;root=None
    outer=os.stat('/proc/self/ns/net')
    try:
        def pair():
            a,b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
            sockets.extend((a,b));return a,b
        ob,oc=pair();mu,mc=pair();qu,qb=pair();wb,wc=pair()
        root=call(*DROP,sys.executable,'-c','import tempfile;print(tempfile.mkdtemp(prefix="live-control-"))').strip()
        with tempfile.TemporaryDirectory(prefix='live-fence-') as folder:
            def owned():
                if not children:return True # initial arm, before launch
                if len(children)!=2 or any(p.poll() is not None for p in children):return False
                try:
                    # The coordinator intentionally lacks CAP_SYS_PTRACE.
                    # Use the same UID as the owned children for procfs
                    # namespace readback; no extra capabilities are granted.
                    raw=call(*DROP,sys.executable,'-c',
                        'import os,json,sys;print(json.dumps([[x.st_dev,x.st_ino] for x in [os.stat("/proc/"+p+"/ns/net") for p in sys.argv[1:]]]))',
                        *(str(p.pid) for p in children))
                    return json.loads(raw)==[[outer.st_dev,outer.st_ino],[info.st_dev,info.st_ino]]
                except (OSError,subprocess.SubprocessError,ValueError):return False
            operator=LiveMutationOperator(qu,mu,folder,handle,old,candidate(old),operator_approved=True,verify_owned=owned)
            nonce=operator.grant['nonce'];binding=handle.binding()
            observer=KernelObserver(ob,handle)
            def observe():
                try:
                    while not halt.is_set():
                        if select.select([ob],[],[],.1)[0]:
                            if not ob.recv(1,socket.MSG_PEEK):break
                            observer.once()
                except BaseException as exc:errors.append(exc)
            thread=threading.Thread(target=observe,daemon=True);thread.start()
            c=subprocess.Popen([*DROP,sys.executable,'-B','-m','tests.linux_bound_live_mutation_fixture','control',
                str(oc.fileno()),str(mc.fileno()),str(wc.fileno()),json.dumps(binding),str(old.expires_at),nonce,root],
                pass_fds=(oc.fileno(),mc.fileno(),wc.fileno()))
            children.append(c)
            b=subprocess.Popen(['/usr/bin/nsenter',f'--net=/proc/self/fd/{handle.fd}','--',*DROP,
                sys.executable,'-B','-m','tests.linux_bound_live_mutation_fixture','broker',
                str(qb.fileno()),str(wb.fileno()),json.dumps(binding),str(old.expires_at),nonce,cert,str(handle.fd)],
                pass_fds=(qb.fileno(),wb.fileno(),handle.fd))
            children.append(b)
            for s in (oc,mc,wc,qb,wb):s.close()
            assert select.select([qu],[],[],3)[0], 'Broker proof timeout'
            evidence=operator.serve_once()
            assert evidence['state']=='KERNEL_VERIFIED' and evidence['matches']==['replacement']
            assert c.wait(timeout=8)==b.wait(timeout=8)==0
            halt.set();thread.join(2)
            assert not thread.is_alive() and not errors,errors
            with RotationFence(folder,handle) as retained:
                assert retained.inspect()['matches']==['replacement']
                try:retained.arm(old,candidate(old))
                except EgressDenied:pass
                else:raise AssertionError('Rearm accepted')
            print('SEPARATE LIVE MUTATION PASS: exact broker proof, controller readback, durable operator fence',flush=True)
    finally:
        halt.set()
        if thread is not None:thread.join(2)
        if observer is not None:observer.close()
        if operator is not None:operator.close()
        for s in sockets:s.close()
        for p in children:
            if p.poll() is None:
                fd=os.pidfd_open(p.pid)
                try:subprocess.run([*DROP,sys.executable,'-c','import signal,sys;signal.pidfd_send_signal(int(sys.argv[1]),signal.SIGKILL)',str(fd)],pass_fds=(fd,),check=True,timeout=3)
                finally:os.close(fd)
            p.wait(timeout=3)
        if root is not None:call(*DROP,sys.executable,'-c','import shutil,sys;shutil.rmtree(sys.argv[1])',root)
        handle.close()


if __name__=='__main__':
    if sys.argv[1]=='control':
        control(*map(int,sys.argv[2:5]),json.loads(sys.argv[5]),int(sys.argv[6]),sys.argv[7],sys.argv[8])
    else:
        assert sys.argv[1]=='broker'
        os.close(int(sys.argv[8]))
        asyncio.run(broker(*map(int,sys.argv[2:4]),json.loads(sys.argv[4]),int(sys.argv[5]),sys.argv[6],sys.argv[7]))
