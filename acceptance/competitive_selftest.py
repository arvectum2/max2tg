"""Internal synthetic regression engine; no bot command or live mode.
Use the provisioned mailbox executor for supported operator invocation.
macOS only: fail closed without the OS network sandbox.
"""
import hashlib
import json
import re
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = {
    "text_and_reply": ("tests/test_tg_handler.py", "tests/test_outbox.py"),
    "edits_delete_reactions": ("tests/test_message_sync.py", "tests/test_tg_mutation_outbox.py"),
    "media_photo_document_video": ("tests/test_media_v12.py",),
    "voice": ("tests/test_voice_media.py",),
    "albums": ("tests/test_tg_albums.py",),
    "reconnect": ("tests/test_catch_up.py",),
    "unknown_delivery": ("tests/test_tg_outbox.py",),
}
LIMIT = 20

COUNTS = ("tests", "failures", "errors", "skipped")
REASONS = frozenset({"timeout", "missing_or_oversize_receipt", "invalid_receipt", "sandbox_not_verified"})


def source_fingerprint():
    """Content identity of Python source and test/config files, not a Git attestation."""
    paths = sorted(p for folder in ("app", "acceptance", "tests")
                   for p in (ROOT / folder).rglob("*.py"))
    paths += [ROOT / name for name in ("pytest.ini", "requirements.lock", "requirements-dev.lock")]
    digest = hashlib.sha256()
    for path in paths:
        if path.is_symlink() or not path.is_file():
            raise ValueError("Invalid source member")
        raw = path.read_bytes()
        digest.update(str(path.relative_to(ROOT)).encode() + b"\0")
        digest.update(hashlib.sha256(raw).digest())
    return digest.hexdigest()


def validated_summary(report, nonce, revision):
    """Validate the complete receipt; never infer PASS from labels alone."""
    invalid = None
    if (type(report) is not dict or type(nonce) is not str or not re.fullmatch(r"[0-9a-f]{32}", nonce)
            or type(revision) is not str or not re.fullmatch(r"[0-9a-f]{64}", revision)
            or report.get("nonce") != nonce or report.get("revision") != revision
            or report.get("mode") != "synthetic"):
        return invalid
    common = {"nonce", "revision", "mode"}
    if report.get("status") == "UNSUPPORTED":
        return ("UNSUPPORTED", 0, 0) if (set(report) == common | {"status", "reason"}
                and report["reason"] == "network_sandbox_required") else invalid
    if (set(report) != common | {"sandbox_verified", "results", "teardown"}
            or report["sandbox_verified"] is not True or report["teardown"] is not True
            or type(report["results"]) is not list or len(report["results"]) != len(CASES)):
        return invalid
    passed = total = 0
    states = []
    for case, row in zip(CASES, report["results"]):
        if type(row) is not dict or row.get("case") != case:
            return invalid
        state = row.get("status")
        if state not in ("PASS", "FAIL", "SKIP"):
            return invalid
        states.append(state)
        if set(row) == {"case", "status", "reason"}:
            if state != "FAIL" or type(row["reason"]) is not str or row["reason"] not in REASONS:
                return invalid
            continue
        if set(row) != {"case", "status", *COUNTS}:
            return invalid
        if any(type(row[k]) is not int or not 0 <= row[k] <= 10000 for k in COUNTS):
            return invalid
        n, f, e, skip = (row[k] for k in COUNTS)
        if f+e+skip > n or (state == "PASS" and (n == 0 or f or e or skip)):
            return invalid
        if state == "SKIP" and (n == 0 or not skip or f or e):
            return invalid
        total += n
        passed += n if state == "PASS" else 0
        if total > 10000:
            return invalid
    return ("FAIL" if "FAIL" in states else "SKIP" if "SKIP" in states else "PASS", passed, total)


