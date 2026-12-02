"""Explicit local operator entrypoint. No bot credentials or arbitrary command.
Run in separately provisioned trusted credential-free environment:
python -m acceptance.selftest_executor DIRECTORY OPERATOR_ID --once
"""
import json
import os
import sys
import tempfile

from acceptance.competitive_selftest import run_synthetic, source_fingerprint, validated_summary
from app.selftest_mailbox import SelftestMailbox


def _record_last(mailbox, receipt):
    # One bounded private receipt, no unbounded per-run file accumulation.
    path = mailbox.path.parent / "last-selftest-receipt.json"
    raw = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    if len(raw) > 16384:
        raise ValueError("Oversize selftest receipt")
    fd, name = tempfile.mkstemp(prefix=".selftest-receipt-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name,path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def execute_once(mailbox):
    nonce = mailbox.claim()
    if nonce is None:
        return "IDLE"
    # On crash or unhandled failure leave RUNNING; no automatic reexecution.
    revision = source_fingerprint()
    report = run_synthetic(nonce=nonce)
    summary = validated_summary(report,nonce,revision)
    if source_fingerprint()!=revision:
        summary = None
    if summary is None:
        state, passed, total = "FAIL", 0, 0
        # Never persist unvalidated report data.
        report = {"nonce":nonce,"revision":revision,"mode":"synthetic",
                  "status":"FAIL","reason":"invalid_or_unverified_receipt"}
    else:
        state, passed, total = summary
    _record_last(mailbox,{"report":report,"state":state,"passed":passed,"total":total})
    mailbox.finish(nonce,state,passed,total)
    return state


def main():
    if len(sys.argv)!=4 or sys.argv[3]!="--once":
        return 2
    mailbox=SelftestMailbox(sys.argv[1],int(sys.argv[2]))
    state=execute_once(mailbox)
    print(state)
    return 0 if state in ("IDLE","PASS") else 1


if __name__=="__main__":
    raise SystemExit(main())
