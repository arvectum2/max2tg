"""Read-only bot-first navigation; no provisioning or launch authority."""
import sqlite3
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

PREFIX='account:'
PAGES=('home','sessions','connect','help','diagnostics')


def account_page(plane,actor,page,*,gateway=None,worker_labels=None):
    if type(actor) is not int or actor<=0 or page not in PAGES:
        raise ValueError('Invalid account menu')
    if page=='diagnostics':
        from app.account_diagnostics import diagnostic_text
        return diagnostic_text(plane,actor,gateway=gateway,worker_labels=worker_labels),diagnostic_markup()
    row=plane.db.execute("""
        SELECT COUNT(c.session_id) AS total,
               COALESCE(SUM(c.desired_active),0) AS active,
               COUNT(DISTINCT o.user_id) AS linked
        FROM tg_owners o LEFT JOIN capsules c ON c.user_id=o.user_id
        WHERE o.tg_user_id=?
        """,(str(actor),)).fetchone()
    linked=bool(row['linked'])
    if page in ('home','sessions'):
        text=('MAX2TG\n\nTelegram: '+('привязан' if linked else 'не привязан')+
              '\nсессий — '+str(row['total'])+
              '\nВключены в конфигурации — '+str(row['active'])+
              '\nЭто не проверка соединения с MAX.')
        if not linked:text+='\nДля привязки используй персональное приглашение.'
    elif page=='connect':
        text=('Подключение MAX\n\n'
              +('Telegram уже привязан.' if linked else 'Сначала привяжи Telegram по приглашению.')
              +'\nЗащищённый вход в MAX пока недоступен. Не отправляй в чат пароли, SMS-коды или токены.')
    else:
        text=('Помощь MAX2TG\n\nУправление мостом — здесь, обмен сообщениями — в личном форуме Telegram.'
              '\nНе отправляй сюда данные для входа. Для обновления меню используй /start.')
    buttons=[[('Мои сессии','sessions')],[('Как подключить MAX','connect')],[('Диагностика','diagnostics')],[('Помощь','help')]] if page=='home' else [[('Главное меню','home')]]
    return text,InlineKeyboardMarkup([[InlineKeyboardButton(label,callback_data=PREFIX+target)
        for label,target in line] for line in buttons])


def diagnostic_markup():
    return InlineKeyboardMarkup([[InlineKeyboardButton('Главное меню',callback_data=PREFIX+'home')]])


async def account_menu_callback(update,plane,*,bot_id,miniapp=None):
    """Only the actor's private bot message. No identity in callback data."""
    q=getattr(update,'callback_query',None)
    if q is None:return
    data=getattr(q,'data',None)
    if not isinstance(data,str) or not data.startswith(PREFIX):return
    page=data[len(PREFIX):]
    actor=getattr(q,'from_user',None);msg=getattr(q,'message',None)
    chat=getattr(msg,'chat',None);author=getattr(msg,'from_user',None)
    if (page not in PAGES or type(bot_id) is not int or bot_id<=0
            or actor is None or getattr(actor,'is_bot',False)
            or type(actor.id) is not int or actor.id<=0
            or chat is None or chat.type!='private' or chat.id!=actor.id
            or author is None or author.id!=bot_id or not getattr(author,'is_bot',False)
            or getattr(q,'inline_message_id',None) is not None
            or any(getattr(msg,k,None) for k in
                ('forward_origin','forward_date','is_automatic_forward','sender_chat','via_bot'))):
        await q.answer('Меню недоступно.',show_alert=True)
        return
    try:text,markup=account_page(plane,actor.id,page)
    except sqlite3.Error:
        await q.answer('Временно недоступно.',show_alert=True)
        return
    if page=='connect' and miniapp is not None and miniapp.admission.plane is plane:
        try:
            button=miniapp.button(actor.id)
        except (PermissionError,ValueError,KeyError):
            pass
        except sqlite3.Error:
            await q.answer('Временно недоступно.',show_alert=True)
            return
        else:
            text=('Подключение MAX\n\nВстроенное окно проверит принадлежность аккаунта. '
                  'Вход в MAX ещё не подключён. Не отправляй пароли и коды в чат.')
            markup=InlineKeyboardMarkup([[button],*markup.inline_keyboard])
    await q.answer()
    from telegram.error import BadRequest
    try:await q.edit_message_text(text,reply_markup=markup)
    except BadRequest as exc:
        if 'message is not modified' not in str(exc).lower():raise
