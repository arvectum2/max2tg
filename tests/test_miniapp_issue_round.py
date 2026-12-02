"""Direct calls keep their own SQLite connections and clocks."""
from concurrent.futures import ThreadPoolExecutor
import threading
import sqlite3
import pytest

from app.capsule_registry import CapsuleRegistry
from app.telegram_control_plane import TelegramControlPlane
from app.miniapp_admission import MiniAppAdmission
from app.miniapp_admission_guard import AdmissionGuard,GuardedMiniAppAdmission
from app import miniapp_issue_round as rounds
from tests.test_miniapp_admission import NOW
pytest_plugins=('tests.test_miniapp_admission_guard',)

def concurrent_calls(r,g,users,monkeypatch,clock=None):
    # Widen only this deterministic grouping fixture, not load criteria.
    monkeypatch.setattr(rounds,'_COLLECT_SECONDS',.05)
    ready=threading.Barrier(len(users));setup=threading.Lock()
    def run(user):
        with setup:
            rr=CapsuleRegistry(r.root)
            aa=GuardedMiniAppAdmission(TelegramControlPlane(rr),AdmissionGuard(g.root,rr.root),
                clock=clock or (lambda:NOW))
        try:
            ready.wait(timeout=5)
            try:return aa.issue(*user)
            except Exception as exc:return exc
        finally:rr.close()
    with ThreadPoolExecutor(max_workers=len(users)) as pool:
        return list(pool.map(run,users))

def test_two_callers_share_barrier_not_connection(guarded,monkeypatch):
    from app import miniapp_admission_guard as m
    r,p,users,g,a=guarded;real=m._publish;clean=[];threads=set()
    def publish(path,data):
        result=real(path,data)
        if path==g.path and not data['dirty']:clean.append(data['state_digest'])
        return result
    def clock():
        threads.add(threading.get_ident())
        return NOW
    monkeypatch.setattr(m,'_publish',publish)
    results=concurrent_calls(r,g,users,monkeypatch,clock)
    assert all(isinstance(x,str) for x in results)
    assert len(set(results))==len(users)==len(threads)==2
    assert len(clean)==1 and not g._has_intent()
    with g.locked():assert not g._check(r.db)['dirty']

def test_policy_denial_individual_round(guarded,monkeypatch):
    r,p,users,g,a=guarded
    results=concurrent_calls(r,g,(users[0],(9999,*users[1][1:])),monkeypatch)
    assert isinstance(results[0],str) and isinstance(results[1],PermissionError)
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==1
    with g.locked():assert not g._check(r.db)['dirty']

def test_second_effect_failure_no_group_success(guarded,monkeypatch):
    r,p,users,g,a=guarded;original=MiniAppAdmission._issue_inside;count=0
    def fault(self,*args):
        nonlocal count
        value=original(self,*args);count+=1
        if count==2:raise sqlite3.OperationalError('synthetic second effect')
        return value
    monkeypatch.setattr(MiniAppAdmission,'_issue_inside',fault)
    results=concurrent_calls(r,g,users,monkeypatch)
    assert count==2 and all(isinstance(x,Exception) for x in results)
    assert g._has_intent() and g._load()['dirty']
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==1
    with pytest.raises(PermissionError):a.issue(*users[0])

def test_final_barrier_failure_denies_entire_round(guarded,monkeypatch):
    from app import miniapp_admission_guard as m
    r,p,users,g,a=guarded;original=m._publish
    def fault(path,data):
        if path==g.path and not data['dirty']:raise OSError('synthetic clean fault')
        return original(path,data)
    monkeypatch.setattr(m,'_publish',fault)
    results=concurrent_calls(r,g,users,monkeypatch)
    assert all(isinstance(x,OSError) for x in results)
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==2
    assert g._has_intent() and g._load()['dirty']
    assert not rounds._ROUNDS

def test_direct_round_ticket_repr_no_result():
    t=rounds._Ticket(None,('synthetic-sensitive-route',),None,0,result='synthetic-grant')
    assert 'synthetic' not in repr(t)

def test_round_holds_flock_during_follower_effect_and_final_publication(guarded,monkeypatch):
    from app import miniapp_admission_guard as m
    r,p,users,g,a=guarded
    entered=threading.Event();release=threading.Event()
    publishing=threading.Event();publish_release=threading.Event()
    real_issue=MiniAppAdmission._issue_inside
    real_publish=m._publish;count=0
    def pause(self,*args):
        nonlocal count
        count+=1
        if count==2:
            entered.set();assert release.wait(5)
        return real_issue(self,*args)
    def publish(path,data):
        if path==g.path and not data['dirty']:
            publishing.set();assert publish_release.wait(5)
        return real_publish(path,data)
    monkeypatch.setattr(MiniAppAdmission,'_issue_inside',pause)
    monkeypatch.setattr(m,'_publish',publish)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(concurrent_calls,r,g,users,monkeypatch)
        try:
            assert entered.wait(5)
            assert not future.done() and g._has_intent()
            with pytest.raises(BlockingIOError):
                with g.locked():pass
            release.set()
            assert publishing.wait(5)
            assert not future.done()
            with pytest.raises(BlockingIOError):
                with g.locked():pass
        finally:release.set();publish_release.set()
        assert all(isinstance(x,str) for x in future.result(timeout=5))
    with g.locked():assert not g._check(r.db)['dirty']

