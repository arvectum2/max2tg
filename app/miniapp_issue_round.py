"""Bounded cooperative commit rounds for direct guarded issue calls.

Each participant executes SQL only on its original caller thread/connection.
One caller retains the authoritative flock until every admitted participant
has stopped mutating and the shared durability publication has settled.
"""
from collections import deque
from dataclasses import dataclass
from threading import Condition
import errno
import sqlite3
import time

from app.miniapp_admission import guard_binding,valid_wall
from app.recovery_manifest import _file

_CV=Condition()
_ROUNDS={}
_COLLECT_SECONDS=.002

def _busy():
    return BlockingIOError(errno.EWOULDBLOCK,'Admission guard busy')

@dataclass(eq=False,repr=False)
class _Ticket:
    admission: object
    route: tuple
    call: object
    deadline: float
    state: str='PENDING'
    result: object=None
    error: object=None
    observe: object=None
    expected: object=None

class _Queue:
    def __init__(self):
        self.pending=deque()
        self.leader=None

def _continuity(a):
    st=_file(a.guard.registry,'capsules.sqlite3').stat()
    identity=(st.st_dev,st.st_ino)
    if identity!=a._round_identity:
        raise PermissionError('Round registry replaced')
    return (identity,guard_binding(a.db),a.guard._database_record(a.db),a.guard._state_digest(a.db))

def _execute(t):
    """Run solely in the original caller thread; no lock release here."""
    try:
        if _continuity(t.admission)!=t.expected:
            raise RuntimeError('Round participant continuity mismatch')
        highest=t.expected[2][0]
        def observed(value):
            nonlocal highest
            if valid_wall(value):highest=max(highest,value)
            t.observe(value)
        try:
            t.result=t.call(observed)
        except PermissionError as exc:
            t.error=exc
        actual=_continuity(t.admission)
        if actual[:2]!=t.expected[:2] or actual[2]!=(highest,t.expected[2][1]):
            raise RuntimeError('Round participant observation not persisted')
        t.expected=actual
    except BaseException as exc:
        with _CV:
            t.error=exc;t.state='FAILED';_CV.notify_all()
    else:
        with _CV:t.state='EXECUTED';_CV.notify_all()

def _finish_tickets(tickets,error):
    with _CV:
        for t in tickets:
            if t.state=='EXPIRED':continue
            if error is not None:
                if len(tickets)==1:
                    # Preserve the established direct single-call errors.
                    t.error=t.error if t.state=='FAILED' and t.error is not None else error
                elif isinstance(error,BlockingIOError):t.error=_busy()
                elif isinstance(error,PermissionError):t.error=PermissionError('Admission unavailable')
                elif isinstance(error,sqlite3.Error):t.error=sqlite3.OperationalError('Admission storage unavailable')
                elif isinstance(error,OSError):t.error=OSError('Admission storage unavailable')
                else:t.error=RuntimeError('Admission round failed')
                t.result=None
            t.observe=None
            t.expected=None
            t.state='DONE'
        _CV.notify_all()

def _lead(q,leader):
    tickets=[]
    failure=None
    try:
        # Small bounded collection interval; no deadline reset.
        with _CV:
            # Acquire leadership only inside the cleanup scope. Merely
            # selecting the head in issue_round grants no ownership.
            if q.leader is not None or not q.pending or q.pending[0] is not leader:
                return
            q.leader=leader
            if len(q.pending)<4:
                _CV.wait(min(_COLLECT_SECONDS,max(0,leader.deadline-time.monotonic())))
            routes=set()
            while q.pending and len(tickets)<4:
                t=q.pending[0]
                if t.route in routes:break
                q.pending.popleft()
                if time.monotonic()>=t.deadline:
                    t.state='EXPIRED';_CV.notify_all();continue
                routes.add(t.route);t.state='SELECTED';tickets.append(t)
            if leader not in tickets:
                for t in reversed(tickets):
                    t.state='PENDING';q.pending.appendleft(t)
                tickets.clear()
        if not tickets:return
        admitted=[]
        def admit():
            with _CV:
                now=time.monotonic()
                for t in tickets:
                    if t.state=='SELECTED' and now<t.deadline:
                        t.state='ADMITTED';admitted.append(t)
                    else:t.state='EXPIRED'
                _CV.notify_all()
            if not admitted:raise _busy()
        a=leader.admission
        with a.guard.operation(a.db,deadline=min(t.deadline for t in tickets),admit=admit) as observe:
            expected=_continuity(a)
            for t in admitted:
                interrupted=None
                try:
                    with _CV:
                        if t.state!='ADMITTED':
                            raise RuntimeError('Admitted participant interrupted')
                        t.observe=observe;t.expected=expected;t.state='TURN'
                        _CV.notify_all()
                    if t is leader:_execute(t)
                except BaseException as exc:
                    interrupted=exc
                finally:
                    # The leader may not leave the durability epoch while a
                    # participant still holds permission to execute SQL.
                    with _CV:
                        if t is leader and t.state=='TURN':t.state='FAILED'
                        while t.state=='TURN':
                            try:_CV.wait()
                            except BaseException as exc:interrupted=exc
                if interrupted is not None:raise interrupted
                if t.state!='EXECUTED':
                    raise RuntimeError('Round participant failed') from t.error
                expected=t.expected
            if _continuity(a)!=expected:
                raise RuntimeError('Round final continuity mismatch')
    except BaseException as exc:
        failure=exc
    finally:
        with _CV:
            # Never clear another caller's ownership. The guard context
            # above has already settled all executing participants.
            if q.leader is leader:
                _finish_tickets(tickets,failure)
                if leader.state=='PENDING':
                    q.pending.remove(leader);leader.state='DONE';leader.error=failure or _busy()
                q.leader=None
                _CV.notify_all()

def issue_round(admission,route,call,wait_seconds):
    key=(admission.guard.root,admission.guard.registry)
    t=_Ticket(admission,route,call,time.monotonic()+wait_seconds)
    with _CV:
        q=_ROUNDS.setdefault(key,_Queue())
        if len(q.pending)>=32:raise _busy()
        q.pending.append(t);_CV.notify_all()
    try:
        while True:
            lead=False;execute=False
            with _CV:
                if t.state=='DONE':
                    if t.error is not None:raise t.error
                    return t.result
                if t.state=='EXPIRED':raise _busy()
                if t.state=='PENDING' and q.leader is None and q.pending[0] is t:
                    lead=True
                elif t.state=='TURN':execute=True
                elif t.state in ('PENDING','SELECTED'):
                    remaining=t.deadline-time.monotonic()
                    if remaining<=0:
                        if t.state=='PENDING':q.pending.remove(t)
                        t.state='EXPIRED';_CV.notify_all();raise _busy()
                    _CV.wait(remaining)
                else:_CV.wait()
            if lead:_lead(q,t)
            elif execute:
                # Publish completion under the condition before leader can
                # proceed; state changes are serialized by the condition.
                _execute(t)
    except BaseException:
        with _CV:
            if t.state=='PENDING':q.pending.remove(t);t.state='EXPIRED'
            elif t.state=='SELECTED':t.state='EXPIRED'
            elif t.state in ('ADMITTED','TURN'):t.state='FAILED'
            _CV.notify_all()
        raise
    finally:
        with _CV:
            if q.leader is None and not q.pending and _ROUNDS.get(key) is q:
                del _ROUNDS[key]
