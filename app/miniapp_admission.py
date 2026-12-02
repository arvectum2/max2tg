"""One-use, exact-owner Mini App admission. NOT permission to start a browser.

Trusted local provisioner issues a grant. The web boundary redeems it with
fresh Telegram-signed initData. No MAX credential input or session export.
"""
from contextlib import contextmanager
import sqlite3
import hashlib
import re
import secrets
import time
from app.miniapp_identity import validate_init_data,MAX_AGE

TTL=120
ADMISSION_TABLES=frozenset(('miniapp_grants','miniapp_requests','miniapp_used_proofs'))
CLOCK_TABLE='miniapp_clock_floor'
WINDOW_TABLE='miniapp_window_claims'
MAX_WALL=999999999879

def valid_wall(value):
    return type(value) in (float,int) and 0<value<=MAX_WALL

def clock_record(db):
    """Never recreate a missing clock row as an implicit migration."""
    try:
        rows=db.execute('SELECT singleton,observed,proof_after FROM miniapp_clock_floor LIMIT 2').fetchall()
    except sqlite3.Error:
        raise PermissionError('Admission clock schema unavailable') from None
    if (len(rows)!=1 or rows[0][0]!=1 or not valid_wall(rows[0][1])
            or type(rows[0][2]) is not int or not 0<=rows[0][2]<=rows[0][1]):
        raise PermissionError('Admission clock floor unavailable')
    return rows[0][1],rows[0][2]

def clock_floor(db):
    return clock_record(db)[0]

CLOCK_DDL="""CREATE TABLE miniapp_clock_floor(
          singleton INTEGER PRIMARY KEY CHECK(singleton=1),
          observed REAL NOT NULL CHECK(observed>0 AND observed<=999999999879),
          proof_after INTEGER NOT NULL CHECK(proof_after>=0 AND proof_after<=observed)
        )"""

CURRENT_SCHEMAS={
    '86b504dba981c9b96228f4e3a865743a14aa1800de2d5318e50fc17dc07c75bb',
    '931b8b95e7f051a0f66c6d5396e463683ebfea1173454c1857a7374a73450968',
}

def verify_current_schema(db,*,allow_empty=False,integrity=False):
    """Exact versioned admission definitions, including window fences."""
    try:
        rows=db.execute("SELECT name,type,sql FROM sqlite_master WHERE name GLOB 'miniapp_*' ORDER BY name").fetchall()
        if not rows and allow_empty:return False
        if any(not isinstance(row[2],str) for row in rows):
            raise PermissionError('Unrecognized Mini App recovery schema')
        digest=hashlib.sha256(repr([(n,t,' '.join(s.split())) for n,t,s in rows]).encode()).hexdigest()
        if digest not in CURRENT_SCHEMAS or db.execute(
                "SELECT 1 FROM sqlite_master WHERE tbl_name GLOB 'miniapp_*' AND type IN ('trigger','index') AND sql IS NOT NULL AND name NOT GLOB 'miniapp_*' LIMIT 1").fetchone():
            raise PermissionError('Unrecognized Mini App recovery schema')
        clock_floor(db)
        if integrity and (any(row[0]!='ok' for row in db.execute('PRAGMA quick_check'))
                or db.execute('PRAGMA foreign_key_check').fetchone() is not None):
            raise PermissionError('Mini App recovery schema integrity failure')
        return True
    except sqlite3.Error:
        raise PermissionError('Mini App recovery schema unverifiable') from None

def guard_binding(db):
    """Sticky registry marker; missing marker is not evidence of fresh history."""
    row=db.execute("SELECT type,sql FROM sqlite_master WHERE name='admission_guard_binding'").fetchone()
    if row is None:return None
    if tuple(row)!=('table','CREATE TABLE admission_guard_binding(singleton INTEGER PRIMARY KEY CHECK(singleton=1), binding TEXT NOT NULL)'):
        raise PermissionError('Invalid admission guard binding schema')
    rows=db.execute('SELECT singleton,binding FROM admission_guard_binding LIMIT 2').fetchall()
    if len(rows)!=1 or rows[0][0]!=1 or not isinstance(rows[0][1],str) or not re.fullmatch('[0-9a-f]{64}',rows[0][1]):
        raise PermissionError('Invalid admission guard binding')
    return rows[0][1]


TOKEN=re.compile(r'[A-Za-z0-9_-]{43}')


