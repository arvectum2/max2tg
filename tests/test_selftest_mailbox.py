import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.selftest_mailbox import SelftestMailbox
from acceptance import selftest_executor as executor
from acceptance import competitive_selftest as runner


@pytest.fixture
def mailbox(tmp_path):
    folder=tmp_path/"mailbox"
    folder.mkdir(mode=0o700)
    now=[1000.]
    return SelftestMailbox(folder,101,clock=lambda:now[0]),now


def test_operator_admission_and_cooldown(mailbox):
    box,now=mailbox
    for actor in (True,202,0,"101"):
        with pytest.raises(PermissionError):box.request(actor)
        with pytest.raises(PermissionError):box.status(actor)
    assert box.request(101)=="PENDING"
    assert box.request(101)=="PENDING"
    nonce=box.claim()
    assert nonce and box.claim() is None
    assert box.status(101)=="RUNNING"
    now[0]+=10000
    assert box.request(101)=="RUNNING"
    with pytest.raises(PermissionError):box.finish("foreign","PASS",1,1)
    box.finish(nonce,"PASS",1,1)
    assert box.status(101)=="PASS: 1/1"
    assert box.request(101)=="PENDING"


def test_expiry_and_concurrent_claim(mailbox):
    box,now=mailbox
    assert box.request(101)=="PENDING"
    now[0]+=121
    assert box.status(101)=="EXPIRED"
    assert box.claim() is None
    now[0]+=180
    assert box.request(101)=="PENDING"
    with ThreadPoolExecutor(2) as pool:
        values=list(pool.map(lambda _:box.claim(),range(2)))
    assert sum(v is not None for v in values)==1


def test_executor_fixed_receipt(mailbox,monkeypatch):
    box,_=mailbox
    assert executor.execute_once(box)=="IDLE"
    box.request(101)
    monkeypatch.setattr(executor,"run_synthetic",lambda *,nonce: valid_report(nonce))
    assert executor.execute_once(box)=="PASS"
    assert box.status(101)==f"PASS: {len(runner.CASES)}/{len(runner.CASES)}"
    assert executor.execute_once(box)=="IDLE"


def test_unsafe_path_and_receipt(mailbox,tmp_path):
    box,_=mailbox
    unsafe=tmp_path/"open";unsafe.mkdir(mode=0o755);unsafe.chmod(0o755)
    with pytest.raises(PermissionError):SelftestMailbox(unsafe,101)
    box.request(101);nonce=box.claim()
    with pytest.raises(ValueError):box.finish(nonce,"PASS",1,2)
    assert box.status(101)=="RUNNING"


def valid_report(nonce):
    return {"nonce":nonce,"revision":runner.source_fingerprint(),"mode":"synthetic",
            "sandbox_verified":True,"teardown":True,
            "results":[{"case":case,"status":"PASS","tests":1,"failures":0,"errors":0,"skipped":0}
                       for case in runner.CASES]}


@pytest.mark.parametrize("fault",["zero","missing","failure","error","skip","bool","negative","huge",
    "duplicate","order","nonce","revision","teardown","extra","reason","not_dict"])
def test_executor_rejects_invalid_receipts(mailbox,monkeypatch,fault):
    box,_=mailbox;box.request(101)
    def run(*,nonce):
        report=valid_report(nonce)
        row=report["results"][0]
        if fault=="zero":row["tests"]=0
        elif fault=="missing":row.pop("errors")
        elif fault=="failure":row["failures"]=1
        elif fault=="error":row["errors"]=1
        elif fault=="skip":row["skipped"]=1
        elif fault=="bool":row["tests"]=True
        elif fault=="negative":row["tests"]=-1
        elif fault=="huge":row["tests"]=10001
        elif fault=="duplicate":report["results"][1]=dict(row)
        elif fault=="order":report["results"].reverse()
        elif fault=="nonce":report["nonce"]="0"*32
        elif fault=="revision":report["revision"]="0"*64
        elif fault=="teardown":report["teardown"]=False
        elif fault=="extra":row["detail"]="fixture_private"
        elif fault=="reason":report["results"][0]={"case":row["case"],"status":"FAIL","reason":[]}
        else:return []
        return report
    monkeypatch.setattr(executor,"run_synthetic",run)
    assert executor.execute_once(box)=="FAIL"
    assert box.status(101)=="FAIL: 0/0"
    receipt=(box.path.parent/"last-selftest-receipt.json").read_text()
    assert "fixture_private" not in receipt
    assert json.loads(receipt)["report"]["reason"]=="invalid_or_unverified_receipt"
    assert executor.execute_once(box)=="IDLE"


def test_executor_retains_bounded_per_case_receipt(mailbox,monkeypatch):
    box,now=mailbox
    box.request(101)
    monkeypatch.setattr(executor,"run_synthetic",lambda *,nonce:valid_report(nonce))
    assert executor.execute_once(box)=="PASS"
    path=box.path.parent/"last-selftest-receipt.json"
    first=json.loads(path.read_text())
    assert first["total"]==len(runner.CASES)
    assert [r["case"] for r in first["report"]["results"]]==list(runner.CASES)
    assert path.stat().st_mode&0o777==0o600
    now[0]+=301;box.request(101)
    assert executor.execute_once(box)=="PASS"
    second=json.loads(path.read_text())
    assert first["report"]["nonce"]!=second["report"]["nonce"]
    assert first["report"]["revision"]==second["report"]["revision"]
    assert list(box.path.parent.glob("*receipt*"))==[path]


def test_executor_interruption_never_replays(mailbox,monkeypatch):
    box,now=mailbox;box.request(101)
    def interrupted(*,nonce):raise RuntimeError("interrupted")
    monkeypatch.setattr(executor,"run_synthetic",interrupted)
    with pytest.raises(RuntimeError):executor.execute_once(box)
    now[0]+=10000
    assert box.request(101)=="RUNNING"
    assert executor.execute_once(box)=="IDLE"
