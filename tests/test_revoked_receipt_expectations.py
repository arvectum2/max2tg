import hashlib
import json

import pytest

from tests.revoked_receipt_expectations import expected_pending


def evidence(early=False):
    worker=[];central=[]
    for i,(name,status) in enumerate((('outgoing-0','SENT'),('crash-out-0-0','UNKNOWN'),
                                     ('fault-out-0-0','SENT'),('fault-out-0-1','BLOCKED'))):
        mid=str(i)
        key='max:'+hashlib.sha256(json.dumps(['42',mid],separators=(',',':')).encode()).hexdigest()
        tid=i+100 if status=='SENT' else None
        c={'text':name,'source_key':key,'max_chat_id':'42','status':status,'telegram_id':tid,
           'session_id':'sid','tg_chat_id':'-10000','thread_id':77}
        pending=i==3 or i==2 and not early
        w={'text':name,'source_key':key,'max_chat_id':'42','max_message_id':mid,
           'status':'ACCEPTED' if pending else status,'telegram_id':None if pending else tid,
           'submission_attempted':1,'receipt_seq':i+1 if tid is not None and not pending else 0}
        worker.append(w);central.append(c)
    return worker,central


@pytest.mark.parametrize('early',[False,True])
def test_exact_online_receipt_or_pending_offline_repair(early):
    w,c=evidence(early)
    assert expected_pending(w,c,'sid')=={'SENT':int(not early),'BLOCKED':1,'UNKNOWN':0,'unresolved':0}


@pytest.mark.parametrize('field,value',[('telegram_id',999),('source_key','max:wrong'),
    ('status','UNKNOWN'),('max_chat_id','43'),('receipt_seq',0),('submission_attempted',0)])
def test_reject_wrong_online_receipt(field,value):
    w,c=evidence(True);w[2][field]=value
    with pytest.raises(AssertionError):expected_pending(w,c,'sid')


@pytest.mark.parametrize('field,value',[('session_id','foreign'),('thread_id',78),('tg_chat_id','-10001'),('status','SENT')])
def test_reject_wrong_blocked_central_evidence(field,value):
    w,c=evidence();c[3][field]=value
    with pytest.raises(AssertionError):expected_pending(w,c,'sid')

def test_final_exact_reconciled_state():
    w,c=evidence(True);w[3]['status']='BLOCKED'
    assert expected_pending(w,c,'sid',require_pending=False)=={'SENT':0,'BLOCKED':0,'UNKNOWN':0,'unresolved':0}
    with pytest.raises(AssertionError):expected_pending(w,c,'sid')
