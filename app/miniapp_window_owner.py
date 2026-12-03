"""Local operator reservation for a future isolated authorization window.

Not browser launch authority. A crashed owner cannot adopt or release its
reservation automatically. Trusted callers must independently prove worker
exclusion and complete browser cohort retirement.
"""
from dataclasses import dataclass
from app.miniapp_admission import verify_current_schema
import math
import re
import secrets
import time
import sqlite3

HASH=re.compile(r'[0-9a-f]{64}')


WINDOW_DDL="""
        CREATE TABLE IF NOT EXISTS miniapp_window_claims(
            claim TEXT PRIMARY KEY,
            sid TEXT NOT NULL REFERENCES capsules(session_id),
            owner TEXT NOT NULL REFERENCES accounts(user_id),
            actor TEXT NOT NULL,
            grant_hash TEXT NOT NULL UNIQUE,
            state TEXT NOT NULL CHECK(state IN ('RESERVED','STOPPING','RETIRED')),
            created REAL NOT NULL
        );
        CREATE UNIQUE INDEX IF NOT EXISTS miniapp_window_exclusive
          ON miniapp_window_claims(sid) WHERE state!='RETIRED';
        CREATE TRIGGER IF NOT EXISTS miniapp_window_blocks_activation
          BEFORE UPDATE OF desired_active ON capsules
          WHEN NEW.desired_active=1 AND EXISTS(
              SELECT 1 FROM miniapp_window_claims
              WHERE sid=NEW.session_id AND state!='RETIRED')
          BEGIN
            SELECT RAISE(ABORT,'Authorization window retirement required');
          END;
        """

def create_window_schema_in_transaction(db):
    """Install the exact window fence without executescript implicit commit."""
    if not db.in_transaction:raise PermissionError('Explicit schema transaction required')
    statement=''
    for line in WINDOW_DDL.splitlines(True):
        statement+=line
        if sqlite3.complete_statement(statement):
            db.execute(statement)
            statement=''
    if statement.strip():raise PermissionError('Incomplete window schema')


@dataclass(frozen=True)
class Reservation:
    claim:str
    sid:str
    owner:str
    actor:int
    grant_hash:str
    deadline:float


