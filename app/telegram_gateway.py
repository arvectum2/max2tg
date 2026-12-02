"""P2.2 one-bot Telegram ingress, not wired into personal launchd.

One Application receives Telegram updates. Each update is authorized and
durably journaled before being forwarded to its session over authenticated
local IPC. Worker credentials and session state are not shared in the
routing registry. Optional central text egress is journaled; worker IPC wiring is later.
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
from typing import Awaitable,Callable

from app.telegram_inbox import TelegramInbox
from app.telegram_egress import TelegramEgress
from app.telegram_ipc import CapsuleIpcClient
from app.telegram_control_plane import TelegramControlPlane

log=logging.getLogger(__name__)


class TelegramGatewayEngine:
    def __init__(self,plane:TelegramControlPlane,inbox:TelegramInbox,
                 deliver:Callable[[str,dict],Awaitable[bool]]|None=None,
                 *,egress:TelegramEgress|None=None,topic_scoped=False):
        self.plane=plane
        self.inbox=inbox
        self.deliver=deliver or CapsuleIpcClient(plane.capsules).deliver
        self.egress=egress
        self.topic_scoped=topic_scoped
        self._locks={}

    def enqueue_egress_text(self,sid:str,source_key:str,text:str) -> str:
        """Trusted gateway only; resolve Telegram target by active tenant route."""
        if self.egress is None:
            raise RuntimeError("Central Telegram egress is not configured")
        return self.egress.enqueue(sid,source_key,text)

    async def drain_egress(self,bot,limit:int=50,*,exclude=(),fair=False,concurrency=1)->dict[str,int]:
        """Explicitly called by single-bot gateway; never starts polling."""
        if self.egress is None:
            raise RuntimeError("Central Telegram egress is not configured")
        return await self.egress.drain(bot,limit,exclude=exclude,fair=fair,concurrency=concurrency)

    def _trusted_topic(self,sid,update):
        message=update.get('message') or {}
        if not isinstance(message,dict):return False
        return self.plane.max_chat_for_thread(sid,message.get('message_thread_id')) is not None

    async def _deliver_scoped(self,sid,update):
        if self.topic_scoped and not self._trusted_topic(sid,update):return False
        return await self.deliver(sid,update)

    async def accept(self,raw_update:dict) -> str:
        """No network if route invalid. Owner-only forum dispatch."""
        if self.topic_scoped:
            from app.telegram_inbox import identity
            chat,actor=identity(raw_update);sid=self.plane.route_group(chat,actor)
            if not sid or not self._trusted_topic(sid,raw_update):return "DENIED"
        admitted=self.inbox.ingest(raw_update)
        if admitted is None:
            return "DENIED"
        update_id,session=admitted
        async with self._locks.setdefault(session,asyncio.Lock()):
            return await self.inbox.dispatch(update_id,self._deliver_scoped)

    async def drain(self,limit:int=100,*,exclude=(),concurrency=1,fair=False)->dict:
        """Replay only definitely unsent RECEIVED rows after recovery."""
        if type(concurrency) is not int or not 1<=concurrency<=8:raise ValueError('Invalid ingress concurrency')
        if concurrency>1:
            groups={}
            for uid in self.inbox.ready(limit,exclude=exclude,fair=fair):
                groups.setdefault(self.inbox.row(uid)['session_id'],[]).append(uid)
            gate=asyncio.Semaphore(concurrency);results={}
            async def deliver_group(sid,ids):
                async with gate,self._locks.setdefault(sid,asyncio.Lock()):
                    for uid in ids:
                        result=await self.inbox.dispatch(uid,self._deliver_scoped)
                        results[result]=results.get(result,0)+1
                        if result=='RECEIVED':break
            tasks=[asyncio.create_task(deliver_group(sid,ids)) for sid,ids in groups.items()]
            try:
                if tasks:await asyncio.gather(*tasks)
            finally:
                for task in tasks:
                    if not task.done():task.cancel()
                if tasks:await asyncio.gather(*tasks,return_exceptions=True)
            return results
        results={}
        for update_id in self.inbox.ready(limit,exclude=exclude,fair=fair):
            row=self.inbox.row(update_id)
            session=row["session_id"]
            async with self._locks.setdefault(session,asyncio.Lock()):
                result=await self.inbox.dispatch(update_id,self._deliver_scoped)
                results[result]=results.get(result,0)+1
        return results


async def private_account_command(update,plane):
    """Only a new direct private message can consume an invitation.

    Trusted Telegram update metadata, not forwarded text or callback data,
    supplies the actor. This adapter is offline until explicitly deployed.
    """
    chat=update.effective_chat
    actor=update.effective_user
    msg=update.message
    if (chat is None or chat.type!="private" or actor is None or msg is None
            or getattr(actor,'is_bot',False) or type(actor.id) is not int
            or actor.id<=0 or chat.id!=actor.id
            or getattr(getattr(msg,'from_user',None),'id',None)!=actor.id
            or any(getattr(msg,k,None) for k in
                ('forward_origin','forward_date','is_automatic_forward','sender_chat','via_bot'))
            or not isinstance(msg.text,str) or len(msg.text)>300):
        return
    parts=msg.text.split()
    if len(parts)==2 and parts[0]=="/start":
        try:
            plane.claim_owner(actor.id,parts[1])
        except (ValueError,PermissionError):
            await msg.reply_text("Приглашение недействительно или уже использовано.")
        except sqlite3.Error:
            # Never log the raw invitation or SQLite diagnostic here.
            await msg.reply_text("Привязка временно недоступна. Повтори позже.")
        else:
            await msg.reply_text("Telegram подключён. MAX-сессия будет доступна после настройки.")
    elif len(parts)==1 and parts[0] in ("/start","/status","/diagnostics"):
        from app.bot_account_menu import account_page
        try:text,markup=account_page(plane,actor.id,{'/start':'home','/status':'sessions','/diagnostics':'diagnostics'}[parts[0]])
        except sqlite3.Error:
            await msg.reply_text("Меню временно недоступно. Повтори позже.")
        else:await msg.reply_text(text,reply_markup=markup)


def build_telegram_application(token:str,engine:TelegramGatewayEngine,*,miniapp=None):
    """One PTB getUpdates consumer; caller must explicitly start it.

    This is a runnable ingress/control adapter, but the P2.1 workers are NOT
    yet wired to the shared bot for outbound API calls; see P2.2 roadmap.
    """
    if miniapp is not None and miniapp.admission.plane is not engine.plane:
        raise ValueError('Mini App registry mismatch')
    from telegram import Update
    from telegram.ext import ApplicationBuilder,TypeHandler

    app=ApplicationBuilder().token(token).concurrent_updates(False).build()

    async def process(update,context):
        chat=update.effective_chat
        actor=update.effective_user
        query=getattr(update,'callback_query',None)
        if query is not None and isinstance(query.data,str) and query.data.startswith('account:'):
            from app.bot_account_menu import account_menu_callback
            await account_menu_callback(update,engine.plane,bot_id=context.bot.id,miniapp=miniapp)
            return
        if chat and chat.type=="private":
            await private_account_command(update,engine.plane)
            return
        if chat is None or actor is None:
            return
        try:
            result=await engine.accept(update.to_dict())
        except Exception:
            log.exception("Telegram gateway ingestion failed")
            return
        if result in ("UNKNOWN","BLOCKED"):
            log.warning("Telegram gateway item needs operator review status=%s",
                        result)

    app.add_handler(TypeHandler(Update,process))
    return app
