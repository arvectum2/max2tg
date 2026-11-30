import io
import json
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import pytest
from app.miniapp_client_pilot import isolated_pilot,read_token
from tests.test_miniapp_admission import BOT,signed

ORIGIN='https://pilot.example.test'


def pilot_context():
    return isolated_pilot(actor=111,bot_id=123456,origin=ORIGIN,token=BOT)


def bot(bot_id=123456):
    return SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(id=bot_id,is_bot=True)),
        send_message=AsyncMock())


def request(pilot,path='/miniapp/',body=b'',method='GET',**override):
    env={'REMOTE_ADDR':'127.0.0.1','HTTP_HOST':'pilot.example.test','HTTP_X_FORWARDED_PROTO':'https',
         'HTTP_ORIGIN':ORIGIN,'REQUEST_METHOD':method,'PATH_INFO':path,'QUERY_STRING':'',
         'CONTENT_TYPE':'application/json','CONTENT_LENGTH':str(len(body)),'wsgi.input':io.BytesIO(body)}
    env.update(override);response=[]
    payload=b''.join(pilot(env,lambda s,h:response.extend([s,dict(h)])))
    return response[0],response[1],payload


async def test_private_pilot_end_to_end_and_cleanup():
    with pilot_context() as p:
        root=p.registry.root
        b=bot()
        assert request(p)[0]=='403 Forbidden'
        await p.invite(b)
        b.send_message.assert_awaited_once()
        args=b.send_message.await_args.kwargs
        assert args['chat_id']==111
        assert 'не вход в MAX' in args['text']
        url=urlsplit(args['reply_markup'].inline_keyboard[0][0].web_app.url)
        assert url.netloc=='pilot.example.test' and not url.query
        grant=url.fragment.split('=',1)[1]
        proof=signed(stamp=int(time.time()))
        body=json.dumps({'grant':grant,'initData':proof}).encode()
        code,headers,html=request(p)
        assert code=='200 OK' and headers['Cache-Control']=='no-store'
        assert b'<input' not in html and grant.encode() not in html
        for overrides in ({'HTTP_HOST':'foreign.example.test'},{'HTTP_X_FORWARDED_PROTO':'http'},
                          {'REMOTE_ADDR':'192.0.2.1'},{'HTTP_ORIGIN':'https://foreign.example.test'}):
            assert request(p,'/miniapp/redeem',body,'POST',**overrides)[0]=='403 Forbidden'
        wrong=json.dumps({'grant':grant,'initData':signed(222,stamp=int(time.time()))}).encode()
        assert request(p,'/miniapp/redeem',wrong,'POST')[0]=='403 Forbidden'
        code,_,raw=request(p,'/miniapp/redeem',body,'POST')
        assert code=='200 OK' and json.loads(raw)['browser_launch_authorized'] is False
        assert request(p,'/miniapp/redeem',body,'POST')[0]=='403 Forbidden'
        assert request(p,'/miniapp/browser',body,'POST')[0]=='404 Not Found'
        assert request(p,'/miniapp/cancel',body,'POST')[0]=='200 OK'
        assert p.evidence()=={'invitation_issued':True,'identity_verified':True,
            'cancellation_verified':True,'active_workers':0,'browser_launch_authorized':False,'requests':7}
        with pytest.raises(PermissionError):await p.invite(b)
        p.deadline=time.monotonic()-1
        assert request(p)[0]=='403 Forbidden'
    assert not root.exists()


async def test_wrong_bot_never_sends():
    with pilot_context() as p:
        b=bot(999)
        with pytest.raises(PermissionError):await p.invite(b)
        b.send_message.assert_not_awaited()
        assert not p.evidence()['invitation_issued']
        assert request(p)[0]=='403 Forbidden'


def test_private_explicit_token_file(tmp_path):
    path=tmp_path/'dedicated-test-token'
    path.write_text('123456:'+ 'a'*32)
    path.chmod(0o600)
    assert read_token(path,123456)=='123456:'+ 'a'*32
    with pytest.raises(PermissionError):read_token(path,999)
    path.chmod(0o644)
    with pytest.raises(PermissionError):read_token(path,123456)
    path.chmod(0o600)
    link=tmp_path/'link';link.symlink_to(path)
    with pytest.raises(OSError):read_token(link,123456)


async def test_actual_loopback_http_roundtrip():
    from concurrent.futures import ThreadPoolExecutor
    from http.client import HTTPConnection
    from wsgiref.simple_server import make_server
    from app.miniapp_client_pilot import QuietServer,QuietHandler

    with pilot_context() as p:
        b=bot();await p.invite(b)
        url=urlsplit(b.send_message.await_args.kwargs['reply_markup'].inline_keyboard[0][0].web_app.url)
        grant=url.fragment.split('=',1)[1]
        body=json.dumps({'grant':grant,'initData':signed(stamp=int(time.time()))}).encode()
        with make_server('127.0.0.1',0,p,server_class=QuietServer,handler_class=QuietHandler) as server:
            server.timeout=3
            def client(path,method,payload):
                c=HTTPConnection('127.0.0.1',server.server_port,timeout=3)
                try:
                    c.request(method,path,body=payload,headers={'Host':'pilot.example.test',
                        'X-Forwarded-Proto':'https','Origin':ORIGIN,'Content-Type':'application/json'})
                    response=c.getresponse()
                    return response.status,response.read()
                finally:c.close()
            with ThreadPoolExecutor(max_workers=1) as pool:
                for path,method,payload in [('/miniapp/','GET',None),('/miniapp/redeem','POST',body),('/miniapp/cancel','POST',body)]:
                    result=pool.submit(client,path,method,payload)
                    server.handle_request()
                    code,data=result.result(timeout=4)
                    assert code==200
                    if method=='GET':assert 'Проверка Mini App. Вход в MAX не выполняется.'.encode() in data
            assert p.evidence()['identity_verified'] and p.evidence()['cancellation_verified']
