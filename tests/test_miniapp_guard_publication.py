"""Publication fault ordering; disposable fixtures only."""
import json
import os
import sqlite3
import stat
import shutil
from pathlib import Path
from contextlib import closing
import pytest
from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
from app.miniapp_window_owner import WindowOwner
from app.coordinated_backup import migrate_verified_legacy_admission,GATEWAY,WORKER
from app.recovery_manifest import RecoveryAnchor
from tests.test_miniapp_clock_migration import LEGACY_DDL
from tests.test_miniapp_admission import NOW


pytest_plugins=('tests.test_miniapp_admission_guard',)

@pytest.fixture
def cohort(tmp_path):
    root,worker,ar,snap,gr=[tmp_path/n for n in ('registry','worker','anchor','snapshot','guard')]
    for p in (root,worker,ar,snap,gr):p.mkdir(mode=0o700)
    sid='a'*24;owner='b'*24
    with closing(sqlite3.connect(root/'capsules.sqlite3',isolation_level=None)) as db:
        db.executescript("""CREATE TABLE accounts(user_id TEXT PRIMARY KEY);
        CREATE TABLE capsules(session_id TEXT PRIMARY KEY,user_id TEXT,telegram_mode TEXT,credential_mode TEXT,tg_chat_id INTEGER,desired_active INTEGER);
        CREATE TABLE tg_owners(user_id TEXT,tg_user_id INTEGER);""")
        db.execute('INSERT INTO accounts VALUES(?)',(owner,))
        db.execute("INSERT INTO capsules VALUES(?,?,'shared','external',-1001,0)",(sid,owner))
        db.execute('INSERT INTO tg_owners VALUES(?,111)',(owner,))
        db.executescript(LEGACY_DDL)
    for p in [root/n for n in GATEWAY if n!='capsules.sqlite3']+[worker/n for n in WORKER if n.endswith('.sqlite3')]:
        with closing(sqlite3.connect(p)) as db:db.execute('CREATE TABLE fixture(i INTEGER)')
    (worker/'worker-acl.json').write_text(json.dumps({'sid':sid,'actor':111,'forum':-1001}))
    (worker/'topics.json').write_text('{}')
    for p in (root/'shared-gateway.lock',root/'shared-provisioning.lock',worker/'worker.lock'):p.touch(mode=0o600)
    files={f'gateway-{n}':root/n for n in GATEWAY}|{f'{sid}-{n}':worker/n for n in WORKER}
    for p in files.values():p.chmod(0o600)
    return root,worker,sid,RecoveryAnchor(ar),snap,files,AdmissionGuard(gr,root)


def checkpoint(c):
    root,worker,sid,anchor,snap,files,guard=c
    for n,p in files.items():shutil.copy2(p,snap/n)
    rec=anchor.capture(snap,set(files),quiescent=True)
    return dict(provisioning_stopped=True,operator_approved=True,expected_epoch=rec['epoch'],
                expected_generation=rec['generation'],trusted_history_ceiling=NOW,
                trusted_now=NOW,admission_guard=guard)


@pytest.mark.parametrize('phase',['before_rename','after_rename'])
def test_real_publication_fault_after_sql_commit(guarded,monkeypatch,phase):
    r,p,users,g,a=guarded
    real_replace=os.replace;real_fsync=os.fsync;seen=[]
    def replace(src,dst):
        if dst==g.path and not json.loads(Path(src).read_text())['dirty']:
            assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==1
            seen.append('clean')
            if phase=='before_rename':raise OSError('synthetic final replace')
        return real_replace(src,dst)
    def fsync(fd):
        if phase=='after_rename' and seen and stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError('synthetic final directory sync')
        return real_fsync(fd)
    with monkeypatch.context() as mp:
        mp.setattr(os,'replace',replace);mp.setattr(os,'fsync',fsync)
        with pytest.raises(OSError):a.issue(*users[0])
    assert seen and g.intent.exists()
    with pytest.raises(PermissionError):GuardedMiniAppAdmission(p,g,clock=lambda:NOW)

def test_intent_removal_sync_failure_has_durable_matching_clean_record(guarded,monkeypatch):
    r,p,users,g,a=guarded
    real=os.fsync;seen=[]
    def sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and not g._load()['dirty']:
            seen.append(g.intent.exists())
            if not g.intent.exists():raise OSError('synthetic removal sync')
        return real(fd)
    with monkeypatch.context() as mp:
        mp.setattr(os,'fsync',sync)
        with pytest.raises(OSError,match='removal sync'):a.issue(*users[0])
    assert seen==[True,False]
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==1
    # Clean publication was synced before unlink. If the intent reappears
    # after crash, deny; otherwise matching settled state is safe.
    GuardedMiniAppAdmission(p,g,clock=lambda:NOW)
    g.intent.touch(mode=0o600)
    with pytest.raises(PermissionError):GuardedMiniAppAdmission(p,g,clock=lambda:NOW)

def test_provision_actual_directory_sync_failure(store,tmp_path,monkeypatch):
    r,p,a,users=store;WindowOwner(a,verify_stopped=lambda _:False)
    root=tmp_path/'provision';root.mkdir(mode=0o700);g=AdmissionGuard(root,r.root)
    real=os.fsync
    def sync(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode) and g.path.exists() and not g._load()['dirty']:
            raise OSError('synthetic provisioning final sync')
        return real(fd)
    with monkeypatch.context() as mp:
        mp.setattr(os,'fsync',sync)
        with pytest.raises(OSError):g.provision(r.db,operator_approved=True,writers_stopped=True)
    assert g.intent.exists()
    with pytest.raises(PermissionError):GuardedMiniAppAdmission(p,g,clock=lambda:NOW)
    with pytest.raises(PermissionError):g.provision(r.db,operator_approved=True,writers_stopped=True)

@pytest.mark.parametrize('kind',['malformed','current','drift'])
def test_invalid_migration_preflight_no_rw(cohort,monkeypatch,kind):
    root,worker,sid,anchor,snap,files,g=cohort
    path=root/'capsules.sqlite3'
    with closing(sqlite3.connect(path,isolation_level=None)) as db:
        if kind=='malformed':db.execute('CREATE TABLE admission_guard_binding(x TEXT)')
        elif kind=='current':
            from app.miniapp_admission import CLOCK_DDL
            db.execute(CLOCK_DDL);db.execute('INSERT INTO miniapp_clock_floor VALUES(1,?,0)',(NOW,))
        else:db.execute('DROP TABLE miniapp_requests')
    kw=checkpoint(cohort);before=path.read_bytes();rw=[];real=sqlite3.connect
    def track(*args,**kwargs):
        if 'mode=rw' in str(args[0]):rw.append(True)
        return real(*args,**kwargs)
    with monkeypatch.context() as mp:
        mp.setattr(sqlite3,'connect',track)
        with pytest.raises(PermissionError):migrate_verified_legacy_admission(root,{sid:worker},anchor,**kw)
    assert not rw and not anchor._load()['dirty'] and path.read_bytes()==before
