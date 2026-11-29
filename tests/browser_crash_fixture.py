"""Synthetic controller crash inside a dedicated PID/network namespace."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from app.miniapp_worker_fence import WorkerWindowFence
from tests.reserved_browser_fixture import ACTOR,FORUM,BOT,baseline,signed


def main():
    root,node,script,chrome=sys.argv[1:]
    root=Path(root)
    assert os.getpid()==1 and baseline().keys()=={1}
    assert root.is_absolute() and root.is_dir() and not root.is_symlink()
    registry=CapsuleRegistry(root/'registry')
    plane=TelegramControlPlane(registry)
    owner=registry.create_account()
    plane.claim_owner(ACTOR,plane.generate_claim(owner))
    sid=registry.create_capsule(owner)
    registry.configure_external_shared(sid,FORUM)
    state=root/'state';state.mkdir(mode=0o700)
    acl=state/'worker-acl.json'
    acl.write_text(json.dumps({'sid':sid,'actor':ACTOR,'forum':FORUM}))
    acl.chmod(0o600)
    admission=MiniAppAdmission(plane);token=admission.issue(ACTOR,owner,sid)
    admission.redeem(token,signed(),BOT)
    with WorkerWindowFence(plane,state,sid=sid,actor=ACTOR,owner=owner,forum=FORUM) as fence:
        window=WindowOwner(admission,verify_stopped=fence.verify)
        window.reserve(hashlib.sha256(token.encode()).hexdigest(),actor=ACTOR,owner=owner,sid=sid,operator_approved=True)
        logfile=root/'browser.log'
        with logfile.open('wb') as out:
            browser=subprocess.Popen([node,script,chrome,'--hold-for-cancel'],
                stdin=subprocess.PIPE,stdout=out,stderr=subprocess.STDOUT)
            deadline=time.monotonic()+45
            while b'SYNTHETIC WINDOWS HELD FOR CANCELLATION' not in logfile.read_bytes():
                assert browser.poll() is None and window.valid() and time.monotonic()<deadline
                time.sleep(.1)
            assert window.valid()
            # No raw invitation or proof in the readiness record.
            (root/'ready').write_text('READY\n')
            while True:
                assert browser.poll() is None and window.valid()
                time.sleep(.1)


if __name__=='__main__':main()
