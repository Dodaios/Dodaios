"""Exercise the actual WebSocket connector without accounts or remote services."""

import asyncio
import socket

import pytest

from dodaios.plugins.realtime import _live_transport as transport


@pytest.mark.asyncio
async def test_live_connector_accepts_a_preconnected_socket():
    from websockets.asyncio.client import connect
    from websockets.asyncio.server import serve

    async def echo(connection):
        await connection.send(await connection.recv())

    async with serve(echo, "127.0.0.1", 0) as server:
        address = server.sockets[0].getsockname()
        with socket.socket() as sock:
            sock.setblocking(False)
            await asyncio.get_running_loop().sock_connect(sock, address)
            options = transport.websocket_connect_kwargs(connect, sock=sock)
            assert options["sock"] is sock
            assert "proxy" not in options  # websockets 13 and 14 forward it to asyncio
            async with connect(
                f"ws://127.0.0.1:{address[1]}",
                **transport.startup_websocket_options(lambda _: None),
                **options,
            ) as client:
                await client.send("ready")
                assert await asyncio.wait_for(client.recv(), 3) == "ready"


@pytest.mark.asyncio
async def test_hangup_during_tcp_preparation_cancels_the_caller():
    pending = asyncio.create_task(asyncio.sleep(60))
    holder = transport.PreparedTcpSocket(pending)
    try:
        waiter = asyncio.create_task(holder.take(wait_s=5))
        await asyncio.sleep(0)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
    finally:
        holder.close_if_unused()
        await asyncio.gather(pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_wss_proxy_keeps_control_connections_on_the_normal_connector(monkeypatch):
    from dodaios.core import tcp_prestage

    for name in tcp_prestage._PROXY_ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("wss_proxy", "http://127.0.0.1:8888")
    async with transport.preparing_tcp_socket("127.0.0.1") as holder:
        assert holder._task is None


@pytest.mark.parametrize("scheme", ["https", "socks", "wss"])
def test_system_proxy_defers_tcp_to_the_websocket_connector(monkeypatch, scheme):
    from dodaios.core import tcp_prestage

    monkeypatch.setattr("urllib.request.getproxies", lambda: {scheme: "http://127.0.0.1:8888"})
    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("direct TCP"))
    with pytest.raises(OSError, match="proxy selection"):
        tcp_prestage.open_tcp_socket_sync("127.0.0.1", 443)
