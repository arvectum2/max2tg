"""Trusted local worker exclusion for an authorization reservation.

Only the existing, explicitly provisioned worker-state directory is eligible.
The cooperative worker lock is held across the reservation lifetime; this
does not attest to the absence of a noncooperative external process.
"""
import json
import os
from pathlib import Path
from app.recovery_manifest import _private_dir
from app.runtime_lock import RuntimeLock
from app.worker_provision import _read


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise PermissionError('Invalid worker identity')
        result[k]=v
    return result


class WorkerWindowFence:
    def __init__(self,plane,state,*,sid,actor,owner,forum):
        plane.capsules._check_id(sid);plane.capsules._check_id(owner)
        if type(actor) is not int or not 0<actor<2**63 or type(forum) is not int or not -(2**63)<=forum<0:
            raise PermissionError('Invalid worker identity')
        self.plane=plane;self.sid=sid;self.actor=actor;self.owner=owner;self.forum=forum
        path=Path(state)
        if not path.is_absolute():raise PermissionError('Explicit worker directory required')
        self.state=_private_dir(path)
        root=plane.capsules.root.resolve()
        if self.state==root or self.state.is_relative_to(root) or root.is_relative_to(self.state):
            raise PermissionError('Dedicated external worker directory required')
        self.lock=None
        self._identity()
        self.lock=RuntimeLock(self.state/'worker.lock')
        try:
            if not self.verify(sid):raise PermissionError('Worker exclusion unverified')
        except BaseException:
            self.close();raise

    def _identity(self):
        row=self.plane.capsules.get(self.sid)
        if (self.plane.owner(self.actor)!=self.owner or row['user_id']!=self.owner
                or row['credential_mode']!='external' or row['telegram_mode']!='shared'
                or row['tg_chat_id']!=str(self.forum) or row['desired_active']!=0):
            raise PermissionError('Worker identity or state mismatch')
        expected={'sid':self.sid,'actor':self.actor,'forum':self.forum}
        acl=json.loads(_read(self.state/'worker-acl.json',4096),object_pairs_hook=_unique)
        if (type(acl) is not dict or set(acl)!=set(expected) or type(acl['actor']) is not int
                or type(acl['forum']) is not int or acl!=expected):
            raise PermissionError('Worker ACL mismatch')

    def verify(self,sid):
        if sid!=self.sid or self.lock is None or self.lock.fd is None:return False
        try:
            self._identity()
            if _private_dir(self.state)!=self.state:return False
            held=os.fstat(self.lock.fd)
            current=os.stat(self.state/'worker.lock',follow_symlinks=False)
            return (held.st_dev,held.st_ino)==(current.st_dev,current.st_ino) and held.st_nlink==1
        except (OSError,ValueError,KeyError,TypeError):return False

    def close(self):
        if self.lock is not None:self.lock.close();self.lock=None

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