class WindowOwner:
    def __init__(self,admission,*,verify_stopped,clock=time.monotonic):
        if not callable(verify_stopped):raise ValueError('Worker exclusion proof required')
        self.admission=admission;self.db=admission.db
        self.verify_stopped=verify_stopped;self.clock=clock
        self.reservation=None;self.used=False;self.invalidated=False;self.last_mono=None
        # Serialize schema verification and installation with other registry writers.
        # executescript implicitly commits and can expose incomplete window fences.
        self.db.execute('BEGIN IMMEDIATE')
        try:
            verify_current_schema(self.db)
            create_window_schema_in_transaction(self.db)
            verify_current_schema(self.db)
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def _waiting(self,key,now):
        row=self.db.execute("""SELECT g.actor,g.owner,g.sid,g.consumed,
                       r.expires,r.state FROM miniapp_requests r
                       JOIN miniapp_grants g ON g.token_hash=r.grant_hash
                       WHERE r.grant_hash=?""",(key,)).fetchone()
        if row is None or row['consumed'] is None or row['state']!='WAITING':
            raise PermissionError('Request unavailable')
        if not math.isfinite(now) or not 0<row['expires']-now<=120:
            raise PermissionError('Request expired')
        self.admission._eligible(int(row['actor']),row['owner'],row['sid'])
        return row

    def reserve(self,grant_hash,*,actor,owner,sid,operator_approved):
        if self.used or operator_approved is not True:
            raise PermissionError('One local operator reservation required')
        self.used=True
        if not isinstance(grant_hash,str) or not HASH.fullmatch(grant_hash):
            raise PermissionError('Invalid request identity')
        if type(actor) is not int or actor<=0:
            raise PermissionError('Invalid actor')
        self.admission.plane.capsules._check_id(owner)
        self.admission.plane.capsules._check_id(sid)
        with self.admission._transaction() as observe:
            row=self._waiting(grant_hash,observe())
            if (row['actor'],row['owner'],row['sid'])!=(str(actor),owner,sid):
                raise PermissionError('Request identity mismatch')
            if self.db.execute("SELECT 1 FROM miniapp_window_claims WHERE grant_hash=? OR (sid=? AND state!='RETIRED')",(grant_hash,sid)).fetchone():
                raise PermissionError('Window already reserved or used')
            if self.verify_stopped(sid) is not True:
                raise PermissionError('Worker exclusion unverified')
            now=observe();row=self._waiting(grant_hash,now)
            if (row['actor'],row['owner'],row['sid'])!=(str(actor),owner,sid):
                raise PermissionError('Request identity changed')
            remaining=row['expires']-now
            start=self.clock()
            if type(start) not in (float,int) or not 0<=start<1e15 or not 0<remaining<=120:
                raise PermissionError('Request expired')
            reservation=Reservation(secrets.token_hex(24),sid,owner,actor,grant_hash,start+remaining)
            self.db.execute("INSERT INTO miniapp_window_claims VALUES(?,?,?,?,?,'RESERVED',?)",
                (reservation.claim,sid,owner,str(actor),grant_hash,now))
        self.reservation=reservation;self.last_mono=start
        return {'state':'RESERVED','browser_launch_authorized':False}

    def _record(self):
        r=self.reservation
        if r is None:raise PermissionError('No local reservation')
        row=self.db.execute('SELECT * FROM miniapp_window_claims WHERE claim=?',(r.claim,)).fetchone()
        if row is None or (row['sid'],row['owner'],row['actor'],row['grant_hash'])!=(r.sid,r.owner,str(r.actor),r.grant_hash):
            raise PermissionError('Reservation mismatch')
        return row

    def _monotonic_valid(self,deadline):
        now=self.clock()
        if (type(now) not in (float,int) or self.last_mono is None
                or not self.last_mono<=now<deadline):
            return False
        self.last_mono=now
        return True

    def valid(self):
        """One invalid observation is terminal; retirement remains possible."""
        if self.invalidated:return False
        try:
            r=self.reservation
            if r is None:return False
            with self.admission._transaction(wait=False) as observe:
                now=observe()
                if self._record()['state']!='RESERVED' or not self._monotonic_valid(r.deadline):
                    raise PermissionError('Reservation invalid')
                row=self._waiting(r.grant_hash,now)
                if (row['sid'],row['owner'],row['actor'])!=(r.sid,r.owner,str(r.actor)) or self.verify_stopped(r.sid) is not True:
                    raise PermissionError('Reservation invalid')
                row=self._waiting(r.grant_hash,observe())
                if not (self._record()['state']=='RESERVED' and
                    (row['sid'],row['owner'],row['actor'])==(r.sid,r.owner,str(r.actor)) and
                    self._monotonic_valid(r.deadline)):
                    raise PermissionError('Reservation invalid')
            return True
        except (PermissionError,KeyError,ValueError):
            self.invalidated=True
            return False
        except BaseException:
            self.invalidated=True
            raise

    def retire(self,*,retire_and_verify):
        """Persist intent before exact teardown; failed proof blocks reuse."""
        guard=getattr(self.admission,'guard',None)
        if guard is None:return self._retire(retire_and_verify=retire_and_verify)
        with guard.retirement(self.db):
            return self._retire(retire_and_verify=retire_and_verify)

    def _retire(self,*,retire_and_verify):
        r=self.reservation
        if r is None or not callable(retire_and_verify):
            raise PermissionError('Exact retirement required')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if self._record()['state']!='RESERVED':
                raise PermissionError('Reservation not reusable')
            self.db.execute("UPDATE miniapp_window_claims SET state='STOPPING' WHERE claim=?",(r.claim,))
            self.db.execute('COMMIT')
        except BaseException:self.db.execute('ROLLBACK');raise
        if retire_and_verify(r) is not True:
            raise PermissionError('Window retirement unverified')
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if self._record()['state']!='STOPPING':
                raise PermissionError('Reservation state changed')
            self.db.execute("UPDATE miniapp_window_claims SET state='RETIRED' WHERE claim=?",(r.claim,))
            self.db.execute("UPDATE miniapp_requests SET state='CANCELLED' WHERE grant_hash=?",(r.grant_hash,))
            self.db.execute('COMMIT')
            return {'state':'RETIRED','browser_launch_authorized':False}
        except BaseException:self.db.execute('ROLLBACK');raise
