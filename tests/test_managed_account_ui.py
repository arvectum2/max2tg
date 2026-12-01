"""Synthetic private menus through the actual single shared polling runtime."""
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock
import pytest
from telegram.error import TimedOut,RetryAfter
from app.capsule_registry import CapsuleRegistry
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_admission_guard import AdmissionGuard
from app.miniapp_window_owner import WindowOwner
from app.shared_onboarding import SharedOnboarding
from app.shared_gateway_runtime import SharedGatewayRuntime
from app.managed_account_ui import classify
from tests.test_shared_onboarding import bot,REQ,ACTOR,FORUM
from tests.test_shared_gateway_ipc import _telegram_update

ORIGIN='https://miniapp.example.test'


def private(uid,text='/start',actor=ACTOR):
    return {'update_id':uid,'message':{'message_id':uid+1,'date':1,
        'chat':{'id':actor,'type':'private'},'from':{'id':actor,'is_bot':False},'text':text}}


def callback(uid,page='connect',actor=ACTOR):
    return {'update_id':uid,'callback_query':{'id':str(uid),'data':'account:'+page,
        'from':{'id':actor,'is_bot':False},'message':{'message_id':10,'date':1,
        'chat':{'id':actor,'type':'private'},'from':{'id':999,'is_bot':True}}}}


@pytest.mark.parametrize('kind',['foreign','forward','inline','group','unknown','wrong_author','inaccessible','edited','bot_actor','non_command'])
def test_invalid_private_updates_reserved_without_action(kind):
    u=callback(1);q=u['callback_query'];m=q['message']
    if kind=='foreign':m['chat']['id']=202
    elif kind=='forward':m['forward_origin']={'type':'user'}
    elif kind=='inline':q['inline_message_id']='x'
    elif kind=='group':m['chat']['type']='supergroup'
    elif kind=='unknown':q['data']='account:delete'
    elif kind=='wrong_author':m['from']['id']=998
    elif kind=='inaccessible':m['date']=0
    elif kind=='edited':u={'update_id':1,'edited_message':private(1)['message']}
    elif kind=='bot_actor':q['from']['is_bot']=True
    else:u=private(1,'unrelated private text')
    assert classify(u,999)==(True,None)


@pytest.fixture
def runtime(tmp_path):
    r=CapsuleRegistry(tmp_path/'registry');o=SharedOnboarding(r)
    sid=o.reserve(REQ,ACTOR,FORUM);raw=bot()
    raw.get_updates=AsyncMock(return_value=[])
    raw.send_message=AsyncMock(return_value=NS(message_id=101))
    raw.answer_callback_query=AsyncMock(return_value=True)
    raw.edit_message_text=AsyncMock(return_value=True)
    admission=MiniAppAdmission(o.plane)
    WindowOwner(admission,verify_stopped=lambda _:False)
    root=tmp_path/'retained-guard';root.mkdir(mode=0o700)
    guard=AdmissionGuard(root,r.root)
    guard.provision(r.db,operator_approved=True,writers_stopped=True)
    yield r,o,sid,raw,guard
    r.close()


async def test_real_poller_menu_and_webapp_use_same_budget_after_checkpoint(runtime):
    r,o,sid,raw,guard=runtime
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    try:
        await g.start()
        calls=[]
        async def record(**kw):
            assert g._offset()==3
            calls.append(kw)
            return True
        raw.send_message.side_effect=record
        raw.answer_callback_query.side_effect=record
        raw.edit_message_text.side_effect=record
        raw.get_updates.return_value=[private(1),callback(2)]
        assert await g.poll_once()==0
        assert g._offset()==3 and len(calls)==3
        assert calls[0]['chat_id']==ACTOR and 'сессий — 1' in calls[0]['text']
        assert calls[1]=={'callback_query_id':'2'}
        assert calls[2]['chat_id']==ACTOR and calls[2]['message_id']==10
        button=calls[2]['reply_markup'].inline_keyboard[0][0]
        assert button.web_app.url.startswith(ORIGIN+'/miniapp/#m2tg_grant=')
        assert r.db.execute('SELECT COUNT(*) FROM miniapp_grants').fetchone()[0]==1
        assert g.inbox.db.execute('SELECT COUNT(*) FROM telegram_ingress').fetchone()[0]==0
        assert not r.get(sid)['desired_active']
        assert g.bot.budget.next_slot>0
    finally:await g.close()


