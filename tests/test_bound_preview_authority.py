"""Synthetic proof-bound display readback, no real account or image data."""
import hashlib
import json
from app.miniapp_window_owner import WindowOwner
from tests.bound_preview_authority import authorize
from tests.test_miniapp_admission import signed
import tests.bound_preview_authority as authority

pytest_plugins=("tests.test_miniapp_admission",)


def test_bound_preview_only_current_exact_reserved_request(store,monkeypatch):
    from tests.test_miniapp_admission import BOT
    monkeypatch.setattr(authority,'BOT',BOT)
    r,p,a,users=store
    # Oracle creates a new admission using real wall clock in normal operation.
    monkeypatch.setattr(authority,'MiniAppAdmission',lambda _:a)
    actor,owner,sid=users[0]
    token=a.issue(actor,owner,sid);key=hashlib.sha256(token.encode()).hexdigest()
    def body(token=token,proof=signed()):
        return json.dumps({'grant':token,'initData':proof}).encode()
    a.redeem(token,signed(),BOT)
    assert not authorize(r,key,body())
    w=WindowOwner(a,verify_stopped=lambda _:True)
    w.reserve(key,actor=actor,owner=owner,sid=sid,operator_approved=True)
    assert authorize(r,key,body())
    assert not authorize(r,key,body(proof=signed(222)))
    assert not authorize(r,key,body(proof=signed(query_id='other')))
    assert not authorize(r,key,body(token='a'*43))
    assert not authorize(r,key,b'{"grant":"x","grant":"y","initData":"z"}')
    other=a.issue(*users[1]);other_key=hashlib.sha256(other.encode()).hexdigest()
    a.redeem(other,signed(222),BOT)
    z=WindowOwner(a,verify_stopped=lambda _:True)
    z.reserve(other_key,actor=users[1][0],owner=users[1][1],sid=users[1][2],operator_approved=True)
    assert authorize(r,other_key,body(other,signed(222)))
    assert not authorize(r,key,body(other,signed(222)))
    a.request_state(token,signed(),BOT,cancel=True)
    assert not authorize(r,key,body())
    w.retire(retire_and_verify=lambda _:True)
    assert not authorize(r,key,body())
