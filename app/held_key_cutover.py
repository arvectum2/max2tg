"""Atomic selection of a complete credential pair in a HELD placement plan.

Not a production deployment or a start/stop controller. Trusted caller must
exclude all deployment writers and independently prove stopped/no effects.
Only the original -> target -> rollback transition is allowed per record.
"""
from copy import deepcopy
import json
from pathlib import Path

from app.bound_key_generation import _locked,_pair,_evidence,_target,_unique
from app.coordinated_backup import _disjoint
from app.deployment_plan import build_plan,plan_digest,validate_bind_sources
from app.encrypted_storage import _read
from app.recovery_manifest import _private_dir,_file,_publish
from app.runtime_lock import RuntimeLock


class HeldKeyCutover:
    def __init__(self,root,*,deployment,image,sids,data,keys,backup,
                 state,source,parent,sid,old_key,new_key,name,evidence):
        self.root=_private_dir(root)
        self.args=(state,source,parent,sid,old_key,new_key)
        self.name=name;self.evidence=deepcopy(evidence)
        self.base=build_plan(deployment,image,sids,data=data,keys=keys,backup=backup)
        self.target=deepcopy(self.base)
        role='worker-'+sid
        mounts={m['target']:m for m in self.target['services'][role]['volumes']}
        state,source,parent=map(_private_dir,(state,source,parent))
        old_key,new_key=map(Path,(old_key,new_key))
        if (mounts['/state']['source']!=str(state) or mounts['/secret']['source']!=str(source)
                or mounts['/keys']['source']!=str(old_key.parent)):
            raise PermissionError('Original placement mismatch')
        dest=_private_dir(_target(parent,name))
        if not dest.is_relative_to(Path(data)) or not new_key.parent.is_relative_to(Path(keys)):
            raise PermissionError('Generation outside approved placement roots')
        mounts['/secret']['source']=str(dest)
        mounts['/keys']['source']=str(new_key.parent)
        _disjoint([self.root,Path(data),Path(keys),Path(backup)])
        validate_bind_sources(self.base);validate_bind_sources(self.target)
        self.path=self.root/'held-plan.json'

    def _record(self,phase):
        plan=self.target if phase=='TARGET' else self.base
        return {'phase':phase,'revision':{'ORIGINAL':1,'TARGET':2,'ROLLED_BACK':3}[phase],
                'plan':deepcopy(plan),'plan_sha256':plan_digest(plan),
                'pair_evidence':deepcopy(self.evidence),'live_launch_authorized':False}

    def inspect(self):
        raw=json.loads(_read(_file(self.root,'held-plan.json'),1024*1024),object_pairs_hook=_unique)
        if type(raw) is not dict or raw.get('phase') not in ('ORIGINAL','TARGET','ROLLED_BACK'):
            raise PermissionError('Invalid held selection')
        expected=self._record(raw['phase'])
        # Canonical JSON comparison avoids bool/int equivalence.
        if json.dumps(raw,sort_keys=True)!=json.dumps(expected,sort_keys=True):
            raise PermissionError('Held selection evidence mismatch')
        return raw

    def apply(self,action,*,expected_revision,operator_approved,verify_stopped,verify_no_effects):
        if (operator_approved is not True or type(expected_revision) is not int
                or action not in ('initialize','cutover','rollback')
                or not callable(verify_stopped) or not callable(verify_no_effects)):
            raise PermissionError('Explicit held selection required')
        lock=RuntimeLock(self.root/'selection.lock')
        try:
            with _locked(*self.args,operator_approved=True) as ctx:
                source,parent,old_key,new_key,old,new=ctx
                sid=self.args[3]
                if verify_stopped() is not True or verify_no_effects() is not True:
                    raise PermissionError('Stopped no-effect boundary unverified')
                before,values,viewer=_pair(source,sid,old_key)
                after,new_values,new_viewer=_pair(_private_dir(_target(parent,self.name)),sid,new_key)
                actual=_evidence(before,after,old,new)
                if (values,viewer)!=(new_values,new_viewer) or json.dumps(actual,sort_keys=True)!=json.dumps(self.evidence,sort_keys=True):
                    raise PermissionError('Generation evidence mismatch')
                validate_bind_sources(self.base);validate_bind_sources(self.target)
                if action=='initialize':
                    if expected_revision!=0 or self.path.exists() or self.path.is_symlink():
                        raise PermissionError('Selection already initialized')
                    phase='ORIGINAL'
                else:
                    current=self.inspect()
                    prior,phase=('ORIGINAL','TARGET') if action=='cutover' else ('TARGET','ROLLED_BACK')
                    if current['phase']!=prior or current['revision']!=expected_revision:
                        raise PermissionError('Stale or consumed selection')
                if verify_stopped() is not True or verify_no_effects() is not True:
                    raise PermissionError('Stopped no-effect boundary changed')
                record=self._record(phase)
                _publish(self.path,record)
                if self.inspect()!=record:raise PermissionError('Selection readback failed')
                return record
        finally:lock.close()