async def test_ambiguous_send_not_retried_and_claim_not_stored(runtime):
    r,o,sid,raw,guard=runtime
    owner=r.create_account();token=o.plane.generate_claim(owner)
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    try:
        await g.start();raw.send_message.side_effect=TimedOut()
        raw.get_updates.return_value=[private(1,'/start '+token,actor=202)]
        assert await g.poll_once()==0
        assert g._offset()==2 and o.plane.owner(202)==owner
        raw.send_message.assert_awaited_once()
        raw.get_updates.return_value=[]
        assert await g.poll_once()==0
        raw.send_message.assert_awaited_once()
        assert g.inbox.db.execute('SELECT COUNT(*) FROM telegram_ingress').fetchone()[0]==0
    finally:await g.close()


async def test_menu_budget_retryafter_and_batch_bound(runtime):
    r,o,sid,raw,guard=runtime
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    try:
        await g.start();raw.get_updates.return_value=[private(i) for i in range(1,9)]
        assert await g.poll_once()==0
        assert raw.send_message.await_count==4 and g._offset()==9
        raw.send_message.side_effect=RetryAfter(5)
        raw.get_updates.return_value=[private(9),private(10)]
        assert await g.poll_once()==0
        assert raw.send_message.await_count==5 and g._offset()==11
        assert g.bot.budget.remaining>0
        assert await g.poll_once()==0 and raw.send_message.await_count==5
    finally:await g.close()


async def test_disabled_by_default_and_group_ingress_unchanged(runtime):
    r,o,sid,raw,guard=runtime
    with pytest.raises(ValueError):SharedGatewayRuntime(r,raw,account_ui_origin=ORIGIN)
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True)
    try:
        await g.start();raw.get_updates.return_value=[private(1),callback(2)]
        assert await g.poll_once()==0
        raw.send_message.assert_not_awaited();raw.edit_message_text.assert_not_awaited()
    finally:await g.close()
    await o.verify_forum(REQ,raw);o.confirm_provisioned(REQ,check=lambda *_:True)
    await o.activate(REQ,raw,check=lambda *_:True);o.plane.bind_topic(sid,42,77,ACTOR)
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory(prefix='m2ui-',dir='/tmp') as channel:
        g=SharedGatewayRuntime(r,raw,channels={sid:Path(channel)},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
        try:
            await g.start();raw.get_updates.return_value=[private(3),_telegram_update(4,ACTOR,FORUM,77,'ordinary')]
            assert await g.poll_once()==1 and g._offset()==5
            assert g.inbox.row(4)['session_id']==sid
            raw.send_message.assert_awaited_once()
        finally:await g.close()


async def test_timeout_does_not_retry_and_preserves_offset(runtime,monkeypatch):
    import asyncio
    r,o,sid,raw,guard=runtime
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    try:
        await g.start()
        monkeypatch.setattr('app.managed_account_ui.BATCH_SECONDS',.15)
        async def slow(**kw):
            await asyncio.sleep(3)
        raw.send_message.side_effect=slow
        raw.get_updates.return_value=[private(1),private(2)]
        assert await g.poll_once()==0
        assert g._offset()==3 and raw.send_message.await_count==1
        raw.get_updates.return_value=[]
        assert await g.poll_once()==0 and raw.send_message.await_count==1
    finally:await g.close()


async def test_account_ui_requires_retained_guard(runtime):
    r,o,sid,raw,guard=runtime
    with pytest.raises(PermissionError,match='explicit retained'):
        SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN)
    guard.path.unlink()
    with pytest.raises(PermissionError,match='guard unavailable'):
        SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    # Failed admission start released gateway lock; ordinary non-auth route can run.
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True)
    await g.close()
