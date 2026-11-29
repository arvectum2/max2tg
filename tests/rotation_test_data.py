"""Shared synthetic ruleset and rotation test doubles; no pytest dependency."""
import time
from copy import deepcopy
from app.egress_policy import EgressDenied
from app.linux_egress_policy import BrokerPins
from app.operator_pin_rotation import RotationGrant

def sample():
    base={'family':'inet','table':'m2tg_egress'};counter={'counter':{'packets':2,'bytes':100}};drop=[counter,{'drop':None}]
    def match(proto,field,right):return {'match':{'op':'==','left':{'payload':{'protocol':proto,'field':field}},'right':right}}
    def rule(chain,expr,handle):return {'rule':dict(base,chain=chain,expr=expr,handle=handle)}
    return {'nftables':[{'metainfo':{'json_schema_version':1}}, {'table':{'family':'inet','name':'m2tg_egress','handle':1}},*[{'chain':dict(base,name=n,type='filter',hook=n,prio=0,policy='drop',handle=i+1)} for i,n in enumerate(('output','input','forward'))],{'set':dict(base,name='api_ipv4',type='ipv4_addr',flags=['timeout'],handle=4,elem=[{'elem':{'val':ip,'timeout':60,'expires':55}} for ip in ('8.8.8.8','9.9.9.9')])},rule('output',[match('ip','daddr','@api_ipv4'),match('tcp','dport',443),{'match':{'op':'==','left':{'ct':{'key':'state'}},'right':{'set':['established','new']}}},counter,{'accept':None}],6),rule('output',drop,7),rule('input',[match('ip','saddr','@api_ipv4'),match('tcp','sport',443),{'match':{'op':'in','left':{'ct':{'key':'state'}},'right':'established'}},counter,{'accept':None}],8),rule('input',drop,9),rule('forward',drop,10)]}


class Namespace:
    def __init__(self, old, new):
        self.old=old;self.new=new;self.calls=[];self.changed=False;self.fail=False
    def check(self):
        if self.fail:raise EgressDenied('Identity changed')
    def observe(self):
        self.check()
        p=self.new if self.changed else self.old
        v=deepcopy(sample())
        v['nftables'][5]['set']['elem']=[
            {'elem':{'val':ip,'timeout':p.remaining(),'expires':p.remaining()-2}}
            for ip in p.max_text+p.telegram]
        return v
    def apply_reviewed(self,old,new,batch):
        self.check()
        assert old==self.old and new==self.new
        self.calls.append(batch);self.changed=True


def fixture():
    now=int(time.time())
    old=BrokerPins.parse({'max-text':['8.8.8.8'],'telegram':['9.9.9.9'],'expires_at':now+60})
    new=BrokerPins.parse({'max-text':['1.1.1.1'],'telegram':['9.9.9.9'],'expires_at':now+120})
    ns=Namespace(old,new)
    return ns, RotationGrant(ns,old,new),old,new
