"""Hosted-only synthetic browser lifecycle; no real account or credentials."""
import asyncio
import hashlib
import hmac
import json
import os
from pathlib import Path
import subprocess
import socket
import sys
import tempfile
import time
from urllib.parse import urlencode

from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from app.miniapp_worker_fence import WorkerWindowFence
from app.miniapp_window_lifecycle import WindowLifecycle
from app.runtime_lock import RuntimeLock

BOT='123456:synthetic-fixture-only'
ACTOR=111
FORUM=-100111


def processes():
    result={}
    for p in Path('/proc').iterdir():
        if not p.name.isdecimal():continue
        try:
            fields=(p/'stat').read_text().rsplit(')',1)[1].split()
            if fields[0]!='Z':result[int(p.name)]=(int(fields[1]),int(fields[19]))
        except FileNotFoundError:continue
        except ProcessLookupError:continue
    return result


def baseline():
    assert sys.platform=='linux' and os.getuid()!=0
    assert sorted(name for _,name in socket.if_nameindex())==['lo']
    assert not subprocess.check_output(['ip','route','show']).strip()
    assert not subprocess.check_output(['ip','-6','route','show','default']).strip()
    current=processes();p=os.getpid();ancestors={}
    while p:
        ancestors[p]=current[p];p=current[p][0]
    assert 1 in ancestors and current==ancestors, 'Fresh dedicated PID namespace required'
    return ancestors


def signed(actor=ACTOR,query="fixture-only"):
    fields={'auth_date':str(int(time.time())),'query_id':query,
            'user':json.dumps({'id':actor})}
    secret=hmac.digest(b'WebAppData',BOT.encode(),'sha256')
    message='\n'.join(k+'='+v for k,v in sorted(fields.items())).encode()
    fields['hash']=hmac.new(secret,message,hashlib.sha256).hexdigest()
    return urlencode(fields)


async def scenario(node,script,chrome,*,cancel):
    initial=baseline()
    with tempfile.TemporaryDirectory(prefix='m2tg-reserved-') as directory:
        root=Path(directory);registry=CapsuleRegistry(root/'registry')
        try:
            plane=TelegramControlPlane(registry)
            owner=registry.create_account()
            plane.claim_owner(ACTOR,plane.generate_claim(owner))
            sid=registry.create_capsule(owner);registry.configure_external_shared(sid,FORUM)
            state=root/'state';state.mkdir(mode=0o700)
            acl=state/'worker-acl.json';acl.write_text(json.dumps({'sid':sid,'actor':ACTOR,'forum':FORUM}));acl.chmod(0o600)
            admission=MiniAppAdmission(plane);token=admission.issue(ACTOR,owner,sid);proof=signed()
            admission.redeem(token,proof,BOT)
            key=hashlib.sha256(token.encode()).hexdigest()
            with WorkerWindowFence(plane,state,sid=sid,actor=ACTOR,owner=owner,forum=FORUM) as fence:
                window=WindowOwner(admission,verify_stopped=fence.verify)
                window.reserve(key,actor=ACTOR,owner=owner,sid=sid,operator_approved=True)
                assert window.valid()
                assert admission.request_state(token,proof,BOT,include_window=True)=={
                    'request_state':'WAITING','window_state':'RESERVED'}
                lifecycle=WindowLifecycle(window,fence)
                config=root/'synthetic-preview.json'
                config.write_text(json.dumps({'registry':str(registry.root),'key':key,
                    'grant':token,'proof':proof,'foreign_proof':signed(222),
                    'changed_proof':signed(query='different')}))
                config.chmod(0o600)
                process=None;cancelled=False;retired=False
                logfile=root/'synthetic-browser.log'
                with logfile.open('wb') as output:
                    async def operate(_reservation):
                        nonlocal process,cancelled
                        command=[node,script,chrome]+(['--hold-for-cancel'] if cancel else [])
                        process=subprocess.Popen(command,stdin=subprocess.PIPE,stdout=output,stderr=subprocess.STDOUT,env=dict(os.environ,M2TG_SYNTHETIC_PREVIEW_CONFIG=str(config)))
                        while process.poll() is None:
                            assert window.valid()
                            if cancel and b'SYNTHETIC WINDOWS HELD FOR CANCELLATION' in logfile.read_bytes():
                                assert len(processes().keys()-initial.keys())>2
                                with_other=CapsuleRegistry(registry.root)
                                try:
                                    other=MiniAppAdmission(TelegramControlPlane(with_other))
                                    assert other.request_state(token,proof,BOT,cancel=True)=='CANCELLED'
                                finally:with_other.close()
                                cancelled=True
                                return
                            await asyncio.sleep(.1)
                        assert not cancel and process.returncode==0
                    def retire(_reservation):
                        nonlocal retired
                        assert window._record()['state']=='STOPPING'
                        assert admission.request_state(token,proof,BOT,include_window=True)['window_state']=='STOPPING'
                        if process is None:return False
                        # Lock must remain held throughout independent readback.
                        try:lock=RuntimeLock(state/'worker.lock')
                        except BlockingIOError:pass
                        else:lock.close();return False
                        process.stdin.close()
                        try:code=process.wait(timeout=15)
                        except subprocess.TimeoutExpired:return False
                        deadline=time.monotonic()+3
                        while processes()!=initial and time.monotonic()<deadline:time.sleep(.05)
                        retired=code==0 and processes()==initial
                        return retired
                    try:result=await lifecycle.run(operate=operate,retire_and_verify=retire)
                    finally:
                        print(logfile.read_text()[-10000:],end='',flush=True)
                    assert retired and result['state']=='RETIRED'
                    assert result['reason']==('INVALID' if cancel else 'COMPLETED')
                    assert cancelled==cancel
                    assert admission.request_state(token,proof,BOT,include_window=True)=={
                        'request_state':'CANCELLED','window_state':'RETIRED'}
                    assert window._record()['state']=='RETIRED'
                    assert not registry.get(sid)['desired_active']
                print('RESERVED BROWSER LIFECYCLE PASS', 'cancel' if cancel else 'normal',flush=True)
            lock=RuntimeLock(state/'worker.lock');lock.close()
        finally:registry.close()


async def main():
    node,script,chrome=sys.argv[1:]
    assert all(Path(p).is_absolute() for p in (node,script,chrome))
    await scenario(node,script,chrome,cancel=False)
    await scenario(node,script,chrome,cancel=True)


if __name__=='__main__':asyncio.run(main())
