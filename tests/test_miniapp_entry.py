import io
import json
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest

from app.bot_account_menu import account_menu_callback
from app.miniapp_entry import MiniAppEntry,redeem_request
from app.miniapp_http import build_miniapp_http
from tests.test_miniapp_admission import BOT,signed
pytest_plugins = ("tests.test_miniapp_admission",)

ORIGIN='https://miniapp.example.test'


def grant(button):
    url=urlsplit(button.web_app.url)
    assert url.scheme=='https' and url.netloc=='miniapp.example.test'
    assert not url.query and url.path=='/miniapp/'
    return url.fragment.split('=',1)[1]


def test_entry_only_exact_single_owned_session(store):
    r,p,a,users=store;entry=MiniAppEntry(a,origin=ORIGIN)
    token=grant(entry.button(111))
    assert token not in repr([tuple(row) for row in r.db.execute('SELECT * FROM miniapp_grants')])
    with pytest.raises(PermissionError):entry.button(333)
    r.create_capsule(users[0][1])
    with pytest.raises(PermissionError):entry.button(111)
    assert grant(entry.button(222))!=token


@pytest.mark.parametrize('origin',['http://miniapp.example.test','https://user@miniapp.example.test','https://miniapp.example.test/path','https://miniapp.example.test?x=1','https://miniapp.example.test#x','https://miniapp.example.test:443'])
def test_origin_not_user_controlled(store,origin):
    with pytest.raises(ValueError):MiniAppEntry(store[2],origin=origin)


def test_redemption_only_signed_actor_and_no_authority(store):
    r,p,a,users=store;entry=MiniAppEntry(a,origin=ORIGIN);token=grant(entry.button(111))
    def post(proof,origin=ORIGIN):
        return redeem_request(entry,BOT,origin=origin,content_type='application/json',
            body=json.dumps({'grant':token,'initData':proof}).encode())
    assert post(signed(222))[0]==403
    assert post(signed(),origin='https://other.example.test')[0]==403
    assert post(signed())==(200,{'status':'identity_verified','request_state':'WAITING','window_state':'NONE','browser_launch_authorized':False})
    assert post(signed())[0]==403
    assert not r.get(users[0][2])['desired_active']


def test_http_real_wsgi_boundary(store):
    r,p,a,users=store;entry=MiniAppEntry(a,origin=ORIGIN);app=build_miniapp_http(entry,BOT)
    token=grant(entry.button(111))
    def call(path='/miniapp/redeem',body=b'',method='POST',**override):
        env={'PATH_INFO':path,'REQUEST_METHOD':method,'wsgi.url_scheme':'https','QUERY_STRING':'',
            'HTTP_ORIGIN':ORIGIN,'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(body)),
            'wsgi.input':io.BytesIO(body)}
        env.update(override);response=[]
        data=b''.join(app(env,lambda s,h:response.extend([s,dict(h)])))
        return response[0],response[1],data
    code,h,html=call('/miniapp/',method='GET')
    assert code=='200 OK' and h['Cache-Control']=='no-store'
    assert b'telegram-web-app.js' in html and b'<input' not in html
    assert token.encode() not in html
    body=json.dumps({'grant':token,'initData':signed()}).encode()
    assert call(body=body,HTTP_ORIGIN='https://wrong.example.test')[0]=='403 Forbidden'
    assert call(body=body,CONTENT_LENGTH='20001')[0]=='400 Bad Request'
    assert call(body=body,CONTENT_LENGTH=str(len(body)+1))[0]=='400 Bad Request'
    assert call(body=body,QUERY_STRING='grant=leak')[0]=='403 Forbidden'
    assert call(body=body,**{'wsgi.url_scheme':'http'})[0]=='403 Forbidden'
    assert call(body=b'{"grant":"x","grant":"y","initData":"z"}')[0]=='403 Forbidden'
    assert call(body=body)[0]=='200 OK'
    assert call(body=body)[0]=='403 Forbidden'
    assert json.loads(call('/miniapp/status',body=body)[2])['request_state']=='WAITING'
    assert call('/miniapp/cancel',body=body,HTTP_ORIGIN='https://wrong.example.test')[0]=='403 Forbidden'
    assert json.loads(call('/miniapp/cancel',body=body)[2])['request_state']=='CANCELLED'
    assert json.loads(call('/miniapp/status',body=body)[2])['request_state']=='CANCELLED'
    assert call('/miniapp/browser',body=b'{}')[0]=='404 Not Found'


