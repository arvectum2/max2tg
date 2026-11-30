"""Offline preparation of a complete new encrypted MAX key generation.

Never changes the old generation or live deployment configuration. The
trusted operator stops the worker and all other writers and owns the private
destination parent. Publish the two ciphertexts as one directory, and retain
both scoped keys independently. Cutover is a separate stopped deployment
operation selecting both the new directory and its new key.
"""
import hashlib
import json
import os
import re
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from app.capsule_registry import CapsuleRegistry
from app.coordinated_backup import _disjoint
from app.encrypted_credentials import load_encrypted_worker
from app.encrypted_storage import _read,_write,load_key,seal,unseal
from app.max_account_binding import bound_viewer
from app.recovery_manifest import _private_dir,_file
from app.runtime_lock import RuntimeLock

NAMES=('max.enc','account.enc')
GENERATION=re.compile(r'generation-[0-9a-f]{24}')


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError('Duplicate identity field')
        result[k]=v
    return result


@contextmanager
def _locked(state,source,parent,sid,old_key,new_key,*,operator_approved):
    if operator_approved is not True:raise PermissionError('Explicit offline migration required')
    CapsuleRegistry._check_id(sid)
    state,source,parent=map(_private_dir,(state,source,parent))
    old_key,new_key=map(Path,(old_key,new_key))
    if any(not p.is_absolute() or p.name!='worker.key' for p in (old_key,new_key)):
        raise PermissionError('Explicit generation key paths required')
    _disjoint([state,source,parent,_private_dir(old_key.parent),_private_dir(new_key.parent)])
    lock=RuntimeLock(_file(state,'worker.lock'))
    try:
        acl=json.loads(_read(_file(state,'worker-acl.json'),4096),object_pairs_hook=_unique)
        if (type(acl) is not dict or set(acl)!={'sid','actor','forum'} or acl['sid']!=sid
                or type(acl['actor']) is not int or not 0<acl['actor']<2**63
                or type(acl['forum']) is not int or not -(2**63)<=acl['forum']<0):
            raise PermissionError('Worker ACL identity mismatch')
        if {p.name for p in source.iterdir()}!=set(NAMES):
            raise PermissionError('Exact bound credential pair required')
        scope='max:'+sid
        old,new=load_key(old_key,scope),load_key(new_key,scope)
        if old.kid==new.kid or old.secret==new.secret:
            raise PermissionError('Distinct generation keys required')
        yield source,parent,old_key,new_key,old,new
    finally:lock.close()


def _pair(root,sid,key_path):
    if {p.name for p in root.iterdir()}!=set(NAMES):
        raise PermissionError('Incomplete credential generation')
    blobs={n:_read(_file(root,n),65536) for n in NAMES}
    values=load_encrypted_worker(root,sid,key_path)
    viewer=bound_viewer(root,sid,key_path,required=True)
    if blobs!={n:_read(_file(root,n),65536) for n in NAMES}:
        raise PermissionError('Credential generation changed during readback')
    return blobs,values,viewer


def _evidence(before,after,old,new):
    return {'source_kid':old.kid,'target_kid':new.kid,
            'source_sha256':{n:hashlib.sha256(b).hexdigest() for n,b in before.items()},
            'target_sha256':{n:hashlib.sha256(b).hexdigest() for n,b in after.items()},
            'pair_verified':True,'live_launch_authorized':False}


def _target(parent,name):
    if type(name) is not str or not GENERATION.fullmatch(name):
        raise ValueError('Invalid generation name')
    return parent/name


def _sync(root):
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:os.fsync(fd)
    finally:os.close(fd)


def prepare_bound_generation(state,source,parent,sid,old_key,new_key,*,name,operator_approved):
    with _locked(state,source,parent,sid,old_key,new_key,operator_approved=operator_approved) as ctx:
        source,parent,old_key,new_key,old,new=ctx
        target=_target(parent,name)
        if target.exists() or target.is_symlink():raise FileExistsError('Generation already exists')
        before,values,viewer=_pair(source,sid,old_key)
        stage=Path(tempfile.mkdtemp(prefix='.generation-',dir=parent))
        try:
            for filename,record in zip(NAMES,('credentials','account-binding')):
                data=unseal(before[filename],old,'max:'+sid,record)
                blob=seal(data,new,'max:'+sid,record)
                if unseal(blob,new,'max:'+sid,record)!=data:raise RuntimeError('Generation self-check failed')
                _write(stage/filename,blob)
            after,check_values,check_viewer=_pair(stage,sid,new_key)
            if (check_values,check_viewer)!=(values,viewer) or _pair(source,sid,old_key)!=(before,values,viewer):
                raise PermissionError('Credential continuity mismatch')
            if load_key(old_key,'max:'+sid)!=old or load_key(new_key,'max:'+sid)!=new:
                raise PermissionError('Generation keys changed')
            _sync(stage)
            # Exclusive trusted destination writer; never replace existing target.
            if target.exists() or target.is_symlink():raise FileExistsError('Generation already exists')
            stage.rename(target);_sync(parent)
            if _pair(target,sid,new_key)!=(after,values,viewer):
                raise PermissionError('Published generation readback failed')
            return _evidence(before,after,old,new)
        finally:
            if stage.exists():shutil.rmtree(stage)


def verify_bound_generation(state,source,parent,sid,old_key,new_key,*,name,expected,operator_approved):
    """Recheck exact pair and evidence before any separate deployment switch."""
    with _locked(state,source,parent,sid,old_key,new_key,operator_approved=operator_approved) as ctx:
        source,parent,old_key,new_key,old,new=ctx
        target=_private_dir(_target(parent,name))
        before,values,viewer=_pair(source,sid,old_key)
        after,new_values,new_viewer=_pair(target,sid,new_key)
        evidence=_evidence(before,after,old,new)
        if (values,viewer)!=(new_values,new_viewer) or type(expected) is not dict or (
                expected.get('pair_verified') is not True or expected.get('live_launch_authorized') is not False
                or evidence!=expected):
            raise PermissionError('Generation evidence mismatch')
        return evidence
