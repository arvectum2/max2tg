"""Fail closed on recoverable Mini App authority in delivery snapshots.

Never infer browser retirement from invitation expiry. Trusted callers
must own stopped-cohort locks and exclude all other registry writers.
"""
import sqlite3

ADMISSION_TABLES=frozenset(('miniapp_grants','miniapp_requests','miniapp_used_proofs'))
WINDOW_TABLE='miniapp_window_claims'


def _schema(db):
    rows=db.execute("SELECT name,type FROM sqlite_master WHERE name GLOB 'miniapp_*' AND type IN ('table','view')").fetchall()
    if any(row[1]!='table' for row in rows):raise PermissionError('Unrecognized Mini App recovery schema')
    names={row[0] for row in rows}
    if names and (not ADMISSION_TABLES<=names or not names<=ADMISSION_TABLES|{WINDOW_TABLE}):
        raise PermissionError('Unrecognized Mini App recovery schema')
    return names


def _windows_retired(db,names):
    if WINDOW_TABLE in names and db.execute(
            "SELECT 1 FROM miniapp_window_claims WHERE state IS NULL OR state!='RETIRED' LIMIT 1").fetchone():
        raise PermissionError('Unverified authorization window retirement')


def assert_admission_quiescent(db):
    try:
        names=_schema(db)
        if not names:return
        if db.execute('SELECT 1 FROM miniapp_grants WHERE consumed IS NULL LIMIT 1').fetchone():
            raise PermissionError('Unrevoked Mini App invitation')
        if db.execute("SELECT 1 FROM miniapp_requests WHERE state IS NULL OR state!='CANCELLED' LIMIT 1").fetchone():
            raise PermissionError('Unresolved Mini App request')
        _windows_retired(db,names)
    except sqlite3.Error:
        raise PermissionError('Mini App recovery schema unverifiable') from None


def revoke_pending_admissions(db,*,operator_approved):
    """Offline transaction; no automatic retirement; preserve replay proofs."""
    if operator_approved is not True:raise PermissionError('Explicit admission revocation required')
    db.execute('BEGIN IMMEDIATE')
    try:
        names=_schema(db)
        _windows_retired(db,names)
        result={'revoked_invitations':0,'cancelled_requests':0}
        if names:
            result['cancelled_requests']=db.execute(
                "UPDATE miniapp_requests SET state='CANCELLED' WHERE state='WAITING'").rowcount
            result['revoked_invitations']=db.execute(
                'DELETE FROM miniapp_grants WHERE consumed IS NULL').rowcount
            assert_admission_quiescent(db)
        db.execute('COMMIT')
        return result
    except BaseException:
        db.execute('ROLLBACK');raise