async def test_callback_issues_only_in_own_private_context(store):
    r,p,a,_=store;entry=MiniAppEntry(a,origin=ORIGIN)
    q=NS(data='account:connect',from_user=NS(id=111,is_bot=False),
        message=NS(chat=NS(id=222,type='private'),from_user=NS(id=999,is_bot=True)),
        answer=AsyncMock(),edit_message_text=AsyncMock(),inline_message_id=None)
    u=NS(callback_query=q)
    await account_menu_callback(u,p,bot_id=999,miniapp=entry)
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_grants').fetchone()[0]==0
    q.message.chat.id=111
    await account_menu_callback(u,p,bot_id=999,miniapp=entry)
    button=q.edit_message_text.await_args.kwargs['reply_markup'].inline_keyboard[0][0]
    assert grant(button)
    assert r.db.execute('SELECT COUNT(*) FROM miniapp_grants').fetchone()[0]==1


def test_window_status_bound_to_exact_request_and_no_browser_authority(store):
    import hashlib
    from app.miniapp_window_owner import WindowOwner
    r,p,a,users=store;entry=MiniAppEntry(a,origin=ORIGIN)
    token=grant(entry.button(111))
    def post(token,proof,action):
        return redeem_request(entry,BOT,origin=ORIGIN,content_type='application/json',
            body=json.dumps({'grant':token,'initData':proof}).encode(),action=action)
    assert post(token,signed(),'redeem')[1]['window_state']=='NONE'
    w=WindowOwner(a,verify_stopped=lambda _:True)
    actor,owner,sid=users[0]
    w.reserve(hashlib.sha256(token.encode()).hexdigest(),actor=actor,owner=owner,sid=sid,operator_approved=True)
    assert post(token,signed(222),'status')[0]==403
    assert post(token,signed(query_id='other'),'status')[0]==403
    assert post(token,signed(),'status')==(200,{'status':'identity_verified','request_state':'WAITING','window_state':'RESERVED','browser_launch_authorized':False})
    second=grant(entry.button(222))
    assert post(second,signed(222),'redeem')[1]['window_state']=='NONE'
    assert post(second,signed(222),'status')[1]['window_state']=='NONE'
    assert post(token,signed(),'cancel')[1]['window_state']=='RESERVED'
    assert post(token,signed(),'status')[1]['request_state']=='CANCELLED'
    w.retire(retire_and_verify=lambda _:True)
    assert post(token,signed(),'status')[1]['window_state']=='RETIRED'


def test_corrupt_window_binding_is_denied(store):
    import hashlib
    from app.miniapp_window_owner import WindowOwner
    r,p,a,users=store;entry=MiniAppEntry(a,origin=ORIGIN);token=grant(entry.button(111))
    a.redeem(token,signed(),BOT)
    w=WindowOwner(a,verify_stopped=lambda _:True)
    actor,owner,sid=users[0]
    w.reserve(hashlib.sha256(token.encode()).hexdigest(),actor=actor,owner=owner,sid=sid,operator_approved=True)
    r.db.execute("UPDATE miniapp_window_claims SET actor='222'")
    code,body=redeem_request(entry,BOT,origin=ORIGIN,content_type='application/json',
        body=json.dumps({'grant':token,'initData':signed()}).encode(),action='status')
    assert code==403 and 'window_state' not in body