def test_round_pending_expiration_not_replayed(guarded,monkeypatch):
    from app import miniapp_admission_guard as m
    r,p,users,g,a=guarded
    entered=threading.Event();release=threading.Event();real=m._publish
    ready=threading.Barrier(2);start_second=threading.Event();setup=threading.Lock()
    def hold(path,data):
        if path==g.path and not data['dirty']:
            entered.set();assert release.wait(5)
        return real(path,data)
    def run(i):
        with setup:
            rr=CapsuleRegistry(r.root)
            aa=GuardedMiniAppAdmission(TelegramControlPlane(rr),g,clock=lambda:NOW)
        try:
            ready.wait(timeout=5)
            if i==1:assert start_second.wait(5)
            return aa.issue(*users[i])
        finally:rr.close()
    monkeypatch.setattr(m,'_publish',hold)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(run,0);second=pool.submit(run,1)
        try:
            assert entered.wait(5);start_second.set()
            with pytest.raises(BlockingIOError):second.result(timeout=2)
        finally:start_second.set();release.set()
        assert isinstance(first.result(timeout=5),str)
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==1
    assert not rounds._ROUNDS

def test_missing_observation_persistence_stops_next_participant(guarded,monkeypatch):
    r,p,users,g,a=guarded;entered=[]
    real=rounds._execute
    def incomplete(t):
        if not entered:
            # Simulate an operation that observes a newer wall time, then
            # fails with PermissionError without persisting the floor.
            def missing(record):
                entered.append(True)
                record(NOW+120)
                raise PermissionError('synthetic persistence failure')
            t.call=missing
        else:entered.append(False)
        return real(t)
    monkeypatch.setattr(rounds,'_execute',incomplete)
    results=concurrent_calls(r,g,users,monkeypatch)
    assert all(isinstance(x,Exception) for x in results)
    assert entered==[True]  # no subsequent participant reached its operation
    assert g._has_intent() and g._load()['dirty']
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==0
    assert r.db.execute('SELECT observed FROM miniapp_clock_floor').fetchone()[0]==NOW
    with pytest.raises(PermissionError):a.issue(*users[0])

def test_each_participant_observes_own_clock_and_persists_floor(guarded,monkeypatch):
    r,p,users,g,a=guarded;seen=[]
    # First caller observes a later wall time, second sees rollback. The
    # earlier successful effect remains, second returns policy denial.
    real=rounds._execute
    def ordered(t):
        t.admission.clock=(lambda:NOW+120) if not seen else (lambda:NOW+1)
        seen.append(t.route)
        return real(t)
    monkeypatch.setattr(rounds,'_execute',ordered)
    results=concurrent_calls(r,g,users,monkeypatch)
    assert len(seen)==2
    assert sum(isinstance(x,str) for x in results)==1
    assert sum(isinstance(x,PermissionError) for x in results)==1
    assert r.db.execute('SELECT observed FROM miniapp_clock_floor').fetchone()[0]==NOW+120
    assert r.db.execute('SELECT owner,sid FROM miniapp_grants').fetchall()[0][:]==seen[0]
    with g.locked():assert not g._check(r.db)['dirty']

def test_leader_entry_interruption_recovers_without_reset(guarded,monkeypatch):
    r,p,users,g,a=guarded
    def interrupted(q,t):
        assert q.leader is None
        raise KeyboardInterrupt('synthetic pre-lead interruption')
    with monkeypatch.context() as mp:
        mp.setattr(rounds,'_lead',interrupted)
        with pytest.raises(KeyboardInterrupt):a.issue(*users[0])
    assert not rounds._ROUNDS and not g._has_intent()
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==0
    assert isinstance(a.issue(*users[0]),str)

def test_interrupt_after_leader_acquisition_releases_ownership(guarded,monkeypatch):
    r,p,users,g,a=guarded
    def interrupted(*args,**kwargs):
        assert any(q.leader is not None for q in rounds._ROUNDS.values())
        raise KeyboardInterrupt('synthetic collection interruption')
    with monkeypatch.context() as mp:
        mp.setattr(rounds._CV,'wait',interrupted)
        with pytest.raises(KeyboardInterrupt):a.issue(*users[0])
    assert not rounds._ROUNDS and not g._has_intent()
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==0
    assert isinstance(a.issue(*users[0]),str)
