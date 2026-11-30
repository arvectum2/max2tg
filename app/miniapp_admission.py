"""One-use, exact-owner Mini App admission. NOT permission to start a browser.

Trusted local provisioner issues a grant. The web boundary redeems it with
fresh Telegram-signed initData. No MAX credential input or session export.
"""
import hashlib
import re
import secrets
import time
from app.miniapp_identity import validate_init_data,MAX_AGE

TTL=120
TOKEN=re.compile(r'[A-Za-z0-9_-]{43}')


class MiniAppAdmission:
    def __init__(self,plane,*,clock=time.time):
        self.plane=plane;self.db=plane.db;self.clock=clock
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS miniapp_grants(
          token_hash TEXT PRIMARY KEY,
          actor TEXT NOT NULL,
          owner TEXT NOT NULL REFERENCES accounts(user_id),
          sid TEXT NOT NULL REFERENCES capsules(session_id),
          expires REAL NOT NULL,
          consumed REAL
        );
        CREATE TABLE IF NOT EXISTS miniapp_used_proofs(
          proof TEXT PRIMARY KEY,
          expires REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS miniapp_requests(
          grant_hash TEXT PRIMARY KEY REFERENCES miniapp_grants(token_hash) ON DELETE CASCADE,
          proof TEXT NOT NULL,
          expires REAL NOT NULL,
          state TEXT NOT NULL CHECK(state IN ('WAITING','CANCELLED'))
        );
        """)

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
        self.db.execute('BEGIN IMMEDIATE')
        try:
            self._eligible(actor,owner,sid)
            now=self.clock();token=secrets.token_urlsafe(32)
            self.db.execute('DELETE FROM miniapp_requests WHERE grant_hash IN (SELECT token_hash FROM miniapp_grants WHERE expires<=?)',(now,))
            self.db.execute('DELETE FROM miniapp_grants WHERE expires<=?',(now,))
            self.db.execute("UPDATE miniapp_requests SET state='CANCELLED' WHERE state='WAITING' AND grant_hash IN (SELECT token_hash FROM miniapp_grants WHERE owner=? AND sid=?)",(owner,sid))
            # A new invitation invalidates all previous unredeemed ones
            # for this exact owned session, never another tenant.
            self.db.execute('DELETE FROM miniapp_grants WHERE owner=? AND sid=? AND consumed IS NULL',(owner,sid))
            self.db.execute('INSERT INTO miniapp_grants VALUES(?,?,?,?,?,NULL)',
                (hashlib.sha256(token.encode()).hexdigest(),str(actor),owner,sid,now+TTL))
            self.db.execute('COMMIT');return token
        except BaseException:self.db.execute('ROLLBACK');raise

    def redeem(self,token,raw_init_data,bot_token):
        if not isinstance(token,str) or not TOKEN.fullmatch(token):
            raise PermissionError('Invalid admission')
        identity=validate_init_data(raw_init_data,bot_token,now=self.clock())
        key=hashlib.sha256(token.encode()).hexdigest()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            now=self.clock()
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
            self.db.execute('COMMIT')
            return {'owner':row['owner'],'sid':row['sid'],'actor':identity.actor,
                    'identity_verified':True,'browser_launch_authorized':False}
        except BaseException:self.db.execute('ROLLBACK');raise

    def request_state(self,token,raw_init_data,bot_token,*,cancel=False,include_window=False):
        """Bound status/cancel, not an operator claim or a browser lease.

        Same signed proof and grant are required; no browser authority.
        A fresh invitation invalidates any older pending request.
        """
        if type(cancel) is not bool or type(include_window) is not bool or not isinstance(token,str) or not TOKEN.fullmatch(token):
            raise PermissionError('Invalid admission')
        identity=validate_init_data(raw_init_data,bot_token,now=self.clock())
        key=hashlib.sha256(token.encode()).hexdigest()
        self.db.execute('BEGIN IMMEDIATE')
        try:
            now=self.clock()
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
            self.db.execute('COMMIT')
            if include_window:
                return {'request_state':state,'window_state':window_state}
            return state
        except BaseException:self.db.execute('ROLLBACK');raise
