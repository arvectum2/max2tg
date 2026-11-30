"""Root on disposable hosted CI only. Kill one owned namespace init via pidfd.

No production process discovery, process-group kill, browser credentials or
automatic retirement certification. Kernel PID-namespace exit kills descendants.
"""
import os
from pathlib import Path
import pwd
import select
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time

from app.browser_deadline import BrowserDeadline


def children(pid):
    return [int(x) for x in Path(f'/proc/{pid}/task/{pid}/children').read_text().split()]


def inventory(root):
    result=set();pending=[root]
    while pending:
        pid=pending.pop()
        if pid in result:continue
        result.add(pid)
        # Chrome creates children from multiple threads.
        try:tasks=list(Path(f'/proc/{pid}/task').iterdir())
        except FileNotFoundError:continue
        for task in tasks:
            try:pending.extend(int(x) for x in (task/'children').read_text().split())
            except FileNotFoundError:pass
    return result


def exited(fd):
    poll=select.poll();poll.register(fd,select.POLLIN)
    return bool(poll.poll(0))


def assert_fenced(root):
    db=sqlite3.connect((root/'registry'/'capsules.sqlite3').as_uri()+'?mode=rw',uri=True,isolation_level=None)
    try:
        row=db.execute("SELECT sid,state FROM miniapp_window_claims").fetchall()
        assert len(row)==1 and row[0][1]=='RESERVED'
        sid=row[0][0]
        assert db.execute("SELECT desired_active FROM capsules WHERE session_id=?",(sid,)).fetchone()==(0,)
        db.execute('BEGIN IMMEDIATE')
        try:
            try:db.execute("UPDATE capsules SET desired_active=1 WHERE session_id=?",(sid,))
            except sqlite3.IntegrityError as exc:assert 'retirement required' in str(exc)
            else:raise AssertionError('Crash reservation failed to fence activation')
        finally:db.execute('ROLLBACK')
    finally:db.close()


def main():
    assert sys.platform=='linux' and os.getuid()==0
    username,node,script,chrome,*mode=sys.argv[1:]
    assert mode in ([],["--deadline"])
    timed=bool(mode)
    user=pwd.getpwnam(username);assert user.pw_uid!=0
    assert all(Path(p).is_absolute() for p in (node,script,chrome))
    with tempfile.TemporaryDirectory(prefix='m2tg-crash-') as folder:
        root=Path(folder);os.chown(root,user.pw_uid,user.pw_gid)
        for name in ('home','tmp'):
            p=root/name;p.mkdir(mode=0o700);os.chown(p,user.pw_uid,user.pw_gid)
        launcher=None;init_fd=None;fds=[];guard=None
        hard_deadline=time.monotonic()+35
        try:
            launcher=subprocess.Popen(['unshare','--net','--pid','--fork','--mount-proc','--kill-child=SIGKILL',
                '/bin/bash','-c','set -eu; ip link set lo up; exec setpriv --reuid "$1" --regid "$2" --init-groups env -i PATH=/usr/bin:/bin HOME="$3/home" TMPDIR="$3/tmp" DBUS_SESSION_BUS_ADDRESS="unix:path=$3/no-session-bus" DBUS_SYSTEM_BUS_ADDRESS="unix:path=$3/no-system-bus" /usr/bin/python3 -B -m tests.browser_crash_fixture "$3" "$4" "$5" "$6"',
                'bash',str(user.pw_uid),str(user.pw_gid),folder,node,script,chrome])
            deadline=min(time.monotonic()+60,hard_deadline-2) if timed else time.monotonic()+60
            while not (root/'ready').exists():
                assert launcher.poll() is None and time.monotonic()<deadline
                time.sleep(.1)
            assert (root/'ready').read_text()=='READY\n'
            owned=children(launcher.pid);assert len(owned)==1
            init=owned[0]
            init_fd=os.pidfd_open(init)
            assert os.readlink(f'/proc/{init}/ns/pid')!=os.readlink('/proc/self/ns/pid')
            info=Path(f'/proc/{init}/status').read_text()
            nspid=next(line.split()[1:] for line in info.splitlines() if line.startswith('NSpid:'))
            assert int(nspid[0])==init and int(nspid[-1])==1
            assert children(launcher.pid)==[init] and not exited(init_fd)
            members=inventory(init)-{init}
            assert len(members)>=4
            for pid in sorted(members):
                try:fd=os.pidfd_open(pid)
                except ProcessLookupError:continue
                fds.append(fd)
            assert len(fds)>=4
            assert_fenced(root)
            live=sum(not exited(fd) for fd in fds);assert live>=4
            # Only namespace init gets a signal. Kernel owns descendant exit.
            if timed:
                guard=BrowserDeadline(init_fd,deadline=hard_deadline)
                signal.pidfd_send_signal(init_fd,signal.SIGSTOP)
                stop_limit=time.monotonic()+1
                while time.monotonic()<stop_limit:
                    state=next(line for line in Path(f'/proc/{init}/status').read_text().splitlines() if line.startswith('State:'))
                    if state.split()[1]=='T':break
                    time.sleep(.02)
                else:raise AssertionError('Controller did not stall')
                assert not exited(init_fd)
                assert any(not exited(fd) for fd in fds)
                assert time.monotonic()<hard_deadline
                outcome=guard.wait()
                assert outcome=={'state':'EXITED','reason':'DEADLINE'}
                lag=time.monotonic()-hard_deadline
                assert 0<=lag<3.5
                print('BROWSER HARD DEADLINE PASS',f'expiry_to_exit_s={lag:.3f}',flush=True)
            else:signal.pidfd_send_signal(init_fd,signal.SIGKILL)
            assert launcher.wait(timeout=15)!=0
            deadline=time.monotonic()+5
            while not all(exited(fd) for fd in [init_fd,*fds]) and time.monotonic()<deadline:time.sleep(.05)
            assert all(exited(fd) for fd in [init_fd,*fds])
            assert_fenced(root)
            print('BROWSER DEADLINE CONTAINMENT PASS' if timed else 'BROWSER CRASH CONTAINMENT PASS',f'live_descendants={live}',
                  f'pidfds_exited={len(fds)}','reservation=RESERVED activation=BLOCKED',flush=True)
        finally:
            if (root/'browser.log').exists():print((root/'browser.log').read_text()[-10000:],end='',flush=True)
            if launcher is not None and launcher.poll() is None:
                launcher.kill();launcher.wait(timeout=10)
            if guard is not None:guard.close()
            for fd in fds:os.close(fd)
            if init_fd is not None:os.close(init_fd)


if __name__=='__main__':main()
