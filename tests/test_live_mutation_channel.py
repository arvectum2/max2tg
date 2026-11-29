import asyncio
import socket
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from app.egress_policy import EgressDenied
from app.kernel_observer import _send
from app.live_mutation_channel import LiveMutationOperator, BrokerQuiescencePermit, ReviewedMutationNamespace
from app.linux_pin_rotation import rotation_batch
from app.operator_pin_rotation import NamespaceHandle
from app.pinned_broker import PinnedBroker
from app.rotation_fence import RotationFence
from tests.rotation_test_data import fixture

BINDING={'boot':'12345678-1234-1234-1234-123456789abc','pid':42,'start':10,'namespace':[1,2]}


@unittest.skipUnless(sys.platform=='linux','Linux Unix seqpacket required')
class LiveMutationTests(unittest.TestCase):
    def setUp(self):
        self.dir=tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root=Path(self.dir.name)
        original,_,self.old,self.new=fixture()
        self.original=original
        ns=NamespaceHandle.__new__(NamespaceHandle)
        ns.binding=lambda:dict(BINDING)
        ns.check=original.check
        ns.observe=original.observe
        ns.apply_reviewed=original.apply_reviewed
        self.ns=ns
        self.owned=True
        self.b,self.bp=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.c,self.cp=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.o,self.op=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        for sock in (self.b,self.bp,self.c,self.cp,self.o,self.op):self.addCleanup(sock.close)
        self.operator=LiveMutationOperator(self.b,self.c,self.root,ns,self.old,self.new,
            operator_approved=True,verify_owned=lambda:self.owned)
        self.addCleanup(self.operator.close)
        self.permit=BrokerQuiescencePermit(self.bp,binding=BINDING,current=self.old,
            replacement=self.new,nonce=self.operator.grant['nonce'])
        self.adapter=ReviewedMutationNamespace(self.op,self.cp,expected=BINDING,current=self.old,
            replacement=self.new,nonce=self.operator.grant['nonce'])
        self.addCleanup(self.adapter.close)

    def evidence(self,state,match):
        with RotationFence(self.root,self.ns) as f:
            self.assertEqual(f.inspect()['state'],state)
            self.assertEqual(f.inspect()['matches'],[match])
            with self.assertRaises(EgressDenied):f.arm(self.old,self.new)

    def test_exact_two_peer_transition(self):
        out=[]
        def serve():
            out.append(self.operator.serve_once())
        t=threading.Thread(target=serve);t.start()
        _send(self.bp,self.permit.expected,4096)
        self.adapter.apply_reviewed(self.old,self.new,rotation_batch(self.old,self.new,now=time.time()))
        t.join(3);self.assertFalse(t.is_alive())
        self.assertEqual(len(out),1)
        self.assertEqual(len(self.original.calls),1)
        with self.assertRaises(EgressDenied):self.operator.serve_once()
        with self.assertRaises(EgressDenied):self.adapter.apply_reviewed(self.old,self.new,'')
        self.evidence('KERNEL_VERIFIED','replacement')

    def test_missing_broker_proof_never_mutates(self):
        self.bp.close()
        _send(self.cp,dict(self.permit.expected,phase='APPLY'),4096)
        with self.assertRaises(EgressDenied):self.operator.serve_once()
        self.assertFalse(self.original.calls)
        self.evidence('ARMED','current')

    def test_foreign_controller_grant_never_mutates(self):
        _send(self.bp,self.permit.expected,4096)
        _send(self.cp,dict(self.permit.expected,phase='APPLY',grant=dict(self.operator.grant,nonce='0'*48)),4096)
        with self.assertRaises(EgressDenied):self.operator.serve_once()
        self.assertFalse(self.original.calls)
        self.evidence('ARMED','current')

    def test_deadline_and_lost_ownership(self):
        self.operator.deadline=time.monotonic()-1
        with self.assertRaises(EgressDenied):self.operator.serve_once()
        self.assertFalse(self.original.calls)
        self.evidence('ARMED','current')

    def test_ownership_lost_before_apply(self):
        _send(self.bp,self.permit.expected,4096)
        _send(self.cp,dict(self.permit.expected,phase='APPLY'),4096)
        self.owned=False
        with self.assertRaises(EgressDenied):self.operator.serve_once()
        self.assertFalse(self.original.calls)
        self.evidence('ARMED','current')

    def test_ownership_lost_at_actual_apply_boundary(self):
        _send(self.bp,self.permit.expected,4096)
        _send(self.cp,dict(self.permit.expected,phase='APPLY'),4096)
        checks=[]
        def owned():
            checks.append(True)
            return len(checks)<4
        self.operator.verify_owned=owned
        with self.assertRaises(EgressDenied):self.operator.serve_once()
        self.assertEqual(len(checks),4)
        self.assertFalse(self.original.calls)
        self.evidence('IN_FLIGHT','current')

    def test_lost_controller_receipt_never_rearms(self):
        _send(self.bp,self.permit.expected,4096)
        _send(self.cp,dict(self.permit.expected,phase='APPLY'),4096)
        self.cp.close()
        with self.assertRaises(OSError):self.operator.serve_once()
        self.assertEqual(len(self.original.calls),1)
        self.evidence('KERNEL_VERIFIED','replacement')

    def test_wrong_local_batch_fences_adapter(self):
        with self.assertRaises(EgressDenied):self.adapter.apply_reviewed(self.old,self.new,'arbitrary')
        self.assertTrue(self.adapter.failed)
        self.assertEqual(self.c.recv(128),b'')
        self.assertFalse(self.original.calls)

    def test_broker_cannot_send_before_service(self):
        async def check():
            channels={k:self.root/k for k in ('a'*24,'telegram')}
            for p in channels.values():p.mkdir(mode=0o700)
            broker=PinnedBroker(self.old,channels)
            with self.assertRaises(EgressDenied):self.permit.send(broker,self.old,self.new)
            self.assertEqual(self.b.recv(128),b'')
        asyncio.run(check())


if __name__=='__main__':unittest.main()