class MiniAppAdmission:
    def __init__(self,plane,*,clock=time.time):
        self.plane=plane;self.db=plane.db;self.clock=clock
        schema=CLOCK_DDL+";"+"""
        CREATE TABLE miniapp_grants(
          token_hash TEXT PRIMARY KEY,
          actor TEXT NOT NULL,
          owner TEXT NOT NULL REFERENCES accounts(user_id),
          sid TEXT NOT NULL REFERENCES capsules(session_id),
          expires REAL NOT NULL,
          consumed REAL
        );
        CREATE TABLE miniapp_used_proofs(
          proof TEXT PRIMARY KEY,
          expires REAL NOT NULL
        );
        CREATE TABLE miniapp_requests(
          grant_hash TEXT PRIMARY KEY REFERENCES miniapp_grants(token_hash) ON DELETE CASCADE,
          proof TEXT NOT NULL,
          expires REAL NOT NULL,
          state TEXT NOT NULL CHECK(state IN ('WAITING','CANCELLED'))
        );
        """
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if guard_binding(self.db) is not None:
                raise PermissionError('Retained admission guard required')
            rows=self.db.execute("SELECT name,type FROM sqlite_master WHERE name GLOB 'miniapp_*'").fetchall()
            names={row[0] for row in rows}
            if not names:
                now=self.clock()
                if not valid_wall(now):raise PermissionError('Admission clock unavailable')
                for statement in schema.split(';'):
                    if statement.strip():self.db.execute(statement)
                self.db.execute('INSERT INTO miniapp_clock_floor VALUES(1,?,0)',(now,))
            verify_current_schema(self.db,integrity=True)
            self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def _uses_guard(self):
        return False

    @contextmanager
    def _transaction(self,*,wait=True):
        """Serialize observations and persist them even on policy denial."""
        self.db.execute('BEGIN IMMEDIATE')
        try:
            if guard_binding(self.db) is not None and not self._uses_guard():
                raise PermissionError('Retained admission guard required')
            highest=clock_floor(self.db)
            def observe():
                nonlocal highest
                now=self.clock()
                if not valid_wall(now) or now<highest:
                    raise PermissionError('Admission clock unavailable')
                highest=now
                return now
            observe()
            self.db.execute('SAVEPOINT admission_operation')
            try:
                verify_current_schema(self.db)
                yield observe
            except BaseException:
                self.db.execute('ROLLBACK TO admission_operation')
                self.db.execute('RELEASE admission_operation')
                self.db.execute('UPDATE miniapp_clock_floor SET observed=? WHERE singleton=1',(highest,))
                self.db.execute('COMMIT')
                raise
            else:
                self.db.execute('RELEASE admission_operation')
                self.db.execute('UPDATE miniapp_clock_floor SET observed=? WHERE singleton=1',(highest,))
                self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise

    def _eligible(self,actor,owner,sid):
        if type(actor) is not int or not 0<actor<2**63:
            raise PermissionError('Invalid actor')
        if self.plane.owner(actor)!=owner:raise PermissionError('Owner mismatch')
        row=self.plane.capsules.get(sid)
        if row['user_id']!=owner or row['desired_active']!=0:
            raise PermissionError('Session not eligible')
        if row['status'] not in ('UNCONFIGURED','STOPPED','AUTH_REQUIRED'):
            raise PermissionError('Session not eligible')
        if self.db.execute("SELECT 1 FROM tg_routes WHERE session_id=? AND status='DISABLED'",(sid,)).fetchone():
            raise PermissionError('Session not eligible')
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='shared_onboarding'").fetchone():
            if self.db.execute("SELECT 1 FROM shared_onboarding WHERE sid=? AND stage='REVOKED'",(sid,)).fetchone():
                raise PermissionError('Session not eligible')
        return row

    def issue(self,actor,owner,sid):
        self.plane.capsules._check_id(owner);self.plane.capsules._check_id(sid)
        with self._transaction() as observe:
            return self._issue_inside(actor,owner,sid,observe)

    def _issue_inside(self,actor,owner,sid,observe):
        now=observe()
        self._eligible(actor,owner,sid)
        token=secrets.token_urlsafe(32)
        self.db.execute('DELETE FROM miniapp_requests WHERE grant_hash IN (SELECT token_hash FROM miniapp_grants WHERE expires<=?)',(now,))
        self.db.execute('DELETE FROM miniapp_grants WHERE expires<=?',(now,))
        self.db.execute("UPDATE miniapp_requests SET state='CANCELLED' WHERE state='WAITING' AND grant_hash IN (SELECT token_hash FROM miniapp_grants WHERE owner=? AND sid=?)",(owner,sid))
        # A new invitation invalidates all previous unredeemed ones
        # for this exact owned session, never another tenant.
        self.db.execute('DELETE FROM miniapp_grants WHERE owner=? AND sid=? AND consumed IS NULL',(owner,sid))
        self.db.execute('INSERT INTO miniapp_grants VALUES(?,?,?,?,?,NULL)',
            (hashlib.sha256(token.encode()).hexdigest(),str(actor),owner,sid,now+TTL))
        return token

    def redeem(self,token,raw_init_data,bot_token):
        if not isinstance(token,str) or not TOKEN.fullmatch(token):
            raise PermissionError('Invalid admission')
        key=hashlib.sha256(token.encode()).hexdigest()
        with self._transaction() as observe:
            now=observe()
            identity=validate_init_data(raw_init_data,bot_token,now=now)
            if identity.issued_at<=clock_record(self.db)[1]:
                raise PermissionError('Identity predates admission cutover')
            row=self.db.execute('SELECT * FROM miniapp_grants WHERE token_hash=?',(key,)).fetchone()
            if (row is None or row['consumed'] is not None or row['expires']<=now
                    or row['actor']!=str(identity.actor)
                    or not 0<=now-identity.issued_at<=MAX_AGE):
                raise PermissionError('Invalid admission')
            self._eligible(identity.actor,row['owner'],row['sid'])
            self.db.execute('DELETE FROM miniapp_used_proofs WHERE expires<?',(now,))
            if self.db.execute('SELECT 1 FROM miniapp_used_proofs WHERE proof=?',(identity.proof,)).fetchone():
                raise PermissionError('Identity proof already used')
            self.db.execute('INSERT INTO miniapp_used_proofs VALUES(?,?)',
                (identity.proof,identity.issued_at+MAX_AGE))
            changed=self.db.execute('UPDATE miniapp_grants SET consumed=? WHERE token_hash=? AND consumed IS NULL',(now,key))
            if changed.rowcount!=1:raise PermissionError('Invalid admission')
            self.db.execute("INSERT INTO miniapp_requests VALUES(?,?,?,'WAITING')",
                (key,identity.proof,min(row['expires'],identity.issued_at+MAX_AGE)))
            return {'owner':row['owner'],'sid':row['sid'],'actor':identity.actor,
                    'identity_verified':True,'browser_launch_authorized':False}

    def request_state(self,token,raw_init_data,bot_token,*,cancel=False,include_window=False):
        """Bound status/cancel, not an operator claim or a browser lease.

        Same signed proof and grant are required; no browser authority.
        A fresh invitation invalidates any older pending request.
        """
        if type(cancel) is not bool or type(include_window) is not bool or not isinstance(token,str) or not TOKEN.fullmatch(token):
            raise PermissionError('Invalid admission')
        key=hashlib.sha256(token.encode()).hexdigest()
        with self._transaction() as observe:
            now=observe()
            identity=validate_init_data(raw_init_data,bot_token,now=now)
            if identity.issued_at<=clock_record(self.db)[1]:
                raise PermissionError('Identity predates admission cutover')
            row=self.db.execute("""SELECT g.actor,g.owner,g.sid,g.consumed,
                       r.proof,r.expires,r.state
                       FROM miniapp_requests r JOIN miniapp_grants g ON g.token_hash=r.grant_hash
                       WHERE r.grant_hash=?""",(key,)).fetchone()
            if (row is None or row['consumed'] is None or row['actor']!=str(identity.actor)
                    or row['proof']!=identity.proof or row['expires']<=now
                    or not 0<=now-identity.issued_at<=MAX_AGE):
                raise PermissionError('Invalid admission')
            self._eligible(identity.actor,row['owner'],row['sid'])
            state=row['state']
            if cancel and state=='WAITING':
                self.db.execute("UPDATE miniapp_requests SET state='CANCELLED' WHERE grant_hash=?",(key,))
                state='CANCELLED'
            window_state='NONE'
            if include_window and self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='miniapp_window_claims'").fetchone():
                claim=self.db.execute(
                    'SELECT actor,owner,sid,state FROM miniapp_window_claims WHERE grant_hash=?',(key,)).fetchone()
                if claim is not None:
                    if (claim['actor'],claim['owner'],claim['sid'])!=(row['actor'],row['owner'],row['sid']):
                        raise PermissionError('Reservation identity mismatch')
                    if claim['state'] not in ('RESERVED','STOPPING','RETIRED'):
                        raise PermissionError('Invalid reservation state')
                    window_state=claim['state']
            if include_window:
                return {'request_state':state,'window_state':window_state}
            return state
