import socket
import sys
import threading
import unittest

from app.egress_policy import EgressDenied
from app.kernel_observer import KernelObserver, ReadOnlyNamespace, _receive, _send
from app.operator_pin_rotation import NamespaceHandle

BINDING={'boot':'12345678-1234-1234-1234-123456789abc','pid':42,'start':10,'namespace':[1,2]}


def namespace():
    ns=NamespaceHandle.__new__(NamespaceHandle)
    ns.binding=lambda:dict(BINDING)
    ns.observe=lambda:{'nftables':[]}
    return ns


@unittest.skipUnless(sys.platform=='linux','Linux Unix seqpacket required')
class KernelObserverTests(unittest.TestCase):
    def setUp(self):
        self.a,self.b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)

    def test_fresh_read_only_snapshot(self):
        client=ReadOnlyNamespace(self.a,expected=BINDING)
        server=KernelObserver(self.b,namespace())
        t=threading.Thread(target=server.once)
        t.start()
        self.assertEqual(client.observe(),{'nftables':[]})
        t.join(2);self.assertFalse(t.is_alive())
        self.assertFalse(server.failed)
        with self.assertRaises(EgressDenied):client.apply_reviewed(None,None,None)
        with self.assertRaises(EgressDenied):client.observe()

    def _bad_request(self,data):
        ns=namespace()
        seen=[]
        ns.observe=lambda:seen.append(True)
        server=KernelObserver(self.b,ns)
        self.a.send(data)
        with self.assertRaises((EgressDenied,ValueError)):server.once()
        self.assertFalse(seen)
        self.assertTrue(server.failed)

    def test_command_denied(self):self._bad_request(b'{"op":"run","nonce":"x"}')
    def test_extra_denied(self):self._bad_request(b'{"op":"observe","nonce":"x","pid":1}')
    def test_oversize_denied(self):self._bad_request(b'x'*129)
    def test_duplicate_denied(self):self._bad_request(b'{"op":"observe","op":"observe","nonce":"x"}')

    def _bad_response(self,mode):
        def reply():
            req=_receive(self.b,128)
            if mode=='eof':self.b.close();return
            if mode=='truncated':self.b.send(b'x'*65537);return
            _send(self.b,{'nonce':'x' if mode=='nonce' else req['nonce'],
                         'binding':dict(BINDING,pid=43) if mode=='binding' else BINDING,
                         'rules':{'nftables':[]}},65536)
        c=ReadOnlyNamespace(self.a,expected=BINDING)
        t=threading.Thread(target=reply);t.start()
        with self.assertRaises(EgressDenied):c.observe()
        t.join(2);self.assertFalse(t.is_alive())
        with self.assertRaises(EgressDenied):c.observe()

    def test_nonce_denied(self):self._bad_response('nonce')
    def test_binding_denied(self):self._bad_response('binding')
    def test_truncated_denied(self):self._bad_response('truncated')
    def test_eof_denied(self):self._bad_response('eof')

    def test_binding_checked_again_after_observation(self):
        ns=namespace()
        s=KernelObserver(self.b,ns)
        def changed():
            ns.binding=lambda:dict(BINDING,pid=43)
            return {'nftables':[]}
        ns.observe=changed
        _send(self.a,{'op':'observe','nonce':'a'*48},128)
        with self.assertRaises(EgressDenied):s.once()
        self.assertTrue(s.failed)

    def test_missing_response_fences_client(self):
        c=ReadOnlyNamespace(self.a,expected=BINDING)
        with self.assertRaises(EgressDenied):c.observe()
        self.assertTrue(c.failed)

if __name__=='__main__':unittest.main()
