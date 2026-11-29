"""Verify Telegram Mini App initData; never accept initDataUnsafe as identity."""
from dataclasses import dataclass
import hashlib
import hmac
import json
import re
import time
from urllib.parse import parse_qsl

MAX_AGE=120
HEX=re.compile(r'[0-9a-f]{64}')
KEY=re.compile(r'[A-Za-z_][A-Za-z0-9_]{0,63}')


@dataclass(frozen=True)
class MiniAppIdentity:
    actor: int
    proof: str
    issued_at: int


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError('Duplicate field')
        result[k]=v
    return result


def validate_init_data(raw,bot_token,*,now=None):
    """Bot-owned server only; no raw init data or token in errors or logs."""
    try:
        if not isinstance(raw,str) or not 1<=len(raw)<=16384:
            raise ValueError()
        if not isinstance(bot_token,str) or not bot_token:
            raise ValueError()
        if re.search(r'%(?![0-9a-fA-F]{2})',raw):raise ValueError()
        pairs=parse_qsl(raw,keep_blank_values=True,strict_parsing=True,
            encoding='utf-8',errors='strict',max_num_fields=32)
        values=_unique(pairs)
        if any(not KEY.fullmatch(k) or '\n' in v or '\r' in v for k,v in values.items()):
            raise ValueError()
        received=values.pop('hash')
        if not HEX.fullmatch(received):raise ValueError()
        message='\n'.join(k+'='+v for k,v in sorted(values.items())).encode()
        key=hmac.digest(b'WebAppData',bot_token.encode(),'sha256')
        expected=hmac.new(key,message,hashlib.sha256).hexdigest()
        if not hmac.compare_digest(received,expected):raise ValueError()
        stamp=values['auth_date']
        if not re.fullmatch(r'[0-9]{1,12}',stamp):raise ValueError()
        issued=int(stamp);now=time.time() if now is None else now
        if not 0<=now-issued<=MAX_AGE:raise ValueError()
        user=json.loads(values['user'],object_pairs_hook=_unique)
        actor=user['id']
        if type(actor) is not int or not 0<actor<2**63 or user.get('is_bot',False) is not False:
            raise ValueError()
        return MiniAppIdentity(actor,received,issued)
    except (ValueError,TypeError,KeyError,UnicodeError,OverflowError,RecursionError):
        raise PermissionError('Invalid or expired Telegram identity') from None
