import json
import sys

from acceptance import competitive_selftest as runner


def test_refuses_any_live_or_extra_argument(monkeypatch):
    for args in ([], ["--live"], ["--synthetic", "arbitrary"]):
        monkeypatch.setattr(sys, "argv", ["runner", *args])
        assert runner.main() == 2


def test_direct_cli_cannot_bypass_mailbox(monkeypatch,capsys):
    monkeypatch.setattr(sys,"argv",["runner","--synthetic"])
    def forbidden(*args,**kwargs):
        raise AssertionError("Direct CLI invoked the test engine")
    monkeypatch.setattr(runner,"run_synthetic",forbidden)
    for _ in range(2):
        assert runner.main()==2
        assert json.loads(capsys.readouterr().out)=={"status":"DENIED","reason":"mailbox_required"}


def test_fail_closed_without_sandbox(monkeypatch):
    monkeypatch.setattr(sys,"platform","linux")
    report=runner.run_synthetic()
    assert report["status"]=="UNSUPPORTED"
    assert runner.validated_summary(report,report["nonce"],runner.source_fingerprint())==("UNSUPPORTED",0,0)


def test_unverified_sandbox_skips_and_cleans(monkeypatch,tmp_path):
    if sys.platform != "darwin":
        return
    scratch=tmp_path/"fixture"
    scratch.mkdir()
    monkeypatch.setattr(runner.tempfile,"mkdtemp",lambda **kw:str(scratch))
    monkeypatch.setattr(runner,"sandbox_verified",lambda _:False)
    def forbidden(*args):
        raise AssertionError("Unverified sandbox executed case")
    monkeypatch.setattr(runner,"run_case",forbidden)
    report=runner.run_synthetic()
    assert not report["sandbox_verified"]
    assert report["teardown"] and not scratch.exists()
    assert all(case["status"]=="SKIP" for case in report["results"])
    assert runner.validated_summary(report,report["nonce"],runner.source_fingerprint()) is None


def test_case_timeout_kills_process_group_and_waits(monkeypatch,tmp_path):
    import subprocess
    from unittest.mock import MagicMock
    process=MagicMock();process.pid=12345
    process.wait.side_effect=[subprocess.TimeoutExpired("fixture",runner.LIMIT),-9]
    monkeypatch.setattr(runner.subprocess,"Popen",lambda *a,**kw:process)
    calls=[]
    monkeypatch.setattr(runner.os,"killpg",lambda pid,sig:calls.append((pid,sig)))
    result=runner.run_case("fixture",("tests/test_tg_handler.py",),tmp_path)
    assert result=={"case":"fixture","status":"FAIL","reason":"timeout"}
    assert process.wait.call_count==2
    assert calls==[(12345,runner.signal.SIGKILL)]*2


def test_report_rejects_total_over_bound_and_unverified_sandbox():
    nonce="a"*32;revision="b"*64
    report={"nonce":nonce,"revision":revision,"mode":"synthetic","sandbox_verified":True,
        "teardown":True,"results":[{"case":case,"status":"PASS","tests":2000,"failures":0,"errors":0,"skipped":0}
        for case in runner.CASES]}
    assert runner.validated_summary(report,nonce,revision) is None
    for row in report["results"]:row["tests"]=1
    assert runner.validated_summary(report,nonce,revision)==("PASS",7,7)
    report["sandbox_verified"]=False
    assert runner.validated_summary(report,nonce,revision) is None
