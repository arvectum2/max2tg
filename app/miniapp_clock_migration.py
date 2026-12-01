"""Offline primitive only. No runtime entrypoint or automatic time attestation.

Caller must independently prove the historical signed-auth-date upper bound,
trusted UTC, complete retirement and exclusion of ALL old registry writers.
"""
import hashlib
from app.miniapp_admission import CLOCK_DDL,valid_wall,clock_record,guard_binding
from app.miniapp_backup_fence import assert_admission_quiescent
from app.miniapp_identity import MAX_AGE

# Exact sqlite_master definitions from accepted base dbc6e41.
LEGACY_SCHEMAS={
    '8644634da0e9a2402f5119f4b67ae203afa31d1e8457881d56afd0114b8c181f':False,
    '630d382be5caad986d00671a4d944858667e6050926443b3307f219d769aba97':True,
}


def verify_legacy_schema(db):
    """Pure schema preflight; no recovery-capable open required."""
    if guard_binding(db) is not None:raise PermissionError("Guarded registry cannot be migrated as legacy")
    rows=db.execute("SELECT name,type,sql FROM sqlite_master WHERE name GLOB 'miniapp_*' ORDER BY name").fetchall()
    digest=hashlib.sha256(repr([(n,t,' '.join(s.split())) for n,t,s in rows if isinstance(s,str)]).encode()).hexdigest()
    if any(not isinstance(row[2],str) for row in rows) or digest not in LEGACY_SCHEMAS:
        raise PermissionError('Exact legacy admission schema required')
    # Reject extra triggers/indexes attached to these tables even if they
    # have names outside the miniapp namespace (implicit UNIQUE indexes OK).
    if db.execute("SELECT 1 FROM sqlite_master WHERE tbl_name GLOB 'miniapp_*' AND type IN ('trigger','index') AND sql IS NOT NULL AND name NOT GLOB 'miniapp_*' LIMIT 1").fetchone():
        raise PermissionError('Unexpected admission schema object')
    if db.execute('PRAGMA foreign_key_check').fetchone() is not None:
        raise PermissionError('Legacy foreign key check failed')
    if LEGACY_SCHEMAS[digest] and db.execute("SELECT 1 FROM miniapp_window_claims WHERE state IS NULL OR state!='RETIRED' LIMIT 1").fetchone():
        raise PermissionError('Unverified authorization window retirement')
    return LEGACY_SCHEMAS[digest]


def migrate_legacy_admission(db,*,operator_approved,writers_stopped,
                             trusted_history_ceiling,trusted_now,require_window_schema=False):
    """Migrate a stopped legacy DB exactly once; preserve consumed/proof rows.

    trusted_history_ceiling is an independently established upper bound on ALL
    auth_date values ever accepted, including proofs already pruned. A number
    supplied by the caller is not evidence of this property.
    """
    if type(require_window_schema) is not bool:raise ValueError('Invalid window schema policy')
    if operator_approved is not True or writers_stopped is not True:
        raise PermissionError('Explicit offline migration required')
    if (not valid_wall(trusted_now) or type(trusted_history_ceiling) is not int
            or not 0<trusted_history_ceiling<=int(trusted_now)):
        raise PermissionError('Trusted historical time boundary required')
    cutoff=int(trusted_now)
    if db.in_transaction or db.execute('PRAGMA foreign_keys').fetchone()[0]!=1:
        raise PermissionError('Exclusive foreign-key checked migration required')
    db.execute('BEGIN IMMEDIATE')
    try:
        has_windows=verify_legacy_schema(db)
        # Known surviving proof timestamps must agree with the attested bound.
        for (expires,) in db.execute('SELECT expires FROM miniapp_used_proofs'):
            if (not valid_wall(expires) or expires<MAX_AGE
                    or expires-MAX_AGE>trusted_history_ceiling):
                raise PermissionError('Historical proof boundary inconsistent')
        for (consumed,) in db.execute('SELECT consumed FROM miniapp_grants WHERE consumed IS NOT NULL'):
            if not valid_wall(consumed) or consumed>trusted_now:
                raise PermissionError('Historical grant boundary inconsistent')
        cancelled=db.execute("UPDATE miniapp_requests SET state='CANCELLED' WHERE state='WAITING'").rowcount
        revoked=db.execute('DELETE FROM miniapp_grants WHERE consumed IS NULL').rowcount
        db.execute(CLOCK_DDL)
        db.execute('INSERT INTO miniapp_clock_floor VALUES(1,?,?)',(trusted_now,cutoff))
        if require_window_schema and not has_windows:
            from app.miniapp_window_owner import create_window_schema_in_transaction
            create_window_schema_in_transaction(db)
        assert_admission_quiescent(db)
        if clock_record(db)!=(trusted_now,cutoff):
            raise PermissionError('Migration clock readback failed')
        db.execute('COMMIT')
        return {'cancelled_requests':cancelled,'revoked_invitations':revoked,'proof_after':cutoff}
    except BaseException:
        if db.in_transaction:db.execute('ROLLBACK')
        raise
