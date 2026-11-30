"""No signals sent to actual processes in unit tests."""
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
import app.browser_deadline as mod


@pytest.fixture
def kernel(monkeypatch):
    clock=[100.]
    polls=[]
    signals=[]
    closed=[]
    def poll(timeout):
        clock[0]+=timeout/1000
        polls.append(timeout)
        return [(42,1)] if signals else []
    monkeypatch.setattr(mod,'sys',SimpleNamespace(platform='linux'))
    monkeypatch.setattr(mod,'time',SimpleNamespace(monotonic=lambda:clock[0]))
    monkeypatch.setattr(mod,'os',SimpleNamespace(readlink=lambda _: 'anon_inode:[pidfd]',dup=lambda _:42,close=closed.append))
    monkeypatch.setattr(mod,'signal',SimpleNamespace(SIGKILL=9,pidfd_send_signal=lambda fd,s:signals.append((fd,s,clock[0]))))
    monkeypatch.setattr(mod,'select',SimpleNamespace(POLLIN=1,poll=lambda:SimpleNamespace(register=Mock(),poll=poll)))
    return clock,polls,signals,closed


def test_absolute_one_shot_deadline(kernel):
    clock,polls,signals,closed=kernel
    guard=mod.BrowserDeadline(8,deadline=102.)
    result=guard.wait()
    assert result=={'state':'EXITED','reason':'DEADLINE'}
    assert signals==[(42,9,102.)]
    assert closed==[42]
    with pytest.raises(PermissionError):guard.wait()
    guard.close()
    assert closed==[42]


@pytest.mark.parametrize('deadline',[True,float('nan'),float('inf'),99,100,221])
def test_invalid_deadlines(kernel,deadline):
    with pytest.raises(PermissionError):mod.BrowserDeadline(8,deadline=deadline)
    assert kernel[2]==kernel[3]==[]


def test_exited_target_no_signal(kernel,monkeypatch):
    monkeypatch.setattr(mod.select,'poll',lambda:SimpleNamespace(register=Mock(),poll=lambda _: [(42,1)]))
    guard=mod.BrowserDeadline(8,deadline=102.)
    assert guard.wait()=={'state':'EXITED','reason':'TARGET_EXIT'}
    assert kernel[2]==[] and kernel[3]==[42]


def test_close_is_terminal(kernel):
    guard=mod.BrowserDeadline(8,deadline=102.)
    guard.close()
    with pytest.raises(PermissionError):guard.wait()
    assert kernel[2]==[] and kernel[3]==[42]
