"""Private account UI on the existing single managed Telegram poller.

Consume an update only after its polling checkpoint commits. Menu responses
are best effort, never replayed after ambiguous delivery. No raw command,
invitation or generated grant is persisted in the ingress journal.
"""
import asyncio
import sqlite3
from dataclasses import dataclass
from telegram import InlineKeyboardMarkup
from telegram.error import TelegramError,BadRequest
from app.bot_account_menu import PREFIX,PAGES,account_page
from app.telegram_budget import ApiDeferred

MAX_BATCH=4
BATCH_SECONDS=2
FORWARD_FIELDS=('forward_origin','forward_date','is_automatic_forward','sender_chat','via_bot')


@dataclass(frozen=True,repr=False)
class AccountAction:
    actor:int
    page:str
    callback:str|None=None
    message_id:int|None=None
    claim:str|None=None


def _positive(value):return type(value) is int and 0<value<2**63


def _direct(message,actor):
    if type(message) is not dict or type(actor) is not dict:return False
    chat=message.get('chat')
    return (type(chat) is dict and chat.get('type')=='private'
        and _positive(actor.get('id')) and actor.get('is_bot') is False
        and type(chat.get('id')) is int and chat['id']==actor['id']
        and not any(message.get(k) for k in FORWARD_FIELDS))


def classify(update,bot_id):
    """Return (reserved, action). Invalid account callbacks never route to MAX."""
    q=update.get('callback_query')
    if type(q) is dict and isinstance(q.get('data'),str) and q['data'].startswith(PREFIX):
        page=q['data'][len(PREFIX):];actor=q.get('from');msg=q.get('message')
        if (page not in PAGES or not _direct(msg,actor) or q.get('inline_message_id') is not None
                or not isinstance(q.get('id'),str) or not 1<=len(q['id'])<=128
                or not _positive(msg.get('message_id')) or msg.get('date')==0):
            return True,None
        author=msg.get('from')
        if (type(author) is not dict or not _positive(author.get('id'))
                or author['id']!=bot_id or author.get('is_bot') is not True):
            return True,None
        return True,AccountAction(actor['id'],page,q['id'],msg['message_id'])
    msg=update.get('message')
    edited=update.get('edited_message')
    for candidate in (msg,edited):
        if type(candidate) is not dict:continue
        chat=candidate.get('chat')
        if type(chat) is not dict or chat.get('type')!='private':continue
        if candidate is edited:return True,None
        actor=msg.get('from')
        if not _direct(msg,actor):return True,None
        text=msg.get('text')
        if not isinstance(text,str) or len(text)>300:return True,None
        parts=text.split()
        if parts==['/start']:return True,AccountAction(actor['id'],'home')
        if parts==['/status']:return True,AccountAction(actor['id'],'sessions')
        if parts==['/diagnostics']:return True,AccountAction(actor['id'],'diagnostics')
        if len(parts)==2 and parts[0]=='/start':
            return True,AccountAction(actor['id'],'claim',claim=parts[1])
        return True,None
    return False,None


class ManagedAccountUI:
    def __init__(self,plane,bot,*,miniapp=None,gateway=None):
        self.plane=plane;self.bot=bot;self.miniapp=miniapp;self.gateway=gateway
        if miniapp is not None and miniapp.admission.plane is not plane:
            raise ValueError('Mini App registry mismatch')

    async def handle(self,action):
        actor=action.actor
        if action.page=='claim':
            try:self.plane.claim_owner(actor,action.claim)
            except (ValueError,PermissionError):
                text='Приглашение недействительно или уже использовано.'
            except sqlite3.Error:
                text='Привязка временно недоступна. Повтори позже.'
            else:text='Telegram подключён. Открой /start.'
            await self.bot.send_message(chat_id=actor,text=text)
            return
        if action.page=='diagnostics' and self.gateway is not None:
            from app.bot_account_menu import diagnostic_markup
            text,markup=await self.gateway.read_text(actor),diagnostic_markup()
        else:
            text,markup=account_page(self.plane,actor,action.page,gateway=self.gateway)
        if action.page=='connect' and self.miniapp is not None:
            try:button=self.miniapp.button(actor)
            except (PermissionError,ValueError,KeyError):pass
            except (sqlite3.Error,OSError):
                text="Подключение временно недоступно. Повтори позже."
            else:
                text='Подключение MAX\n\nВстроенное окно проверит принадлежность аккаунта. Вход MAX пока недоступен.'
                markup=InlineKeyboardMarkup([[button],*markup.inline_keyboard])
        if action.callback is None:
            await self.bot.send_message(chat_id=actor,text=text,reply_markup=markup)
        else:
            await self.bot.answer_callback_query(callback_query_id=action.callback)
            try:await self.bot.edit_message_text(chat_id=actor,message_id=action.message_id,text=text,reply_markup=markup)
            except BadRequest as exc:
                if 'message is not modified' not in str(exc).lower():raise

    async def dispatch(self,actions):
        # Checkpoint already committed; never retry on timeout/cooldown or
        # ambiguous API side effect. User can explicitly request a new menu.
        try:
            async with asyncio.timeout(BATCH_SECONDS):
                for action in actions[:MAX_BATCH]:
                    try:await self.handle(action)
                    except (ApiDeferred,TelegramError,sqlite3.Error):break
        except TimeoutError:pass
