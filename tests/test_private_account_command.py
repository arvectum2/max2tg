"""Synthetic private Telegram commands, no Bot API requests."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.telegram_gateway import private_account_command


@pytest.fixture
def plane(tmp_path):
    registry=CapsuleRegistry(tmp_path/'store')
    try:yield TelegramControlPlane(registry)
    finally:registry.close()


def update(text,*,actor=111,chat=111,private=True,**extra):
    person=NS(id=actor,is_bot=False)
    msg=NS(text=text,from_user=person,reply_text=AsyncMock(),**extra)
    return NS(effective_chat=NS(id=chat,type='private' if private else 'supergroup'),
              effective_user=person,message=msg),msg


@pytest.mark.parametrize('kind',['forwarded','automatic','inline','sender_chat','edited','wrong_actor','group','bot','prefix'])
async def test_non_direct_or_wrong_command_cannot_consume_claim(plane,kind):
    user=plane.capsules.create_account();code=plane.generate_claim(user)
    u,m=update('/start '+code)
    if kind=='forwarded':m.forward_origin=object()
    elif kind=='automatic':m.is_automatic_forward=True
    elif kind=='inline':m.via_bot=object()
    elif kind=='sender_chat':m.sender_chat=object()
    elif kind=='edited':u.message=None;u.edited_message=m
    elif kind=='wrong_actor':m.from_user=NS(id=222)
    elif kind=='group':u.effective_chat.type='supergroup'
    elif kind=='bot':u.effective_user.is_bot=True
    elif kind=='prefix':m.text='/starter '+code
    await private_account_command(u,plane)
    m.reply_text.assert_not_awaited()
    assert plane.owner(111) is None
    assert plane.claim_owner(111,code)==user


async def test_valid_direct_claim_single_use(plane):
    user=plane.capsules.create_account();code=plane.generate_claim(user)
    u,m=update('/start '+code)
    await private_account_command(u,plane)
    assert plane.owner(111)==user and 'подключён' in m.reply_text.await_args.args[0]
    assert code not in m.reply_text.await_args.args[0]
    await private_account_command(u,plane)
    assert 'недействительно' in m.reply_text.await_args.args[0]


async def test_status_only_own_configured_counts_not_health_or_private_fields(plane):
    r=plane.capsules
    for actor in (111,222):
        owner=r.create_account();plane.claim_owner(actor,plane.generate_claim(owner))
        for _ in range(actor//111):
            sid=r.create_capsule(owner)
            r.db.execute("UPDATE capsules SET desired_active=1,status='ONLINE',last_error='secret-marker' WHERE session_id=?",(sid,))
    u,m=update('/status')
    await private_account_command(u,plane)
    text=m.reply_text.await_args.args[0]
    assert 'сессий — 1' in text and 'конфигурации — 1' in text
    assert 'не проверка соединения' in text and 'secret-marker' not in text and 'ONLINE' not in text
    m.reply_text.reset_mock();m.text='/status чужой'
    await private_account_command(u,plane);m.reply_text.assert_not_awaited()
