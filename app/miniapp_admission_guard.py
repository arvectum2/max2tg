"""Explicit, independently retained admission guard for managed admission.

No automatic provisioning or recovery. The caller must retain
this directory outside registry/restore volumes and exclude unguarded writers.
"""
from contextlib import contextmanager
from collections import deque
from threading import Condition
import hashlib
import json
import os
import errno
import re
import secrets
import time
import random
from pathlib import Path

from app.miniapp_admission import MiniAppAdmission,clock_record,valid_wall,verify_current_schema,guard_binding
from app.miniapp_backup_fence import assert_admission_quiescent
from app.recovery_manifest import _file,_private_dir,_publish
from app.runtime_lock import RuntimeLock


GUARD_WAIT_SECONDS=.25
_LOCAL_WAITERS={}
_LOCAL_CONDITION=Condition()


@contextmanager
def _local_turn(path,deadline):
    """FIFO among waiting threads for this path; flock remains authority.
    A single acquisition budget includes both queues. Never retry effects.
    """
    ticket=object()
    with _LOCAL_CONDITION:
        queue=_LOCAL_WAITERS.setdefault(path,deque())
        queue.append(ticket)
    try:
        with _LOCAL_CONDITION:
            while True:
                remaining=deadline-time.monotonic()
                if remaining<=0:
                    raise BlockingIOError(errno.EWOULDBLOCK,'Admission guard busy')
                if queue[0] is ticket:break
                _LOCAL_CONDITION.wait(remaining)
        yield
    finally:
        with _LOCAL_CONDITION:
            queue.remove(ticket)
            if not queue:del _LOCAL_WAITERS[path]
            _LOCAL_CONDITION.notify_all()



