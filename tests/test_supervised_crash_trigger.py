"""Regression for a self-terminating synthetic marker's exec/exit race."""
from pathlib import Path
import runpy
import subprocess

import pytest

crash_worker=runpy.run_path(str(Path(__file__).resolve().parents[1]/'scripts/test-supervised-bridge.py'))['crash_worker']


class Backend:
    def __init__(self,code=0,*,exit_code=17,oom=False,wrong_owner=False):
        self.code=code
        self.exit_code=exit_code
        self.oom=oom
        self.wrong_owner=wrong_owner
        self.exited=False
        self.calls=0
    def inspect(self,name):
        assert name=='owned-fixture'
        return {'Id':'exact-cid','Config':{'Labels':{'max2tg.offline':'foreign' if self.wrong_owner else 'owner'}},
                'State':{'Running':not self.exited,'Status':'exited' if self.exited else 'running',
                         'ExitCode':self.exit_code,'OOMKilled':self.oom}}
    def call(self,*args):
        assert args[:2]==('exec','exact-cid') and '/state/crash' in args[-1]
        self.calls+=1
        if self.code:raise subprocess.CalledProcessError(self.code,args)
    def backoff(self):self.exited=True


def execute(b):
    crash_worker(b,name='owned-fixture',cid='exact-cid',owner='owner',wait_backoff=b.backoff)


@pytest.mark.parametrize('code',[0,137])
def test_marker_success_or_exec_killed_only_exact_worker_exit_is_accepted(code):
    b=Backend(code);execute(b)
    assert b.calls==1 and b.exited


@pytest.mark.parametrize('exit_code,oom',[(137,True),(137,False),(1,False),(17,True)])
def test_exec_137_never_masks_unexpected_worker_exit(exit_code,oom):
    b=Backend(137,exit_code=exit_code,oom=oom)
    with pytest.raises(AssertionError):execute(b)
    assert b.calls==1


def test_unrelated_exec_error_not_swallowed():
    b=Backend(125)
    with pytest.raises(subprocess.CalledProcessError):execute(b)
    assert b.calls==1 and not b.exited


def test_foreign_container_not_touched():
    b=Backend(wrong_owner=True)
    with pytest.raises(AssertionError):execute(b)
    assert b.calls==0
