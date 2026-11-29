"""Exact synthetic receipt evidence independent of online receipt timing."""
import hashlib
import json


def expected_pending(worker,central,sid,*,require_pending=True):
    statuses={'outgoing-0':'SENT','crash-out-0-0':'UNKNOWN',
              'fault-out-0-0':'SENT','fault-out-0-1':'BLOCKED'}
    local={r['text']:r for r in worker}
    remote={r['text']:r for r in central}
    assert len(worker)==len(central)==4 and set(local)==set(remote)==set(statuses)
    pending={'SENT':0,'BLOCKED':0,'UNKNOWN':0,'unresolved':0}
    for name,status in statuses.items():
        w,c=local[name],remote[name]
        key='max:'+hashlib.sha256(json.dumps(['42',w['max_message_id']],separators=(',',':')).encode()).hexdigest()
        assert w['source_key']==c['source_key']==key
        assert w['max_chat_id']==c['max_chat_id']=='42'
        assert c['session_id']==sid and c['tg_chat_id']=='-10000' and c['thread_id']==77
        assert w['submission_attempted']==1
        assert c['status']==status
        tid=c['telegram_id']
        assert (type(tid) is int and tid>0) if status=='SENT' else tid is None
        if name in ('fault-out-0-0','fault-out-0-1') and w['status']=='ACCEPTED':
            assert w['telegram_id'] is None and w['receipt_seq']==0
            pending[status]+=1
        else:
            assert w['status']==status and w['telegram_id']==tid
            assert w['receipt_seq']>0 if status=='SENT' else w['receipt_seq']==0
    # This scenario specifically exercises stopped repair of the blocked
    # successor. If it was already acknowledged, require another rehearsal.
    if require_pending:assert local['fault-out-0-1']['status']=='ACCEPTED'
    return pending
