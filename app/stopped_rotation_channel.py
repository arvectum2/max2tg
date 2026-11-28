"""One reviewed stopped-broker transition over an exclusive Linux socketpair.

Trusted external owner must prevent starts/migration throughout the operation.
No command RPC, live rotation, arbitrary namespace or automatic retry.
The observer channel remains read-only. Both endpoints are one-shot.
"""
from app.egress_policy import EgressDenied
from app.generation_ledger import require
from app.kernel_observer import _binding, _receive, _send, _socket
from app.operator_pin_rotation import NamespaceHandle, frame, parse, request
from app.rotation_fence import RotationFence

LIMIT=4096


class StoppedRotationServer:
    def __init__(self,sock,folder,namespace,current,replacement,*,operator_approved,verify_stopped):
        require(operator_approved is True and type(namespace) is NamespaceHandle)
        _socket(sock)
        self.sock=sock
        self.used=False
        self.verify_stopped=verify_stopped
        self.fence=None
        try:
            self.binding=_binding(namespace.binding())
            self.fence=RotationFence(folder,namespace)
            require(verify_stopped() is True)
            nonce=self.fence.arm(current,replacement)
            self.expected=request(nonce,current,replacement)
        except BaseException:
            self.close()
            raise

    def serve_once(self):
        require(not self.used)
        self.used=True
        try:
            value=_receive(self.sock,LIMIT)
            require(type(value) is dict and set(value)=={'binding','grant'}
                    and _binding(value['binding'])==self.binding
                    and value['grant']==self.expected
                    and type(value['grant']['version']) is int)
            require(self.verify_stopped() is True)
            require(_binding(self.fence.namespace.binding())==self.binding)
            # The fence independently builds the allowed transaction and
            # persists IN_FLIGHT before touching its held namespace.
            receipt=parse(self.fence.execute(frame(self.expected)))
            require(self.verify_stopped() is True)
            evidence=self.fence.inspect()
            require(evidence['state']=='KERNEL_VERIFIED' and evidence['matches']==['replacement'])
            _send(self.sock,{'binding':self.binding,'receipt':receipt},LIMIT)
            return evidence
        finally:
            # No retry, even if receipt delivery or verification failed.
            self.close()

    def close(self):
        self.used=True
        try:
            if self.fence is not None:self.fence.close()
        finally:self.sock.close()


class StoppedRotationClient:
    def __init__(self,sock,*,expected,current,replacement,nonce):
        _socket(sock)
        self.sock=sock
        self.binding=_binding(expected)
        self.expected=request(nonce,current,replacement)
        self.pins=len(replacement.max_text)+len(replacement.telegram)
        self.used=False

    def execute(self):
        require(not self.used)
        self.used=True
        try:
            _send(self.sock,{'binding':self.binding,'grant':self.expected},LIMIT)
            value=_receive(self.sock,LIMIT)
            require(type(value) is dict and set(value)=={'binding','receipt'}
                    and _binding(value['binding'])==self.binding)
            receipt=value['receipt']
            require(type(receipt) is dict and set(receipt)=={'grant','result'}
                    and receipt['grant']==self.expected
                    and type(receipt['grant']['version']) is int)
            result=receipt['result']
            require(type(result) is dict and result=={'verified':True,'pins':self.pins,
                    'rotated':True,'live_launch_authorized':False}
                    and result['verified'] is True and result['rotated'] is True
                    and result['live_launch_authorized'] is False
                    and type(result['pins']) is int)
            return dict(result,automatic_retry=False)
        except Exception as exc:
            raise EgressDenied('Stopped rotation unverified; reconcile without retry') from exc
        finally:self.close()

    def close(self):
        self.used=True
        self.sock.close()
