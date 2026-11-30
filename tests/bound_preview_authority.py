"""Test-only authorization oracle for a fixed synthetic screenshot.

No production endpoint or live browser access. Reads a disposable registry
created by reserved_browser_fixture; uses its synthetic bot identity only.
"""
import hashlib
import json
from pathlib import Path
import sys

from app.capsule_registry import CapsuleRegistry
from app.miniapp_admission import MiniAppAdmission,TOKEN
from app.telegram_control_plane import TelegramControlPlane

BOT='123456:synthetic-fixture-only'


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError()
        result[k]=v
    return result


def authorize(registry,expected_hash,body):
    try:
        if type(body) is not bytes or not 1<=len(body)<=20000:return False
        data=json.loads(body.decode('utf-8'),object_pairs_hook=_unique)
        if type(data) is not dict or set(data)!={'grant','initData'}:return False
        grant=data['grant'];proof=data['initData']
        if type(grant) is not str or not TOKEN.fullmatch(grant):return False
        if hashlib.sha256(grant.encode()).hexdigest()!=expected_hash:return False
        if type(proof) is not str:return False
        result=MiniAppAdmission(TelegramControlPlane(registry)).request_state(
            grant,proof,BOT,include_window=True)
        return result=={'request_state':'WAITING','window_state':'RESERVED'}
    except Exception:return False


def main():
    root,key=sys.argv[1:]
    # Test fixture only; never accept a production registry or arbitrary path
    # supplied by a browser.
    path=Path(root)
    if (not path.is_absolute() or path.name!='registry' or
            not path.parent.name.startswith('m2tg-reserved-') or
            not (path/'capsules.sqlite3').is_file()):
        return 1
    registry=CapsuleRegistry(path)
    try:return 0 if authorize(registry,key,sys.stdin.buffer.read(20001)) else 1
    finally:registry.close()


if __name__=='__main__':raise SystemExit(main())