def fixture_env(directory):
    return {"HOME": str(directory), "TMPDIR": str(directory),
           "PATH": "/opt/homebrew/bin:/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1",
           "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "LANG": "en_US.UTF-8"}
def sandbox_profile(directory):
    return '(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (literal "/dev/null"))(allow file-write* (subpath ' + json.dumps(str(directory)) + "))"


def sandbox_verified(directory):
    # Probe only loopback bind and a write outside the allowed subtree;
    # no connection, external endpoint, or actual user file is involved.
    guard = directory / "guard"
    guard.mkdir()
    allowed = directory / "allowed"
    allowed.mkdir()
    sentinel = guard / "sentinel"
    sentinel.write_text("unchanged")
    probe = (
        "import errno,pathlib,socket,sys;\n"
        "try:\n s=socket.socket();s.bind(('127.0.0.1',0))\n"
        "except OSError as e:\n assert e.errno in (errno.EPERM,errno.EACCES)\n"
        "else:\n sys.exit(1)\n"
        "try:\n pathlib.Path(sys.argv[1]).write_text('changed')\n"
        "except PermissionError: pass\n"
        "else: sys.exit(1)\n"
    )
    try:
        rc = subprocess.run(["/usr/bin/sandbox-exec", "-p", sandbox_profile(allowed),
                             sys.executable, "-c", probe, str(sentinel)],
                            check=False, env=fixture_env(allowed), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            timeout=5).returncode
        return rc == 0 and sentinel.read_text() == "unchanged"
    except (OSError, subprocess.TimeoutExpired):
        return False


def run_case(name, nodes, directory):
    xml = directory / (name + ".xml")
    argv = ["/usr/bin/sandbox-exec", "-p", sandbox_profile(directory), sys.executable, "-c",
            "import resource,sys; resource.setrlimit(resource.RLIMIT_FSIZE,(8388608,8388608)); import pytest; sys.exit(pytest.main(sys.argv[1:]))",
            "-p", "pytest_asyncio.plugin", "-p", "no:cacheprovider", "-q",
            "--log-file", str(directory / (name + ".log")),
            "--basetemp", str(directory / ("tmp-" + name)), "--junitxml", str(xml), *nodes]
    proc = subprocess.Popen(argv, cwd=ROOT, env=fixture_env(directory), stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    try:
        rc = proc.wait(timeout=LIMIT)
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()
        return {"case": name, "status": "FAIL", "reason": "timeout"}
    finally:
        # No descendants may survive the fixture, including after normal exit.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if not xml.is_file() or xml.stat().st_size > 4 * 1024 * 1024:
        return {"case": name, "status": "FAIL", "reason": "missing_or_oversize_receipt"}
    try:
        suites = ET.parse(xml).getroot().findall(".//testsuite")
        counts = {key: sum(int(s.get(key, "0")) for s in suites)
                  for key in ("tests", "failures", "errors", "skipped")}
    except (ET.ParseError, ValueError):
        return {"case": name, "status": "FAIL", "reason": "invalid_receipt"}
    status = "FAIL" if rc or not counts["tests"] or counts["errors"] or counts["failures"] else (
        "SKIP" if counts["skipped"] else "PASS")
    return {"case": name, "status": status, **counts}


def run_synthetic(*, nonce=None):
    nonce = secrets.token_hex(16) if nonce is None else nonce
    if type(nonce) is not str or not re.fullmatch(r"[0-9a-f]{32}",nonce):
        raise ValueError("Invalid run identity")
    revision = source_fingerprint()
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        return {"status": "UNSUPPORTED", "reason": "network_sandbox_required",
                "nonce":nonce,"revision":revision,"mode":"synthetic"}
    temp = Path(tempfile.mkdtemp(prefix="max2tg-selftest-")).resolve()
    try:
        verified = sandbox_verified(temp)
        if verified:
            results = [run_case(name, nodes, temp / "allowed") for name, nodes in CASES.items()]
        else:
            results = [{"case": name, "status": "SKIP", "reason": "sandbox_not_verified"}
                       for name in CASES]
    finally:
        shutil.rmtree(temp)
    return {"nonce": nonce, "revision": revision, "mode": "synthetic", "sandbox_verified": verified,
            "results": results, "teardown": not temp.exists() and source_fingerprint()==revision}


def main():
    # A direct CLI invocation would bypass the provisioned mailbox's
    # single-flight admission, cooldown and interruption fence.
    if sys.argv[1:] == ["--synthetic"]:
        print(json.dumps({"status":"DENIED","reason":"mailbox_required"}))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
