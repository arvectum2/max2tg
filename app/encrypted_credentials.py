"""Explicit encrypted credentials; no automatic legacy plaintext fallback."""
import json,re
from pathlib import Path
from app.worker_secrets import _validate
from app.encrypted_storage import install_envelope,open_envelope,rotate_envelope


def _worker_path(folder):
    p=Path(folder)
    if (p/'max.json').exists() or (p/'max.json').is_symlink():raise PermissionError('Plaintext worker secret prohibited in encrypted mode')
    return p/'max.enc'


def install_encrypted_worker(folder,sid,values,key_path):
    data=json.dumps(_validate(sid,values),separators=(',',':')).encode()
    install_envelope(_worker_path(folder),data,key_path,'max:'+sid,'credentials')


def load_encrypted_worker(folder,sid,key_path):
    data=open_envelope(_worker_path(folder),key_path,'max:'+sid,'credentials')
    if len(data)>32768:raise ValueError('Worker secret limit')
    try:return _validate(sid,json.loads(data))
    except (TypeError,ValueError,UnicodeError):raise ValueError('Invalid encrypted worker secret') from None


def rotate_encrypted_worker(folder,sid,old,new,*,state=None):
    """Trusted offline unbound worker only; bound pairs need atomic migration.

    Use the same worker lock as initial binding and credential replacement.
    Never rotate just one of the two records for a bound account.
    """
    from app.recovery_manifest import _private_dir,_file
    from app.runtime_lock import RuntimeLock
    from app.capsule_registry import CapsuleRegistry
    from app.coordinated_backup import _disjoint
    from app.worker_provision import _read
    CapsuleRegistry._check_id(sid)
    if state is None:raise PermissionError('Explicit stopped worker state required')
    state=_private_dir(state);folder=_private_dir(folder)
    old_root=_private_dir(Path(old).parent);new_root=_private_dir(Path(new).parent)
    _disjoint([state,folder,old_root])
    _disjoint([state,folder,new_root])
    lock=RuntimeLock(_file(state,'worker.lock'))
    try:
        acl=json.loads(_read(state/'worker-acl.json',4096))
        if (type(acl) is not dict or set(acl)!={'sid','actor','forum'} or acl['sid']!=sid
                or type(acl['actor']) is not int or not 0<acl['actor']<2**63
                or type(acl['forum']) is not int or not -(2**63)<=acl['forum']<0):
            raise PermissionError('Worker ACL identity mismatch')
        pin=folder/'account.enc'
        if pin.exists() or pin.is_symlink():
            raise PermissionError('Bound account requires coordinated key migration')
        load_encrypted_worker(folder,sid,old)
        return rotate_envelope(_worker_path(folder),old,new,'max:'+sid,'credentials')
    finally:lock.close()


def _token(bot_id,token):
    if type(bot_id) is not int or not 0<bot_id<2**63 or type(token) is not str or len(token)>4096 or not re.fullmatch(str(bot_id)+r':[A-Za-z0-9_-]+',token):raise ValueError('Invalid bot credential identity')
    return token


def install_encrypted_bot(folder,bot_id,token,key_path):
    install_envelope(Path(folder)/'telegram.enc',_token(bot_id,token).encode(),key_path,'telegram:'+str(bot_id),'bot-token')


def load_encrypted_bot(folder,bot_id,key_path):
    data=open_envelope(Path(folder)/'telegram.enc',key_path,'telegram:'+str(bot_id),'bot-token')
    try:return _token(bot_id,data.decode('ascii'))
    except (ValueError,UnicodeError):raise ValueError('Invalid encrypted bot secret') from None


def rotate_encrypted_bot(folder,bot_id,old,new):
    load_encrypted_bot(folder,bot_id,old)
    return rotate_envelope(Path(folder)/'telegram.enc',old,new,'telegram:'+str(bot_id),'bot-token')
