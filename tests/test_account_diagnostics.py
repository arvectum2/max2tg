import time

import pytest

from app.account_diagnostics import diagnostic_text
from app.bot_account_menu import account_menu_callback, account_page
from app.capsule_registry import CapsuleRegistry
from app.managed_account_ui import classify
from app.telegram_control_plane import TelegramControlPlane
from tests.test_bot_account_menu import callback
from tests.test_managed_account_ui import private


@pytest.fixture
def plane(tmp_path):
    registry = CapsuleRegistry(tmp_path / "registry")
    try:
        control = TelegramControlPlane(registry)
        for actor, count in ((111, 1), (222, 2)):
            owner = registry.create_account()
            control.claim_owner(actor, control.generate_claim(owner))
            for _ in range(count):
                sid = registry.create_capsule(owner)
                registry.set_status(sid, "ONLINE", "PRIVATE_MARKER")
        yield control
    finally:
        registry.close()


def test_scope_and_unknown(plane):
    before = plane.capsules.list_capsules()
    for actor, count in ((111, 1), (222, 2), (333, 0)):
        text = diagnostic_text(plane, actor)
        assert text.count("Сессия ") == count
        assert "живое соединение не проверено" in text
        assert "нет подтверждённых данных" in text
        assert "PRIVATE_MARKER" not in text
        for row in before:
            assert row["session_id"] not in text and row["user_id"] not in text
    assert before == plane.capsules.list_capsules()


@pytest.mark.parametrize("offset", [-121, 1, -100000])
def test_stale_future(plane, offset):
    now = time.time()
    plane.db.execute("UPDATE capsules SET updated_at=?", (now + offset,))
    text = diagnostic_text(plane, 111, now=now)
    assert "устарели или недостоверны" in text
    assert "online" not in text


def test_reauth_and_invalid_state(plane):
    plane.db.execute("UPDATE capsules SET status='AUTH_REQUIRED', updated_at=?", (time.time(),))
    assert "нужен повторный вход" in diagnostic_text(plane, 111)
    plane.db.execute("UPDATE capsules SET status='SECRET_MARKER'")
    assert "SECRET_MARKER" not in diagnostic_text(plane, 111)


@pytest.mark.parametrize("actor", [True, 0, -1, "111", 2**63])
def test_invalid_actor(plane, actor):
    with pytest.raises(ValueError):
        diagnostic_text(plane, actor)


async def test_menu_and_command(plane):
    text, markup = account_page(plane, 111, "diagnostics")
    assert "диагностика" in text
    assert markup.inline_keyboard[0][0].callback_data == "account:home"
    update, q = callback("account:diagnostics")
    await account_menu_callback(update, plane, bot_id=999)
    assert q.edit_message_text.await_args.args[0] == text
    update, q = callback("account:diagnostics", chat=222)
    await account_menu_callback(update, plane, bot_id=999)
    q.edit_message_text.assert_not_awaited()
    reserved, action = classify(private(1, "/diagnostics", actor=111), 999)
    assert reserved and action.page == "diagnostics" and action.actor == 111
    assert classify(private(1, "/diagnostics 222", actor=111), 999) == (True, None)


def test_closed_registry_returns_explicit_unavailable():
    import sqlite3
    from types import SimpleNamespace
    from app.account_diagnostics import UNAVAILABLE
    db=sqlite3.connect(":memory:");db.close()
    assert diagnostic_text(SimpleNamespace(db=db),111)==UNAVAILABLE
    text,markup=account_page(SimpleNamespace(db=db),111,"diagnostics")
    assert text==UNAVAILABLE
    assert markup.inline_keyboard[0][0].callback_data=="account:home"


def test_confirmed_receipt_observations_are_bounded_and_time_valid():
    import sqlite3
    from app.gateway_diagnostics import _receipt_observation,LIMIT
    db=sqlite3.connect(":memory:");db.row_factory=sqlite3.Row
    try:
        db.execute("CREATE TABLE telegram_egress(session_id,status,updated_at,created_at,telegram_id)")
        db.executemany("INSERT INTO telegram_egress VALUES(?,?,?,?,?)",[
            ("own","SENT",90,87,1),("own","SENT",80,79,2),
            ("foreign","SENT",99,98,3),("own","UNKNOWN",100,99,4)])
        assert _receipt_observation(db,"telegram_egress","own",100)=="последнее подтверждение текстового журнала 10 с назад; время в журнале 3.0 с"
        db.execute("UPDATE telegram_egress SET updated_at=101 WHERE telegram_id=2")
        assert "нет достоверного" in _receipt_observation(db,"telegram_egress","own",100)
        db.execute("UPDATE telegram_egress SET updated_at=80,telegram_id=0 WHERE telegram_id=2")
        assert "нет достоверного" in _receipt_observation(db,"telegram_egress","own",100)
        db.executemany("INSERT INTO telegram_egress VALUES(?,?,?,?,?)",[("own","SENT",70,69,5)]*LIMIT)
        assert "пределах выборки" in _receipt_observation(db,"telegram_egress","own",100)
    finally:db.close()


def test_page_length_preserves_delivery_disclaimer():
    from types import SimpleNamespace
    from app.account_diagnostics import format_diagnostic
    rows=[{"session_id":str(i),"status":"ONLINE","desired_active":1,"updated_at":1} for i in range(21)]
    gateway=SimpleNamespace(describe=lambda *a,**kw:["я"*1000]*4)
    text=format_diagnostic(rows,now=1000,gateway=gateway,actor=111)
    assert len(text.encode("utf-16-le"))//2<=4096
    assert "Часть диагностических данных" in text
    assert "живое соединение не проверено" in text
    assert "Сквозная задержка доставки" in text
