"""One participant, identity-only Mini App compatibility pilot.

Separate ephemeral registry. No worker, MAX browser, polling or production
state. A reviewed TLS proxy must forward to the loopback-only listener and
overwrite Host / X-Forwarded-Proto; never log request or response bodies.
"""
import argparse
import asyncio
from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
import tempfile
import time
from urllib.parse import urlsplit
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from telegram import Bot, InlineKeyboardMarkup
from app.capsule_registry import CapsuleRegistry
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from app.miniapp_entry import MiniAppEntry, validate_origin
from app.miniapp_http import build_miniapp_http
from app.telegram_control_plane import TelegramControlPlane

LIMIT=120
MAX_REQUESTS=64


class QuietServer(WSGIServer):
    def handle_error(self,*_):pass


class QuietHandler(WSGIRequestHandler):
    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def log_message(self,*_):pass

    def get_stderr(self):
        # WSGI errors may include untrusted request data. Never persist them.
        return QuietErrors()


class QuietErrors:
    def write(self,_):pass
    def flush(self):pass


class Pilot:
    def __init__(self,registry,*,actor,bot_id,origin,token,guard):
        if any(type(n) is not int or not 0<n<2**63 for n in (actor,bot_id)) or actor==bot_id:
            raise ValueError('Dedicated participant and bot required')
        if not isinstance(token,str) or not token.startswith(str(bot_id)+':'):
            raise ValueError('Dedicated bot identity mismatch')
        self.actor=actor;self.bot_id=bot_id
        self.origin=validate_origin(origin)
        self.host=urlsplit(self.origin).hostname
        self.registry=registry
        self.plane=TelegramControlPlane(registry)
        owner=registry.create_account()
        self.plane.claim_owner(actor,self.plane.generate_claim(owner))
        registry.create_capsule(owner)
        self.admission=GuardedMiniAppAdmission(self.plane,guard)
        self.entry=MiniAppEntry(self.admission,origin=origin)
        self.app=build_miniapp_http(self.entry,token,identity_only_pilot=True)
        self.sent=False;self.deadline=None;self.requests=0

    async def invite(self,bot):
        if self.sent:raise PermissionError('One invitation only')
        self.sent=True
        identity=await bot.get_me()
        if identity.id!=self.bot_id or identity.is_bot is not True:
            raise PermissionError('Dedicated bot identity mismatch')
        self.deadline=time.monotonic()+LIMIT
        button=self.entry.button(self.actor)
        await bot.send_message(chat_id=self.actor,
            text='MAX2TG: проверка Mini App. Только проверка Telegram, не вход в MAX. Не вводи и не отправляй пароли или коды.',
            reply_markup=InlineKeyboardMarkup([[button]]))

    def __call__(self,env,start_response):
        def deny():
            start_response('403 Forbidden',[('Content-Type','text/plain'),
                ('Cache-Control','no-store'),('Content-Length','6')])
            return [b'denied']
        if (self.deadline is None or time.monotonic()>=self.deadline or
                self.requests>=MAX_REQUESTS or env.get('REMOTE_ADDR')!='127.0.0.1' or
                env.get('HTTP_HOST')!=self.host or env.get('HTTP_X_FORWARDED_PROTO')!='https'):
            return deny()
        self.requests+=1
        # The loopback peer is the separately reviewed TLS proxy.
        env=dict(env,**{'wsgi.url_scheme':'https'})
        return self.app(env,start_response)

    def evidence(self):
        db=self.registry.db
        grants=db.execute('SELECT COUNT(*),COUNT(consumed) FROM miniapp_grants').fetchone()
        cancelled=db.execute("SELECT COUNT(*) FROM miniapp_requests WHERE state='CANCELLED'").fetchone()[0]
        active=db.execute('SELECT COUNT(*) FROM capsules WHERE desired_active!=0').fetchone()[0]
        return {'invitation_issued':bool(grants[0]),'identity_verified':grants[1]==1,
                'cancellation_verified':cancelled==1,'active_workers':active,
                'browser_launch_authorized':False,'requests':self.requests}


@contextmanager
def isolated_pilot(**kw):
    with tempfile.TemporaryDirectory(prefix='m2tg-client-pilot-') as folder:
        registry=CapsuleRegistry(Path(folder)/'registry')
        try:
            plane=TelegramControlPlane(registry)
            admission=MiniAppAdmission(plane)
            WindowOwner(admission,verify_stopped=lambda _:False)
            guard_root=Path(folder)/'admission-guard';guard_root.mkdir(mode=0o700)
            guard=AdmissionGuard(guard_root,registry.root)
            guard.provision(registry.db,operator_approved=True,writers_stopped=True)
            yield Pilot(registry,guard=guard,**kw)
        finally:registry.close()


def read_token(path,bot_id):
    # Explicit new test-only secret, never inspect environment or existing bot state.
    if not path.is_absolute():raise PermissionError('Absolute test token path required')
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    try:
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=os.getuid() or info.st_mode&0o077 or info.st_nlink!=1:
            raise PermissionError('Private test token file required')
        raw=os.read(fd,257)
        if not 1<=len(raw)<=256:raise PermissionError('Invalid test token')
        token=raw.decode('ascii').strip()
        if not re.fullmatch(str(bot_id)+r':[A-Za-z0-9_-]{20,128}',token):
            raise PermissionError('Dedicated bot identity mismatch')
        return token
    finally:os.close(fd)


async def run(args):
    if not args.approved_test_only:raise PermissionError('Explicit pilot authorization required')
    token=read_token(args.token_file,args.bot_id)
    with isolated_pilot(actor=args.actor,bot_id=args.bot_id,origin=args.origin,token=token) as pilot:
        with make_server('127.0.0.1',args.port,pilot,server_class=QuietServer,handler_class=QuietHandler) as server:
            server.timeout=.25
            async with Bot(token) as bot:
                await asyncio.wait_for(pilot.invite(bot),15)
            while time.monotonic()<pilot.deadline and pilot.requests<MAX_REQUESTS:
                server.handle_request()
                if pilot.evidence()['cancellation_verified']:break
            # Only redacted aggregate evidence. No actual MAX or browser work.
            import json
            result=pilot.evidence()
            print(json.dumps(result,sort_keys=True),flush=True)
            if not (result['identity_verified'] and result['cancellation_verified']
                    and result['active_workers']==0):
                raise PermissionError('Pilot incomplete')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--approved-test-only',action='store_true')
    parser.add_argument('--actor',type=int,required=True)
    parser.add_argument('--bot-id',type=int,required=True)
    parser.add_argument('--origin',required=True)
    parser.add_argument('--port',type=int,required=True)
    parser.add_argument('--token-file',type=Path,required=True)
    args=parser.parse_args()
    if not 1024<=args.port<=65535:parser.error('Private unprivileged port required')
    try:asyncio.run(run(args))
    except Exception:
        # Exception strings from transport libraries can contain sensitive URLs.
        parser.exit(1,'Pilot not completed; check dedicated bot, consent and HTTPS proxy. No automatic retry.\n')


if __name__=='__main__':main()
