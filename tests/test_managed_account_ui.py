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


async def test_diagnostics_through_managed_poller(runtime):
    r,_o,_sid,raw,guard=runtime
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    try:
        await g.start()
        before=r.list_capsules()
        raw.get_updates.return_value=[private(1,'/diagnostics'),callback(2,'diagnostics'),private(3,'/diagnostics',actor=202)]
        assert await g.poll_once()==0
        assert g._offset()==4
        assert raw.send_message.await_count==2
        assert 'живое соединение не проверено' in raw.send_message.await_args_list[0].kwargs['text']
        assert 'Нет доступных сессий' in raw.send_message.await_args_list[1].kwargs['text']
        assert raw.edit_message_text.await_count==1
        assert g.inbox.db.execute('SELECT COUNT(*) FROM telegram_ingress').fetchone()[0]==0
        assert before==r.list_capsules()
    finally:await g.close()


async def test_gateway_diagnostics_counts_and_freshness(runtime):
    import tempfile
    from pathlib import Path
    r,o,sid,raw,guard=runtime
    await o.verify_forum(REQ,raw)
    o.confirm_provisioned(REQ,check=lambda *_:True)
    await o.activate(REQ,raw,check=lambda *_:True)
    o.plane.bind_topic(sid,42,77,ACTOR)
    with tempfile.TemporaryDirectory(prefix='m2diag-',dir='/tmp') as channel:
        g=SharedGatewayRuntime(r,raw,channels={sid:Path(channel)},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
        try:
            await g.start()
            clock=[100.]
            g.diagnostics.clock=lambda:clock[0]
            assert 'нет свежего' in g.diagnostics.polling_label()
            g.egress.enqueue(sid,'synthetic:1','private payload',max_chat_id=42)
            foreign=r.create_account()
            o.plane.claim_owner(202,o.plane.generate_claim(foreign))
            foreign_sid=r.create_capsule(foreign)
            # Synthetic ledger rows exercise bounded counting without network.
            for i in range(101):
                g.inbox.db.execute("INSERT INTO telegram_ingress VALUES(?,?,?,?,?,?,?,?)",
                    (1000+i,sid,str(FORUM),str(ACTOR),'synthetic','x','UNKNOWN',1.))
            g.inbox.db.execute("INSERT INTO telegram_ingress VALUES(?,?,?,?,?,?,?,?)",
                (2000,foreign_sid,'-999','202','secret foreign','x','BLOCKED',1.))
            raw.get_updates.return_value=[private(1,'/diagnostics'),_telegram_update(2,ACTOR,FORUM,77,'ordinary')]
            assert await g.poll_once()==1
            text=raw.send_message.await_args.kwargs['text']
            assert 'ответ Bot API получен 0 с назад' in text
            assert 'TG→MAX: ждут 1, в работе 0, неизвестно >100, заблокировано 0' in text
            assert 'MAX→TG: ждут 1, в работе 0, неизвестно 0' in text
            assert 'private payload' not in text and 'secret foreign' not in text
            assert sid not in text and foreign_sid not in text
            with pytest.raises(PermissionError):g.diagnostics.describe(202,sid)
            clock[0]=176.
            assert 'нет свежего' in g.diagnostics.polling_label()
            raw.get_updates.side_effect=TimedOut()
            assert await g.poll_once()==0
            assert 'недоступна' in g.diagnostics.polling_label()
        finally:await g.close()


async def test_worker_label_rechecks_ownership_after_ipc(runtime,monkeypatch):
    from pathlib import Path
    import tempfile
    from app.telegram_ipc import ensure_ipc_key
    r,o,sid,raw,guard=runtime
    await o.verify_forum(REQ,raw)
    o.confirm_provisioned(REQ,check=lambda *_:True)
    await o.activate(REQ,raw,check=lambda *_:True)
    ensure_ipc_key(r,sid)
    with tempfile.TemporaryDirectory(prefix='m2diag-',dir='/tmp') as channel:
        g=SharedGatewayRuntime(r,raw,channels={sid:Path(channel)},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
        try:
            await g.start()
            observed=AsyncMock(return_value='AUTHORIZED_RECENT_RX')
            monkeypatch.setattr('app.telegram_ipc.worker_diagnostic',observed)
            assert await g.diagnostics.worker_labels(202)=={}
            observed.assert_not_awaited()
            assert await g.diagnostics.worker_labels(ACTOR)=={sid:'AUTHORIZED_RECENT_RX'}
            observed.assert_awaited_once()
            async def revoked(*args):
                r.db.execute("UPDATE capsules SET desired_active=0 WHERE session_id=?",(sid,))
                return 'AUTHORIZED_RECENT_RX'
            observed.side_effect=revoked
            assert await g.diagnostics.worker_labels(ACTOR)=={sid:'UNKNOWN'}
        finally:await g.close()


async def test_diagnostic_locked_database_explicit_reply(runtime,tmp_path,monkeypatch):
    import sqlite3
    from app.account_diagnostics import UNAVAILABLE
    r,o,sid,raw,guard=runtime
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    locked=tmp_path/"locked.sqlite3"
    db=sqlite3.connect(locked,isolation_level=None)
    locked.chmod(0o600)
    db.execute("CREATE TABLE fixture(x)")
    db.execute("BEGIN EXCLUSIVE")
    try:
        await g.start()
        monkeypatch.setattr(r,"db_path",locked)
        raw.get_updates.return_value=[private(1,"/diagnostics"),callback(2,"diagnostics")]
        assert await g.poll_once()==0
        assert g._offset()==3
        assert raw.send_message.await_args.kwargs["text"]==UNAVAILABLE
        assert raw.edit_message_text.await_args.kwargs["text"]==UNAVAILABLE
    finally:
        db.close();await g.close()


async def test_slow_diagnostic_reader_does_not_block_loop_or_spawn_more(runtime,monkeypatch):
    import asyncio,time,threading
    from app import gateway_diagnostics as module
    from app.account_diagnostics import UNAVAILABLE
    r,o,sid,raw,guard=runtime
    g=SharedGatewayRuntime(r,raw,channels={},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
    started=threading.Event();release=threading.Event();calls=[]
    def slow(*args,**kw):
        calls.append(1);started.set();release.wait(3)
        raise TimeoutError()
    monkeypatch.setattr(module,"_read_snapshot",slow)
    try:
        await g.start()
        before=time.monotonic()
        task=asyncio.create_task(g.diagnostics.read_text(ACTOR))
        ticks=0
        while not task.done():
            await asyncio.sleep(.01);ticks+=1
        assert await task==UNAVAILABLE and started.is_set()
        assert time.monotonic()-before<.8 and ticks>=5
        assert await g.diagnostics.read_text(ACTOR)==UNAVAILABLE
        assert len(calls)==1
    finally:
        release.set()
        if g.diagnostics._read_job is not None:
            await asyncio.gather(g.diagnostics._read_job,return_exceptions=True)
        await g.close()


async def test_diagnostic_read_text_rechecks_route_after_ipc(runtime,monkeypatch):
    from pathlib import Path
    import tempfile
    from app.telegram_ipc import ensure_ipc_key
    r,o,sid,raw,guard=runtime
    await o.verify_forum(REQ,raw)
    o.confirm_provisioned(REQ,check=lambda *_:True)
    await o.activate(REQ,raw,check=lambda *_:True)
    ensure_ipc_key(r,sid)
    with tempfile.TemporaryDirectory(prefix='m2diag-',dir='/tmp') as channel:
        g=SharedGatewayRuntime(r,raw,channels={sid:Path(channel)},external_only=True,managed=True,account_ui_origin=ORIGIN,admission_guard=guard)
        try:
            await g.start()
            observed=AsyncMock(return_value='AUTHORIZED_RECENT_RX')
            monkeypatch.setattr('app.telegram_ipc.worker_diagnostic',observed)
            assert 'Нет доступных сессий' in await g.diagnostics.read_text(202)
            observed.assert_not_awaited()
            assert 'недавно получены данные' in await g.diagnostics.read_text(ACTOR)
            async def revoked(*args):
                r.db.execute("UPDATE capsules SET desired_active=0 WHERE session_id=?",(sid,))
                return 'AUTHORIZED_RECENT_RX'
            observed.side_effect=revoked
            text=await g.diagnostics.read_text(ACTOR)
            assert 'недавно получены данные' not in text
            assert 'TG→MAX: ждут' not in text
            assert sid not in text
        finally:await g.close()
