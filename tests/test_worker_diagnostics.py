from types import SimpleNamespace as NS

import pytest

from app.worker_diagnostics import observe
from app.telegram_ipc import worker_diagnostic, ensure_ipc_key
from app.isolated_worker_runtime import IsolatedWorkerRuntime
from app.shared_gateway_runtime import SharedGatewayRuntime
from tests.test_isolated_worker import shared_setup  # noqa: F401
from tests.test_shared_runtime import bot
from tests.shared_runtime_child import SyntheticMax


@pytest.mark.parametrize("auth,closed,required,rx,expected", [
    (True,False,False,99.,"AUTHORIZED_RECENT_RX"),
    (True,False,False,-141.,"AUTHORIZED_STALE_RX"),
    (True,False,False,101.,"UNKNOWN"),
    (True,False,False,None,"UNKNOWN"),
    (False,False,False,99.,"UNKNOWN"),
    (True,True,False,99.,"DISCONNECTED"),
    (False,True,True,None,"AUTH_REQUIRED"),
])
def test_observation(auth,closed,required,rx,expected):
    c=NS(_authorized=auth,_ws=NS(closed=closed),_auth_required=required,_last_rx_monotonic=rx)
    assert observe(c,clock=lambda:100.)==expected


async def test_signed_worker_query_and_cross_tenant(shared_setup):  # noqa: F811
    import time
    reg,plane,old,_,sessions=shared_setup
    old.close()
    sid,actor,forum=sessions[0]
    other,other_actor,_=sessions[1]
    channel=reg.root.parent/'diagchannel';channel.mkdir(mode=0o700)
    state=reg.root.parent/'diagstate';state.mkdir(mode=0o700)
    key=ensure_ipc_key(reg,sid).read_bytes()
    keyfile=state/'key';keyfile.write_bytes(key);keyfile.chmod(0o600)
    g=SharedGatewayRuntime(reg,bot(),channels={sid:channel})
    await g.start()
    client=SyntheticMax()
    client._ws=NS(closed=False)
    client._authorized=True
    client._auth_required=False
    client._last_rx_monotonic=time.monotonic()
    w=IsolatedWorkerRuntime(sid,state,channel,keyfile,forum,actor,client,diagnostics=True)
    try:
        await w.start()
        path=channel/'ingress.sock'
        assert await worker_diagnostic(sid,actor,path,key)=='AUTHORIZED_RECENT_RX'
        for badsid,badactor,badkey in (
            (sid,other_actor,key),(other,actor,key),(sid,actor,b'x'*32),
        ):
            with pytest.raises((EOFError,OSError,ValueError)):
                await worker_diagnostic(badsid,badactor,path,badkey)
        client._auth_required=True
        assert await worker_diagnostic(sid,actor,path,key)=='AUTH_REQUIRED'
        w.server.diagnostic=None
        with pytest.raises((EOFError,OSError,ValueError)):
            await worker_diagnostic(sid,actor,path,key)
    finally:
        await w.close()
        await g.close()


async def test_wrong_nonce_response_rejected(tmp_path):
    import asyncio
    from app.telegram_ipc import _diagnostic_key, _read_frame, _signed, _write_frame
    import tempfile
    from pathlib import Path
    key=b'x'*32
    sid='a'*32
    async def fake(reader,writer):
        try:
            await _read_frame(reader)
            await _write_frame(writer,_signed({"session_id":sid,"nonce":"0"*32,
                "state":"AUTHORIZED_RECENT_RX"},_diagnostic_key(key,b"response")))
        finally:
            writer.close()
            await writer.wait_closed()
    with tempfile.TemporaryDirectory(prefix='m2nonce-',dir='/tmp') as folder:
        path=Path(folder)/'s'
        server=await asyncio.start_unix_server(fake,path=str(path))
        try:
            with pytest.raises(ValueError,match='Invalid diagnostic response'):
                await worker_diagnostic(sid,101,path,key)
        finally:
            server.close()
            await server.wait_closed()
