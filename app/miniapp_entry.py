"""Explicitly configured Mini App entry, no browser launch capability."""
import json
import re
import sqlite3
from urllib.parse import urlsplit

from telegram import InlineKeyboardButton, WebAppInfo

from app.miniapp_admission import TOKEN

MAX_BODY=20000


def validate_origin(origin):
    if not isinstance(origin,str):raise ValueError('Invalid Mini App origin')
    parts=urlsplit(origin)
    if (parts.scheme!='https' or not parts.hostname or parts.username is not None
            or parts.password is not None or parts.port is not None
            or parts.path or parts.query or parts.fragment
            or not re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)+',parts.hostname)
            or origin!='https://'+parts.hostname):
        raise ValueError('Invalid Mini App origin')
    return origin


class MiniAppEntry:
    """Opt-in adapter. Owner identity must already come from trusted bot metadata."""
    def __init__(self,admission,*,origin):
        self.admission=admission
        self.origin=validate_origin(origin)

    def button(self,actor):
        if type(actor) is not int or actor<=0:raise PermissionError('Invalid actor')
        owner=self.admission.plane.owner(actor)
        if owner is None:raise PermissionError('No linked owner')
        rows=self.admission.db.execute(
            'SELECT session_id FROM capsules WHERE user_id=? ORDER BY session_id LIMIT 2',(owner,)).fetchall()
        if len(rows)!=1:raise PermissionError('Exact single session required')
        token=self.admission.issue(actor,owner,rows[0]['session_id'])
        # Fragment avoids putting the grant in normal HTTP access logs.
        # Real Telegram clients must be checked for fragment preservation.
        return InlineKeyboardButton('Открыть защищённое окно',
            web_app=WebAppInfo(self.origin+'/miniapp/#m2tg_grant='+token))


def _unique(pairs):
    result={}
    for k,v in pairs:
        if k in result:raise ValueError('Duplicate field')
        result[k]=v
    return result


def redeem_request(entry,bot_token,*,origin,content_type,body,action="redeem"):
    """Transport-independent JSON boundary, no HTTP listener by default.

    Caller must enforce HTTPS, body cap before read, rate limits and no
    request/response body logging. Origin is an additional check, not auth.
    """
    denied={'status':'denied','browser_launch_authorized':False}
    if action not in ('redeem','status','cancel') or origin!=entry.origin or content_type!='application/json':
        return 403,denied
    try:
        if not isinstance(body,bytes) or not 1<=len(body)<=MAX_BODY:raise ValueError()
        data=json.loads(body.decode('utf-8'),object_pairs_hook=_unique)
        if type(data) is not dict or set(data)!={'grant','initData'}:raise ValueError()
        if not isinstance(data['grant'],str) or not TOKEN.fullmatch(data['grant']):raise ValueError()
        if not isinstance(data['initData'],str):raise ValueError()
        if action=='redeem':
            result=entry.admission.redeem(data['grant'],data['initData'],bot_token)
            if result['identity_verified'] is not True or result['browser_launch_authorized'] is not False:
                raise PermissionError()
            state='WAITING';window_state='NONE'
        else:
            detail=entry.admission.request_state(data['grant'],data['initData'],bot_token,
                cancel=action=='cancel',include_window=True)
            state=detail['request_state'];window_state=detail['window_state']
    except (PermissionError,KeyError,ValueError,TypeError,UnicodeError,RecursionError):
        return 403,denied
    except (sqlite3.Error,OSError):
        return 503,{'status':'unavailable','browser_launch_authorized':False}
    return 200,{'status':'identity_verified','request_state':state,'window_state':window_state,'browser_launch_authorized':False}
