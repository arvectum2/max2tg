import array
import json
import os
import socket
import sys
import time
import unittest

from tests.linux_joint_cohort_fixture import receive, transfer, peer

BINDING={'boot':'12345678-1234-1234-1234-123456789abc','pid':42,'start':10,'namespace':[1,2]}


@unittest.skipUnless(sys.platform=='linux','Linux descriptor transfer required')
class JointBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.a,self.b=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.left,self.right=socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        for sock in (self.a,self.b,self.left,self.right):self.addCleanup(sock.close)
        self.expiry=int(time.time())+30

    def test_exact_inherited_endpoint(self):
        self.assertEqual(peer(self.a),(os.getpid(),os.getuid(),os.getgid()))
        transfer(self.a,self.right,BINDING,self.expiry)
        endpoint,binding,expiry=receive(self.b)
        with endpoint:
            self.assertFalse(os.get_inheritable(endpoint.fileno()))
            self.assertEqual((binding,expiry),(BINDING,self.expiry))
            self.right.close()
            self.left.send(b'probe')
            self.assertEqual(endpoint.recv(16),b'probe')

    def bad(self,data,fds):
        count=len(os.listdir('/proc/self/fd'))
        ancillary=[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array('i',fds))] if fds else []
        self.a.sendmsg([data],ancillary)
        with self.assertRaises((AssertionError,ValueError,OSError)):receive(self.b)
        self.assertEqual(len(os.listdir('/proc/self/fd')),count)

    def payload(self,**extra):
        return json.dumps(dict(binding=BINDING,expiry=self.expiry,**extra)).encode('ascii')

    def test_extra_descriptor_denied_and_closed(self):
        self.bad(self.payload(),[self.left.fileno(),self.right.fileno()])

    def test_extra_field_denied_and_closed(self):
        self.bad(self.payload(command='observe'),[self.right.fileno()])

    def test_missing_descriptor_denied(self):
        self.bad(self.payload(),[])

    def test_truncated_packet_denied_and_closed(self):
        self.bad(b'x'*1025,[self.right.fileno()])

    def test_wrong_socket_type_denied_and_closed(self):
        left,right=socket.socketpair()
        with left,right:self.bad(self.payload(),[right.fileno()])


if __name__=='__main__':unittest.main()
