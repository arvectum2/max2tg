import json

import pytest

from tests.extended_soak_evidence import ExtendedSoakEvidence
from tests.synthetic_mixed_load import schedule,summarize


def state():
    return {'max':[],'tg':[],'auth':[1]*4,
            'mixed_phase_anchor':{'age_s':1,'span_s':1},
            'mixed_effects':[],'mixed_verified':{},'mixed_emitted':0}


def test_append_then_exact_final_snapshot(tmp_path):
    r=ExtendedSoakEvidence(tmp_path)
    c=state();r.report(c)
    initial=(tmp_path/'counts.json').read_bytes()
    for at,pairs in schedule(4,3):
        for i,j in pairs:
            c['max'].append([i,f'mixed-in-{i}-{j}'])
            c['tg'].append([-10000-i,f'mixed-out-{i}-{j}'])
            c['mixed_effects'] += [[f'mixed-{d}-{i}-{j}',.5,at+.5] for d in ('in','out')]
        c['mixed_emitted']=len(c['mixed_effects'])
        r.report(c)
    assert (tmp_path/'counts.json').read_bytes()==initial
    assert len(r.journal.read_text().splitlines())==312
    assert json.loads(r.progress.read_text())=={'mixed_emitted':312,'effects':312,'final':False}
    c['mixed_verified']={str(i):[35,125,215] for i in range(4)}
    r.request.touch()
    r.report(c)
    assert json.loads((tmp_path/'counts.json').read_text())==c
    assert json.loads(r.progress.read_text())=={'mixed_emitted':312,'effects':312,'final':True}
    samples=[{'at':t,'pending_in':0,'pending_out':0,'ready':4} for t in (35,45,125,135,215,225)]
    assert summarize(4,c['mixed_effects'],c['mixed_verified'],samples,cycles=3)['messages']==312
    with pytest.raises((ValueError,FileExistsError)):ExtendedSoakEvidence(tmp_path)


@pytest.mark.parametrize('fault',['missing','extra','changed'])
def test_corrupt_evidence_cannot_finalize(tmp_path,fault):
    r=ExtendedSoakEvidence(tmp_path);c=state();r.report(c)
    c['mixed_effects']=[['mixed-in-0-0',.5,1]]
    c['mixed_emitted']=1;r.report(c)
    row=r.journal.read_text()
    r.journal.write_text({'missing':'','extra':row+row,'changed':row.replace('0-0','0-1')}[fault])
    r.request.touch()
    with pytest.raises(ValueError,match='journal mismatch'):r.report(c)
    assert not json.loads(r.progress.read_text())['final']


def test_duplicate_evidence_not_suppressed(tmp_path):
    r=ExtendedSoakEvidence(tmp_path);c=state()
    c['mixed_effects']=[['mixed-in-0-0',.5,1]]*2
    c['mixed_emitted']=2;r.report(c);r.request.touch();r.report(c)
    assert len(r.journal.read_text().splitlines())==2
    assert len(json.loads((tmp_path/'counts.json').read_text())['mixed_effects'])==2
    with pytest.raises(ValueError,match='Missing or duplicate'):summarize(4,c['mixed_effects'],{},[])


def test_regression_and_existing_partial_journal_denied(tmp_path):
    r=ExtendedSoakEvidence(tmp_path);c=state()
    c['mixed_effects']=[['mixed-in-0-0',.5,1]]
    r.report(c);c['mixed_effects'].clear()
    with pytest.raises(ValueError,match='regressed'):r.report(c)
    r.progress.unlink()
    with pytest.raises(FileExistsError):ExtendedSoakEvidence(tmp_path)


def test_full_day_effect_journal_cardinality(tmp_path):
    r=ExtendedSoakEvidence(tmp_path);c=state();r.report(c)
    initial=(tmp_path/'counts.json').read_bytes()
    for k,(at,pairs) in enumerate(schedule(4,960)):
        for i,j in pairs:
            c['max'].append([i,f'mixed-in-{i}-{j}'])
            c['tg'].append([-10000-i,f'mixed-out-{i}-{j}'])
            c['mixed_effects'] += [[f'mixed-{d}-{i}-{j}',.5,at+.5] for d in ('in','out')]
        c['mixed_emitted']=len(c['mixed_effects'])
        if k%100==0:r.report(c)
    r.report(c)
    assert len(c['mixed_effects'])==99840
    assert (tmp_path/'counts.json').read_bytes()==initial
    assert r.journal.stat().st_size<8*1024*1024
    r.request.touch();r.report(c)
    assert json.loads((tmp_path/'counts.json').read_text())==c
    assert json.loads(r.progress.read_text())=={'mixed_emitted':99840,'effects':99840,'final':True}
