"""Test-only append evidence, avoiding quadratic full-snapshot rewrites.

A single synthetic broker owns the directory and all calls run in its event
loop. No resume/replay: an existing evidence stream makes the test fail.
The full effect ledger is independently compared before final publication.
This is observation evidence, not a replacement for actual SQLite receipts.
"""
import json
from itertools import zip_longest
from pathlib import Path

from tests.supervised_bridge_fixture import atomic


class ExtendedSoakEvidence:
    def __init__(self,root):
        self.root=Path(root)
        self.journal=self.root/'mixed-effects.jsonl'
        self.progress=self.root/'mixed-progress.json'
        self.request=self.root/'mixed-evidence-request'
        if self.progress.exists() or self.request.exists():
            raise ValueError('Existing mixed evidence')
        with self.journal.open('x'):pass
        self.written=0
        self.started=False
        self.final=False

    def report(self,counts):
        if 'mixed_phase_anchor' not in counts:
            atomic(self.root/'counts.json',counts)
            return
        effects=counts['mixed_effects']
        if len(effects)<self.written:raise ValueError('Effect evidence regressed')
        if len(effects)>self.written:
            with self.journal.open('a',encoding='ascii') as stream:
                for event in effects[self.written:]:
                    stream.write(json.dumps(event,ensure_ascii=True,allow_nan=False)+'\n')
            self.written=len(effects)
        if not self.started:
            atomic(self.root/'counts.json',counts)
            self.started=True
        # A completed snapshot may be read only after journal verification.
        if self.request.exists():
            with self.journal.open(encoding='ascii') as stream:
                missing=object()
                for line,event in zip_longest(stream,effects,fillvalue=missing):
                    if line is missing or event is missing or json.loads(line)!=event:
                        raise ValueError('Effect evidence journal mismatch')
            atomic(self.root/'counts.json',counts)
            self.final=True
        atomic(self.progress,{'mixed_emitted':counts['mixed_emitted'],
                              'effects':self.written,'final':self.final})