class AdmissionGuard:
    def __init__(self,folder,registry):
        self.root=_private_dir(folder)
        self.registry=_private_dir(registry)
        if (self.root==self.registry or self.root.is_relative_to(self.registry)
                or self.registry.is_relative_to(self.root)):
            raise PermissionError('Independent admission guard required')
        self.path=self.root/'admission-guard.json'
        self.intent=self.root/'admission-guard.intent'

    @contextmanager
    def locked(self,*,wait=False,deadline=None):
        # Offline and window checks remain fail-fast. Ordinary admissions
        # queue within this process, then compete for the authoritative flock.
        path=self.root/'admission-guard.lock'
        if not wait:
            lock=RuntimeLock(path)
            try:yield
            finally:lock.close()
            return
        ceiling=time.monotonic()+GUARD_WAIT_SECONDS
        deadline=ceiling if deadline is None else min(deadline,ceiling)
        with _local_turn(path,deadline):
            while True:
                if time.monotonic()>=deadline:
                    raise BlockingIOError(errno.EWOULDBLOCK,'Admission guard busy')
                try:
                    lock=RuntimeLock(path)
                    break
                except BlockingIOError:
                    remaining=deadline-time.monotonic()
                    if remaining<=0:raise
                    time.sleep(min(remaining,random.uniform(.001,.004)))
            try:
                if time.monotonic()>=deadline:
                    raise BlockingIOError(errno.EWOULDBLOCK,'Admission guard busy')
                yield
            finally:lock.close()

    def _load(self):
        try:
            path=_file(self.root,'admission-guard.json')
            if path.stat().st_size>4096:raise ValueError()
            record=json.loads(path.read_text())
        except (OSError,ValueError,UnicodeError):
            raise PermissionError('Admission guard unavailable') from None
        if (type(record) is not dict
                or set(record)!={'version','registry','dirty','observed','proof_after','binding','state_digest'}
                or type(record['version']) is not int or record['version']!=3
                or record['registry']!=str(self.registry)
                or not isinstance(record['binding'],str) or not re.fullmatch('[0-9a-f]{64}',record['binding'])
                or not isinstance(record['state_digest'],str) or not re.fullmatch('[0-9a-f]{64}',record['state_digest'])
                or type(record['dirty']) is not bool
                or not valid_wall(record['observed'])
                or type(record['proof_after']) is not int
                or not 0<=record['proof_after']<=record['observed']):
            raise PermissionError('Invalid admission guard')
        return record

    def _has_intent(self):
        try:self.intent.lstat()
        except FileNotFoundError:return False
        return True

    def _begin_intent(self):
        if self._has_intent():
            raise PermissionError('Unsettled admission guard publication')
        _publish(self.intent,{'version':1,'pending':True})

    def _begin_operation(self,record):
        """Publish both pre-effect barriers with one directory sync.

        The intent is a presence-only marker (its contents confer no
        authority). Create exclusively and sync the file before replacing
        the dirty record. The latter's directory sync persists both names.
        No clock read or SQL effect may occur until that sync succeeds.
        A partial failure leaves the marker and/or dirty state blocking.
        """
        fd=os.open(self.intent,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
        try:os.fsync(fd)
        finally:os.close(fd)
        _publish(self.path,{**record,'dirty':True})

    def _publish_clean(self,record):
        """A clean record is not sufficient while durable intent exists.

        The record and database are already settled before intent removal.
        Failure to fsync removal does not permit reuse of stale authority:
        either the durable intent survives (deny), or the already durable
        clean record survives (exact continuity check required).
        """
        if not self._has_intent():
            raise PermissionError('Missing admission publication intent')
        _publish(self.path,record)
        self.intent.unlink()
        fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(fd)
        finally:os.close(fd)

    def _database_record(self,db):
        # Require exact already-provisioned window schema. Never recreate
        # missing authority tables or window activation fence here.
        if db.in_transaction:
            raise PermissionError('Unsettled admission transaction')
        rows=db.execute('PRAGMA database_list').fetchall()
        main=[Path(row[2]).resolve() for row in rows if row[1]=='main' and row[2]]
        if main!=[self.registry/'capsules.sqlite3']:
            raise PermissionError('Admission guard registry mismatch')
        verify_current_schema(db)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='miniapp_window_claims'").fetchone():
            raise PermissionError('Required admission window schema missing')
        return clock_record(db)

    @staticmethod
    def _state_digest(db):
        """Hash exact authority rows, including same-wall-time mutations.

        Stable row order and typed JSON; no plaintext secrets or row values
        emitted. Caller holds the guard and excludes unguarded writers.
        """
        digest=hashlib.sha256(b'miniapp-authority-state-v1\n')
        for table,key in (('miniapp_grants','token_hash'),
                          ('miniapp_requests','grant_hash'),
                          ('miniapp_used_proofs','proof'),
                          ('miniapp_window_claims','claim')):
            digest.update(table.encode()+b'\n')
            for row in db.execute(f'SELECT * FROM {table} ORDER BY {key}'):
                digest.update(json.dumps(list(row),ensure_ascii=True,
                    separators=(',',':'),allow_nan=False).encode()+b'\n')
        return digest.hexdigest()

    def provision(self,db,*,operator_approved,writers_stopped):
        """Separate explicit bootstrap; caller verifies complete history.
        Never use to replace a missing/dirty guard in an existing deployment.
        """
        if operator_approved is not True or writers_stopped is not True:
            raise PermissionError('Explicit stopped guard provisioning required')
        with self.locked():
            self._provision_locked(db)

    def _provision_locked(self,db):
        """Caller holds exclusive guard and stopped-cohort locks."""
        if self.path.exists() or self.path.is_symlink() or self._has_intent():
            raise PermissionError('Admission guard already exists')
        if guard_binding(db) is not None:
            raise PermissionError('Retained admission guard required; no reprovision')
        observed,cutoff=self._database_record(db)
        record=dict(version=3,registry=str(self.registry),dirty=True,
                    observed=observed,proof_after=cutoff,binding=secrets.token_hex(32),
                    state_digest=self._state_digest(db))
        _publish(self.path,record)
        self._begin_intent()
        db.execute('BEGIN IMMEDIATE')
        try:
            if guard_binding(db) is not None:
                raise PermissionError('Retained admission guard required')
            db.execute('CREATE TABLE admission_guard_binding(singleton INTEGER PRIMARY KEY CHECK(singleton=1), binding TEXT NOT NULL)')
            db.execute('INSERT INTO admission_guard_binding VALUES(1,?)',(record['binding'],))
            db.execute('COMMIT')
        except BaseException:
            if db.in_transaction:db.execute('ROLLBACK')
            raise
        if (guard_binding(db)!=record['binding'] or self._database_record(db)!=(observed,cutoff)
                or self._state_digest(db)!=record['state_digest']):
            raise PermissionError('Admission guard provisioning mismatch')
        self._publish_clean({**record,'dirty':False})

    def _check(self,db):
        record=self._load()
        if record['dirty'] or self._has_intent():
            raise PermissionError('Admission guard requires reconciliation')
        if (guard_binding(db)!=record['binding'] or self._database_record(db)!=(record['observed'],record['proof_after'])
                or self._state_digest(db)!=record['state_digest']):
            raise PermissionError('Admission guard continuity mismatch')
        return record

    def check_snapshot(self,db,record):
        """Validate copied standalone DB against the retained source state.
        Trusted caller holds guard lock and already checked source path.
        """
        verify_current_schema(db)
        if (guard_binding(db)!=record['binding']
                or clock_record(db)!=(record['observed'],record['proof_after'])
                or self._state_digest(db)!=record['state_digest']):
            raise PermissionError('Copied admission state differs from guard')

    def assert_quiescent(self,db):
        """Guarded checkpoint precondition; does not replace anchor hashes."""
        with self.locked():
            self._check(db)
            assert_admission_quiescent(db)

    @contextmanager
    def operation(self,db,*,wait=True,deadline=None,admit=None):
        """Durable write-ahead quarantine, held across the SQLite transaction."""
        with self.locked(wait=wait,deadline=deadline):
            record=self._check(db)
            if admit is not None:admit()
            # If this fsync/replace fails, do not sample time or execute SQL.
            self._begin_operation(record)
            highest=record['observed']
            def observe(value):
                nonlocal highest
                if valid_wall(value):highest=max(highest,value)
            try:
                yield observe
            except PermissionError:
                # Ordinary policy rejection can clear intent only if the
                # database positively confirms all observed time survived.
                self._finish(db,record,highest)
                raise
            except BaseException:
                # Unexpected error: leave dirty even if SQLite rolled back.
                raise
            else:
                self._finish(db,record,highest)

    @contextmanager
    def retirement(self,db):
        """Exact restrictive teardown; a dirty guard never becomes clean here.

        A bad guard must not obstruct the caller's physical window teardown.
        No new authorization can be obtained while the guard is invalid.
        """
        with self.locked():
            try:
                record=self._check(db)
            except (PermissionError,OSError,ValueError):
                # If a readable clean guard mismatches the DB, burn it before
                # restrictive teardown. Never silently reconcile a mismatch.
                try:bad=self._load()
                except (PermissionError,OSError,ValueError):bad=None
                if bad is not None and not bad['dirty']:
                    _publish(self.path,{**bad,'dirty':True})
                yield
                return
            _publish(self.path,{**record,'dirty':True})
            self._begin_intent()
            yield
            self._finish(db,record,record['observed'])

    def _finish(self,db,record,highest):
        observed,cutoff=self._database_record(db)
        if observed!=highest or cutoff!=record['proof_after'] or guard_binding(db)!=record['binding']:
            raise PermissionError('Admission guard continuity mismatch')
        self._publish_clean({**record,'observed':observed,'dirty':False,
                            'state_digest':self._state_digest(db)})


class GuardedMiniAppAdmission(MiniAppAdmission):
    """Managed adapter; refuses missing guard and never creates schema."""
    def __init__(self,plane,guard,*,clock=time.time):
        if type(guard) is not AdmissionGuard:
            raise PermissionError('Explicit admission guard required')
        self.plane=plane;self.db=plane.db;self.clock=clock;self.guard=guard
        with guard.locked():
            guard._check(self.db)
            st=_file(guard.registry,'capsules.sqlite3').stat()
            self._round_identity=(st.st_dev,st.st_ino)

    def issue(self,actor,owner,sid):
        self.plane.capsules._check_id(owner);self.plane.capsules._check_id(sid)
        from app.miniapp_issue_round import issue_round
        def call(record):
            original=self.clock
            def clock():
                value=original();record(value);return value
            self.clock=clock
            try:
                with super(GuardedMiniAppAdmission,self)._transaction() as observe:
                    return self._issue_inside(actor,owner,sid,observe)
            finally:self.clock=original
        return issue_round(self,(owner,sid),call,GUARD_WAIT_SECONDS)

    def _uses_guard(self):
        return True

    @contextmanager
    def _transaction(self,*,wait=True):
        # Guard all clock reads of the inherited transaction, including reads
        # before the operation savepoint and during window reservation checks.
        with self.guard.operation(self.db,wait=wait) as record:
            original=self.clock
            def clock():
                value=original();record(value);return value
            self.clock=clock
            try:
                with super()._transaction() as observe:yield observe
            finally:self.clock=original
