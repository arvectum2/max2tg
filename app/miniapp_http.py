"""Opt-in WSGI surface for Mini App admission; not a standalone server.

Deploy only behind a reviewed TLS/rate-limit boundary with body logging
disabled. No MAX credentials, browser session or runtime launch endpoint.
"""
import json
from pathlib import Path
from app.miniapp_entry import MAX_BODY, redeem_request

ASSETS=Path(__file__).with_name('miniapp_ui')
ROUTES={
    '/miniapp/':('index.html','text/html; charset=utf-8'),
    '/miniapp/screen.css':('screen.css','text/css; charset=utf-8'),
    '/miniapp/entry.js':('entry.js','text/javascript; charset=utf-8')
}
HEADERS=[
    ('Cache-Control','no-store'),
    ('Referrer-Policy','no-referrer'),
    ('X-Content-Type-Options','nosniff'),
    ('Content-Security-Policy',"default-src 'none'; script-src 'self' https://telegram.org; style-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self' https://web.telegram.org"),
]
STATUS={200:'200 OK',400:'400 Bad Request',403:'403 Forbidden',404:'404 Not Found',503:'503 Service Unavailable'}


def build_miniapp_http(entry,bot_token,*,identity_only_pilot=False):
    if not isinstance(bot_token,str) or not bot_token:raise ValueError('Bot identity required')
    assets={path:(content_type,(ASSETS/name).read_bytes()) for path,(name,content_type) in ROUTES.items()}
    if type(identity_only_pilot) is not bool:raise ValueError('Invalid pilot flag')
    if identity_only_pilot:
        content_type,html=assets['/miniapp/']
        html=html.replace(b'<h1>', '<p role="note">Проверка Mini App. Вход в MAX не выполняется.</p><h1>'.encode(),1)
        assets['/miniapp/']=(content_type,html)

    def application(env,start_response):
        def send(code,body,content_type='application/json'):
            if isinstance(body,dict):body=json.dumps(body,separators=(',',':')).encode()
            start_response(STATUS[code],[*HEADERS,('Content-Type',content_type),('Content-Length',str(len(body)))])
            return [body]
        denied={'status':'denied','browser_launch_authorized':False}
        if env.get('wsgi.url_scheme')!='https' or env.get('QUERY_STRING'):
            return send(403,denied)
        path=env.get('PATH_INFO');method=env.get('REQUEST_METHOD')
        if method=='GET' and path in assets:
            content_type,body=assets[path];return send(200,body,content_type)
        actions={'/miniapp/redeem':'redeem','/miniapp/status':'status','/miniapp/cancel':'cancel'}
        if method!='POST' or path not in actions:return send(404,denied)
        if env.get('HTTP_ORIGIN')!=entry.origin or env.get('CONTENT_TYPE')!='application/json':
            return send(403,denied)
        try:
            length=env.get('CONTENT_LENGTH','')
            if not isinstance(length,str) or not length.isascii() or not length.isdecimal() or len(length)>5:
                raise ValueError()
            size=int(length)
            if not 1<=size<=MAX_BODY:raise ValueError()
            body=env['wsgi.input'].read(size)
            if len(body)!=size:raise ValueError()
        except (ValueError,KeyError,OSError,TypeError):
            return send(400,denied)
        code,result=redeem_request(entry,bot_token,origin=env['HTTP_ORIGIN'],
            content_type=env['CONTENT_TYPE'],body=body,action=actions[path])
        return send(code,result)
    return application
