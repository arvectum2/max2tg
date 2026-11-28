"""Bounded read-only snapshot channel for a trusted isolated namespace.

The owner supplies an exclusive connected Unix seqpacket pair, exact reviewed
binding and a live NamespaceHandle. No discovery, mutation or launch authority.
A controller using this adapter may verify progress but may not rotate rules.
"""
import json
import re
import secrets
import socket

from app.egress_policy import EgressDenied
from app.generation_ledger import require
from app.operator_pin_rotation import NamespaceHandle

LIMIT=65536


def _binding(value):
    require(type(value) is dict and set(value)=={'boot','pid','start','namespace'}
            and type(value['boot']) is str and re.fullmatch('[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',value['boot'])
            and type(value['pid']) is int and value['pid']>1
            and type(value['start']) is int and value['start']>0
            and type(value['namespace']) is list and len(value['namespace'])==2
            and all(type(x) is int and x>0 for x in value['namespace']))
    return dict(value,namespace=list(value['namespace']))


def _socket(sock):
    require(type(sock) is socket.socket and sock.family==socket.AF_UNIX
            and sock.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_SEQPACKET
            and sock.fileno()>2)
    sock.getpeername()
    sock.settimeout(1)


def _receive(sock,limit):
    data,ancillary,flags,_=sock.recvmsg(limit)
    require(data and not ancillary and not flags&(socket.MSG_TRUNC|socket.MSG_CTRUNC))
    def unique(pairs):
        result={}
        for k,v in pairs:
            require(k not in result)
            result[k]=v
        return result
    return json.loads(data.decode('ascii'),object_pairs_hook=unique)


def _send(sock,value,limit):
    data=json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')
    require(0<len(data)<=limit and sock.send(data)==len(data))


class ReadOnlyNamespace:
    def __init__(self,sock,*,expected):
        _socket(sock)
        self.sock=sock
        self.expected=_binding(expected)
        self.failed=False

    def check(self):
        require(not self.failed and self.sock.fileno()>2)

    def binding(self):
        self.check()
        return _binding(self.expected)

    def observe(self):
        self.check()
        nonce=secrets.token_hex(24)
        try:
            _send(self.sock,{'op':'observe','nonce':nonce},128)
            value=_receive(self.sock,LIMIT)
            require(type(value) is dict and set(value)=={'nonce','binding','rules'}
                    and value['nonce']==nonce and _binding(value['binding'])==self.expected
                    and type(value['rules']) is dict and set(value['rules'])=={'nftables'})
            return value['rules']
        except Exception as exc:
            self.failed=True
            self.sock.close()
            raise EgressDenied('Kernel observation unavailable') from exc

    def apply_reviewed(self,*_):
        self.failed=True
        self.sock.close()
        raise EgressDenied('Read-only namespace cannot mutate')

    def close(self):
        self.failed=True
        self.sock.close()


class KernelObserver:
    def __init__(self,sock,namespace):
        require(type(namespace) is NamespaceHandle)
        _socket(sock)
        self.sock=sock
        self.namespace=namespace
        self.expected=_binding(namespace.binding())
        self.failed=False

    def once(self):
        require(not self.failed)
        try:
            request=_receive(self.sock,128)
            require(type(request) is dict and set(request)=={'op','nonce'}
                    and request['op']=='observe' and type(request['nonce']) is str
                    and re.fullmatch('[0-9a-f]{48}',request['nonce']))
            require(_binding(self.namespace.binding())==self.expected)
            observed=self.namespace.observe()
            require(_binding(self.namespace.binding())==self.expected)
            _send(self.sock,{'nonce':request['nonce'],'binding':self.expected,'rules':observed},LIMIT)
        except Exception:
            self.failed=True
            self.sock.close()
            raise

    def close(self):
        self.failed=True
        self.sock.close()
