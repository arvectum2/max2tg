"""One exact reviewed live mutation, two exclusive inherited peer channels.

Trusted launcher owns both peer identities and maintains broker quiescence
until independent controller verification and adoption. The broker endpoint
is held ONLY by the actual broker, not by the controller. No launch authority.
The independent retirement boundary must handle any ambiguity or peer stall.
"""
import re
import time

from app.generation_ledger import require
from app.kernel_observer import ReadOnlyNamespace, _binding, _receive, _send, _socket
from app.operator_pin_rotation import NamespaceHandle, _bounded_rotation_batch, frame, parse, request
from app.rotation_fence import RotationFence

LIMIT=4096


def _packet(binding,grant,phase):
    require(type(grant.get('nonce')) is str and re.fullmatch('[0-9a-f]{48}',grant['nonce']))
    return {'binding':_binding(binding),'grant':grant,'phase':phase}


def _check(value,expected):
    require(type(value) is dict and value==expected
            and type(value['grant']['version']) is int)


class LiveMutationOperator:
    """Trusted owner must retain the exact quiescence boundary until adoption."""
    def __init__(self,broker,controller,folder,namespace,current,replacement,*,operator_approved,verify_owned):
        require(operator_approved is True and type(namespace) is NamespaceHandle)
        _socket(broker);_socket(controller)
        require(broker.fileno()!=controller.fileno())
        self.broker=broker;self.controller=controller
        self.fence=None;self.used=False
        self.verify_owned=verify_owned
        self.deadline=time.monotonic()+min(5,current.remaining())
        try:
            self.binding=_binding(namespace.binding())
            require(verify_owned() is True)
            self.fence=RotationFence(folder,namespace)
            self.grant=request(self.fence.arm(current,replacement),current,replacement)
        except BaseException:
            self.close();raise

    def _check_live(self):
        require(time.monotonic()<self.deadline and self.verify_owned() is True)
        require(_binding(self.fence.namespace.binding())==self.binding)
        require(time.monotonic()<self.deadline)

    def serve_once(self):
        require(not self.used)
        self.used=True
        try:
            self._check_live()
            _check(_receive(self.broker,LIMIT),_packet(self.binding,self.grant,'QUIESCED'))
            self._check_live()
            _check(_receive(self.controller,LIMIT),_packet(self.binding,self.grant,'APPLY'))
            self._check_live()
            receipt=parse(self.fence.execute(frame(self.grant),before_apply=self._check_live))
            self._check_live()
            evidence=self.fence.inspect()
            require(evidence['state']=='KERNEL_VERIFIED' and evidence['matches']==['replacement'])
            self._check_live()
            # Controller still independently observes the actual replacement.
            # No receipt is sent to the broker by this operator.
            _send(self.controller,{'binding':self.binding,'receipt':receipt},LIMIT)
            return evidence
        finally:self.close()

    def close(self):
        self.used=True
        try:
            if self.fence is not None:self.fence.close()
        finally:
            self.broker.close();self.controller.close()


class BrokerQuiescencePermit:
    """Use only inside actual PinnedBroker.rotate verified_update callback.

    The trusted callback must keep admission closed until the controller has
    verified the replacement. The packet is not kernel attestation.
    """
    def __init__(self,sock,*,binding,current,replacement,nonce):
        _socket(sock)
        self.sock=sock
        self.expected=_packet(binding,request(nonce,current,replacement),'QUIESCED')
        self.used=False

    def send(self,broker,current,replacement):
        from app.pinned_broker import PinnedBroker
        require(not self.used)
        self.used=True
        try:
            require(type(broker) is PinnedBroker and broker._running and broker._rotating
                    and not broker._accepting and not broker.ready.is_set()
                    and not broker._dials and broker.pins==current
                    and request(self.expected['grant']['nonce'],current,replacement)==self.expected['grant'])
            broker._lifetime()
            require(not broker._stop.is_set() and
                    (broker._admission is None or broker._admission.is_set()))
            _send(self.sock,self.expected,LIMIT)
        finally:self.sock.close()


class ReviewedMutationNamespace(ReadOnlyNamespace):
    """Controller adapter: observe separately, mutate at most one fixed pair."""
    def __init__(self,observer,mutation,*,expected,current,replacement,nonce):
        super().__init__(observer,expected=expected)
        try:
            _socket(mutation)
            require(mutation.fileno()!=observer.fileno())
            self.mutation=mutation
            self.current=current;self.replacement=replacement
            self.grant=request(nonce,current,replacement)
            _packet(self.expected,self.grant,'APPLY')
            self.used=False
        except BaseException:
            mutation.close()
            super().close()
            raise

    def apply_reviewed(self,current,replacement,batch):
        self.check()
        try:
            require(not self.used and current==self.current and replacement==self.replacement)
            self.used=True
            # The wire never carries the batch, PID, TTL or IPs.
            _bounded_rotation_batch(current,replacement,batch,now=time.time())
            _send(self.mutation,_packet(self.expected,self.grant,'APPLY'),LIMIT)
            value=_receive(self.mutation,LIMIT)
            require(type(value) is dict and set(value)=={'binding','receipt'}
                    and _binding(value['binding'])==self.expected)
            receipt=value['receipt']
            require(type(receipt) is dict and set(receipt)=={'grant','result'})
            require(receipt['grant']==self.grant and type(receipt['grant']['version']) is int)
            result=receipt['result']
            require(type(result) is dict and result=={'verified':True,
                'pins':len(replacement.max_text)+len(replacement.telegram),
                'rotated':True,'live_launch_authorized':False}
                and result['verified'] is True and result['rotated'] is True
                and result['live_launch_authorized'] is False and type(result['pins']) is int)
        except BaseException:
            self.close();raise
        finally:self.mutation.close()

    def close(self):
        self.used=True
        try:self.mutation.close()
        finally:super().close()
