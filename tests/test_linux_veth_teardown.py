import asyncio
import ssl
import subprocess

import pytest

from tests.linux_veth_fixture import echo_server


@pytest.mark.parametrize('mode',['idle_plain','idle_tls','unfinished_handshake'])
async def test_echo_teardown_with_open_peer(tmp_path,mode):
    ctx=None
    if mode!='idle_plain':
        cert=tmp_path/'cert.pem';key=tmp_path/'key.pem'
        subprocess.run(['openssl','req','-x509','-newkey','rsa:2048','-nodes',
                        '-days','1','-subj','/CN=localhost',
                        '-addext','subjectAltName=DNS:localhost','-keyout',str(key),
                        '-out',str(cert)],check=True,capture_output=True,timeout=10)
        ctx=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(cert,key)
    stop=asyncio.Event()
    ready=asyncio.get_running_loop().create_future()
    task=asyncio.create_task(echo_server(ctx,[('127.0.0.1',0)],stop=stop.wait,
                                         ready=lambda listeners:ready.set_result(listeners[0].sockets[0].getsockname()[1])))
    writer=None
    try:
        port=await asyncio.wait_for(ready,2)
        kwargs={}
        if mode=='idle_tls':
            client=ssl.create_default_context(cafile=str(cert))
            kwargs={'ssl':client,'server_hostname':'localhost'}
        reader,writer=await asyncio.open_connection('127.0.0.1',port,**kwargs)
        if mode!='unfinished_handshake':
            writer.write(b'confirmed');await writer.drain()
            assert await asyncio.wait_for(reader.readexactly(9),2)==b'confirmed'
        else:
            # TCP connected but TLS handshake deliberately never completed.
            await asyncio.sleep(.05)
        stop.set()
        await asyncio.wait_for(task,4)
        assert await asyncio.wait_for(reader.read(),2)==b''
    finally:
        stop.set()
        if writer is not None:writer.transport.abort()
        await asyncio.gather(task,return_exceptions=True)
