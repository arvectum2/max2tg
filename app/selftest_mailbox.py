"""Single-slot operator-only synthetic job handoff, no execution authority in gateway."""
import os
from pathlib import Path
import secrets
import sqlite3
import stat
import time

COOLDOWN = 300
PENDING_TTL = 120
TERMINAL = frozenset({"PASS", "FAIL", "SKIP", "UNSUPPORTED", "EXPIRED"})


class SelftestMailbox:
    def __init__(self, directory, operator, *, clock=time.time):
        if type(operator) is not int or not 0 < operator < 2**63:
            raise ValueError("Invalid operator")
        p = Path(directory).absolute()
        info = p.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Private mailbox directory required")
        self.path = p / "synthetic-selftest.sqlite3"
        self.operator = operator
        self.clock = clock
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
        except FileExistsError:
            pass
        else:
            os.close(fd)
        info = self.path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077 or info.st_nlink != 1:
            raise PermissionError("Unsafe mailbox file")
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS job(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                actor INTEGER NOT NULL, nonce TEXT NOT NULL, requested REAL NOT NULL,
                state TEXT NOT NULL CHECK(state IN('PENDING','RUNNING','PASS','FAIL','SKIP','UNSUPPORTED','EXPIRED')),
                detail TEXT NOT NULL)""")

    def connect(self):
        from contextlib import closing
        return closing(sqlite3.connect(self.path, timeout=.1, isolation_level=None))

    def _check(self, actor):
        if type(actor) is not int or actor != self.operator:
            raise PermissionError("Operator only")

    def request(self, actor):
        self._check(actor)
        now = self.clock()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT actor,requested,state FROM job WHERE singleton=1").fetchone()
            if row:
                if row[0] != actor:
                    raise PermissionError("Mailbox owner mismatch")
                if row[2] == "PENDING" and now-row[1] > PENDING_TTL:
                    db.execute("UPDATE job SET state='EXPIRED' WHERE singleton=1")
                if row[2] in ("PENDING","RUNNING") or not 0 <= now-row[1] or now-row[1] < COOLDOWN:
                    db.execute("COMMIT")
                    return self.status(actor)
            db.execute("INSERT OR REPLACE INTO job VALUES(1,?,?,?,'PENDING','')",
                       (actor,secrets.token_hex(16),now))
            db.execute("COMMIT")
        return "PENDING"

    def status(self, actor):
        self._check(actor)
        with self.connect() as db:
            row = db.execute("SELECT actor,requested,state,detail FROM job WHERE singleton=1").fetchone()
        if row is None:
            return "NONE"
        if row[0] != actor:
            raise PermissionError("Mailbox owner mismatch")
        if row[2] == "PENDING" and not 0 <= self.clock()-row[1] <= PENDING_TTL:
            return "EXPIRED"
        return row[2] + (": " + row[3] if row[3] else "")

    def claim(self):
        now = self.clock()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT actor,nonce,requested,state FROM job WHERE singleton=1").fetchone()
            if not row or row[0] != self.operator or row[3] != "PENDING":
                db.execute("COMMIT")
                return None
            if not 0 <= now-row[2] <= PENDING_TTL:
                db.execute("UPDATE job SET state='EXPIRED' WHERE singleton=1")
                db.execute("COMMIT")
                return None
            db.execute("UPDATE job SET state='RUNNING' WHERE singleton=1")
            db.execute("COMMIT")
            return row[1]

    def finish(self, nonce, state, passed, total):
        if (state not in TERMINAL - {"EXPIRED"} or type(passed) is not int or type(total) is not int
                or not 0 <= passed <= total <= 10000
                or state == "PASS" and not 0 < passed == total):
            raise ValueError("Invalid aggregate receipt")
        with self.connect() as db:
            changed = db.execute("UPDATE job SET state=?,detail=? WHERE singleton=1 AND actor=? AND nonce=? AND state='RUNNING'",
                                 (state,f"{passed}/{total}",self.operator,nonce)).rowcount
            if changed != 1:
                raise PermissionError("No matching running job")
