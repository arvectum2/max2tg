from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app.bot_account_menu import account_page,account_menu_callback
from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.telegram_gateway import private_account_command


@pytest.fixture
def plane(tmp_path):
    r=CapsuleRegistry(tmp_path/'registry')
    try:
        p=TelegramControlPlane(r)
        for actor,n in ((111,1),(222,2)):
            owner=r.create_account()
            p.claim_owner(actor,p.generate_claim(owner))
            for _ in range(n):
                sid=r.create_capsule(owner)
                r.db.execute("UPDATE capsules SET desired_active=1,status='ONLINE',last_error='PRIVATE_MARKER' WHERE session_id=?",(sid,))
        yield p
    finally:r.close()


def callback(data='account:sessions',actor=111,chat=111):
    q=NS(data=data,from_user=NS(id=actor,is_bot=False),
         message=NS(chat=NS(id=chat,type='private'),from_user=NS(id=999,is_bot=True)),
         answer=AsyncMock(),edit_message_text=AsyncMock(),inline_message_id=None)
    return NS(callback_query=q),q


def test_menu_is_owner_scoped_and_contains_only_navigation(plane):
    for actor,total in ((111,1),(222,2),(333,0)):
        text,markup=account_page(plane,actor,'home')
        assert f'сессий — {total}' in text
        assert 'не проверка соединения' in text
        assert 'PRIVATE_MARKER' not in text and 'ONLINE' not in text
        assert [b.callback_data for line in markup.inline_keyboard for b in line]==[
            'account:sessions','account:connect','account:diagnostics','account:help']
        for row in plane.capsules.list_capsules():
            assert row['session_id'] not in text and row['user_id'] not in text


async def test_start_menu_and_read_only_callbacks(plane):
    person=NS(id=111,is_bot=False)
    msg=NS(text='/start',from_user=person,reply_text=AsyncMock())
    u=NS(effective_chat=NS(id=111,type='private'),effective_user=person,message=msg)
    before=plane.capsules.list_capsules()
    await private_account_command(u,plane)
    assert msg.reply_text.await_args.kwargs['reply_markup'].inline_keyboard
    for page in ('sessions','connect','help','home'):
        u,q=callback('account:'+page)
        await account_menu_callback(u,plane,bot_id=999)
        q.answer.assert_awaited_once()
        q.edit_message_text.assert_awaited_once()
        if page=='connect':assert 'пока недоступен' in q.edit_message_text.await_args.args[0]
    assert before==plane.capsules.list_capsules()


@pytest.mark.parametrize('kind',['foreign_chat','group','foreign_bot','user_author','inline','forward','bad_page','bot_actor','missing_message'])
async def test_invalid_callbacks_do_not_read_or_edit(plane,kind,monkeypatch):
    u,q=callback()
    if kind=='foreign_chat':q.message.chat.id=222
    elif kind=='group':q.message.chat.type='supergroup'
    elif kind=='foreign_bot':q.message.from_user.id=998
    elif kind=='user_author':q.message.from_user.is_bot=False
    elif kind=='inline':q.inline_message_id='synthetic'
    elif kind=='forward':q.message.forward_origin=object()
    elif kind=='bad_page':q.data='account:delete'
    elif kind=='bot_actor':q.from_user.is_bot=True
    elif kind=='missing_message':q.message=None
    def fail(*args):raise AssertionError('Invalid callback queried registry')
    monkeypatch.setattr('app.bot_account_menu.account_page',fail)
    await account_menu_callback(u,plane,bot_id=999)
    q.answer.assert_awaited_once()
    q.edit_message_text.assert_not_awaited()


async def test_actual_application_handler_routes_menu_without_forwarding(plane):
    from app.telegram_gateway import build_telegram_application
    engine=NS(plane=plane,accept=AsyncMock())
    app=build_telegram_application('123456:synthetic-test-token',engine)
    handler=app.handlers[0][0].callback
    context=NS(bot=NS(id=999))
    u,q=callback()
    u.effective_chat=q.message.chat;u.effective_user=q.from_user
    await handler(u,context)
    q.edit_message_text.assert_awaited_once()
    engine.accept.assert_not_awaited()
    u,q=callback()
    q.message.chat.type='supergroup'
    u.effective_chat=q.message.chat;u.effective_user=q.from_user
    await handler(u,context)
    q.edit_message_text.assert_not_awaited()
    engine.accept.assert_not_awaited()
    q.data='ordinary:group'
    u.to_dict=lambda:{'update_id':42}
    await handler(u,context)
    engine.accept.assert_awaited_once_with({'update_id':42})


async def test_duplicate_click_is_safe(plane):
    from telegram.error import BadRequest
    u,q=callback()
    q.edit_message_text.side_effect=BadRequest('Message is not modified')
    await account_menu_callback(u,plane,bot_id=999)
    q.answer.assert_awaited_once()
