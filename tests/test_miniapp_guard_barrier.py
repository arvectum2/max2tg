"""Verify the paired pre-effect barrier without weakening publication checks."""
import os
import stat
from pathlib import Path

import pytest
from app.miniapp_admission_guard import GuardedMiniAppAdmission
from tests.test_miniapp_admission import NOW

pytest_plugins=('tests.test_miniapp_admission_guard',)


def test_one_shared_directory_barrier_before_authority(guarded,monkeypatch):
    r,p,users,g,a=guarded
    real=os.fsync;syncs=[];observations=[]
    def sync(fd):
        syncs.append('directory' if stat.S_ISDIR(os.fstat(fd).st_mode) else 'file')
        return real(fd)
    def clock():
        observations.append(tuple(syncs))
        assert g.intent.exists() and g._load()['dirty']
        return NOW
    monkeypatch.setattr(os,'fsync',sync)
    a.clock=clock
    a.issue(*users[0])
    assert observations and all(x==('file','file','directory') for x in observations)
    assert syncs==['file','file','directory','file','directory','directory']
    assert not g.intent.exists() and not g._load()['dirty']


@pytest.mark.parametrize('phase',['marker_sync','dirty_file_sync','dirty_replace','shared_directory_sync'])
def test_paired_preflight_failure_denies_before_effect(guarded,monkeypatch,phase):
    r,p,users,g,a=guarded
    real_sync=os.fsync;real_replace=os.replace;reads=[];count=0
    a.clock=lambda:reads.append(True) or NOW
    before=g.path.read_bytes()
    def sync(fd):
        nonlocal count
        count+=1
        if (phase=='marker_sync' and count==1
                or phase=='dirty_file_sync' and count==2
                or phase=='shared_directory_sync' and stat.S_ISDIR(os.fstat(fd).st_mode)):
            raise OSError('synthetic pre-effect sync fault')
        return real_sync(fd)
    def replace(src,dst):
        if phase=='dirty_replace' and Path(dst)==g.path:
            raise OSError('synthetic pre-effect replace fault')
        return real_replace(src,dst)
    with monkeypatch.context() as mp:
        mp.setattr(os,'fsync',sync);mp.setattr(os,'replace',replace)
        with pytest.raises(OSError,match='pre-effect'):
            a.issue(*users[0])
    assert not reads
    assert g.intent.exists()
    assert r.db.execute('SELECT count(*) FROM miniapp_grants').fetchone()[0]==0
    if phase=='shared_directory_sync':assert g._load()['dirty']
    else:assert g.path.read_bytes()==before
    with pytest.raises(PermissionError):
        GuardedMiniAppAdmission(p,g,clock=lambda:NOW)
    with pytest.raises(PermissionError):
        a.issue(*users[0])
