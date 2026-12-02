"""Public-only CONNECT policy and socket lifecycle regression coverage."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import pytest

from hostpilot.sandbox.stdio_egress import EgressDenied, UnixSocketEgressBroker

PUBLIC = ["93.184.215.14", "2606:4700:4700::1111"]
DENIED = [
    "127.0.0.1",
    "10.0.0.1",
    "172.16.0.1",
    "192.168.1.1",
    "169.254.1.1",
    "169.254.169.254",
    "168.63.129.16",  # Azure platform virtual IP, not an Internet destination.
    "192.88.99.1",  # Deprecated 6to4 relay anycast.
    "100.64.0.1",
    "198.18.0.1",
    "0.0.0.0",
    "224.0.0.1",
    "240.0.0.1",
    "192.0.2.1",
    "::",
    "::1",
    "fc00::1",
    "fe80::1",
    "ff02::1",
    "fd00:ec2::254",
    "::ffff:127.0.0.1",
    "2001:db8::1",
    "2001:20::1",  # ORCHID identifiers have no public route.
    "3fff::1",  # Documentation prefix, including on older Python versions.
    "2002:7f00:1::",
]


def answers(addresses, port):
    return [
        (
            socket.AF_INET6 if ":" in ip else socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            (ip, port, 0, 0) if ":" in ip else (ip, port),
        )
        for ip in addresses
    ]


@pytest.mark.parametrize("ip", PUBLIC)
def test_public_addresses_are_validated_and_pinned(tmp_path, monkeypatch, ip):
    async def scenario():
        async def resolve(*args, **kwargs):
            return answers([ip], 443)

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        broker = UnixSocketEgressBroker(tmp_path / "broker.sock")
        assert await broker.resolve_target("public.example:443") == ((ip, 443),)

    asyncio.run(scenario())


@pytest.mark.parametrize("ip", DENIED)
def test_nonpublic_dns_answers_are_denied(tmp_path, monkeypatch, ip):
    async def scenario():
        async def resolve(*args, **kwargs):
            return answers([ip], 443)

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        with pytest.raises(EgressDenied):
            await UnixSocketEgressBroker(tmp_path / "broker.sock").resolve_target("x.example:443")

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "authority",
    [
        "localhost:443",
        "2130706433:443",
        "0177.0.0.1:443",
        "0x7f000001:443",
        "user@public.example:443",
        "https://public.example:443",
        "public.example:22",
        "public.example:0",
        "public.example:65536",
        "public.example:+443",
        "public.example:0443",
        "public.example:443/path",
        "public.example:443?x",
        "public.example:443#x",
        "public.example:443:80",
        "bad..example:443",
        "-bad.example:443",
        "bad_.example:443",
        "a" * 64 + ".example:443",
        "[fe80::1%eth0]:443",
        "[::1]:443",
        "public.example",
        "public.example:443\r\nX: a",
        "é.example:443",
    ],
)
def test_authority_bypass_attempts_are_denied(tmp_path, authority):
    async def scenario():
        with pytest.raises(EgressDenied):
            await UnixSocketEgressBroker(tmp_path / "broker.sock").resolve_target(authority)

    asyncio.run(scenario())


def test_mixed_answers_and_rebinding_are_checked_on_every_connection(tmp_path, monkeypatch):
    async def scenario():
        replies = iter([PUBLIC, [PUBLIC[0], "127.0.0.1"], ["10.0.0.1"]])

        async def resolve(*args, **kwargs):
            return answers(next(replies), 443)

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        broker = UnixSocketEgressBroker(tmp_path / "broker.sock")
        assert await broker.resolve_target("rebind.example:443") == tuple(
            (ip, 443) for ip in PUBLIC
        )
        for _ in range(2):
            with pytest.raises(EgressDenied):
                await broker.resolve_target("rebind.example:443")

    asyncio.run(scenario())


async def request(path: Path, data: bytes) -> bytes:
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(data)
    await writer.drain()
    response = await reader.readuntil(b"\r\n\r\n")
    writer.close()
    await writer.wait_closed()
    return response


@pytest.mark.parametrize(
    "data",
    [
        b"GET http://example.com/ HTTP/1.1\r\n\r\n",
        b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n",
        b"CONNECT 169.254.169.254:80 HTTP/1.1\r\n\r\n",
        b"CONNECT example.com:22 HTTP/1.1\r\n\r\n",
        b"CONNECT example.com:443 HTTP/1.0\r\nContent-Length: 5\r\n\r\nhello",
        b"CONNECT example.com:443 HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n",
        b"CONNECT example.com:443 HTTP/1.1\r\nHost: 127.0.0.1:443\r\n\r\n",
        b"CONNECT example.com:443 HTTP/1.1\r\n invalid\r\n\r\n",
        b"CONNECT example.com:443 HTTP/1.1\r\nX: " + b"a" * 9000 + b"\r\n\r\n",
    ],
)
def test_invalid_requests_never_open_an_upstream(tmp_path, monkeypatch, data):
    async def forbidden(*args, **kwargs):
        pytest.fail("blocked request opened an upstream connection")

    monkeypatch.setattr(asyncio, "open_connection", forbidden)

    async def scenario():
        path = tmp_path / "egress.sock"
        async with UnixSocketEgressBroker(path):
            assert b" 403 " in await request(path, data)
            assert path.stat().st_mode & 0o777 == 0o600
        assert not path.exists()

    asyncio.run(scenario())


def test_existing_socket_path_is_never_replaced(tmp_path):
    path = tmp_path / "egress.sock"
    path.write_text("owned by another process")

    async def scenario():
        with pytest.raises(OSError):
            async with UnixSocketEgressBroker(path):
                pass

    asyncio.run(scenario())
    assert path.read_text() == "owned by another process"


@pytest.mark.parametrize("host_header", ["public.example:443", "public.example"])
def test_tunnel_dials_only_checked_numeric_address_and_shutdown_closes_it(
    tmp_path, monkeypatch, host_header
):
    async def scenario():
        accepted = asyncio.Event()
        disconnected = asyncio.Event()

        async def echo(reader, writer):
            accepted.set()
            try:
                while data := await reader.read(1024):
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()
                disconnected.set()

        server = await asyncio.start_server(echo, "127.0.0.1", 0)
        local_port = server.sockets[0].getsockname()[1]
        real_connect = asyncio.open_connection

        class CheckedWriter:
            def __init__(self, writer):
                self.writer = writer

            def get_extra_info(self, name):
                assert name == "peername"
                return (PUBLIC[0], 443)

            def __getattr__(self, name):
                return getattr(self.writer, name)

        async def connect(host, port, **kwargs):
            assert (host, port) == (PUBLIC[0], 443)
            assert kwargs == {"family": socket.AF_INET, "flags": socket.AI_NUMERICHOST}
            reader, writer = await real_connect("127.0.0.1", local_port)
            return reader, CheckedWriter(writer)

        async def resolve(*args, **kwargs):
            return answers([PUBLIC[0]], 443)

        monkeypatch.setattr(asyncio, "open_connection", connect)
        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        path = tmp_path / "egress.sock"
        broker = UnixSocketEgressBroker(path)
        try:
            async with broker:
                reader, writer = await asyncio.open_unix_connection(str(path))
                writer.write(
                    (
                        "CONNECT public.example:443 HTTP/1.1\r\nHost: " + host_header + "\r\n\r\n"
                    ).encode()
                )
                await writer.drain()
                assert b" 200 " in await reader.readuntil(b"\r\n\r\n")
                await accepted.wait()
                writer.write(b"opaque TLS payload")
                await writer.drain()
                assert await reader.readexactly(18) == b"opaque TLS payload"
            assert await asyncio.wait_for(reader.read(), 1) == b""
            await asyncio.wait_for(disconnected.wait(), 1)
            writer.close()
            await writer.wait_closed()
        finally:
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())


def test_connected_peer_mismatch_is_closed_before_success(tmp_path, monkeypatch):
    async def scenario():
        closed = asyncio.Event()

        class WrongPeer:
            def get_extra_info(self, name):
                return ("127.0.0.1", 443)

            def close(self):
                closed.set()

            async def wait_closed(self):
                pass

        async def connect(*args, **kwargs):
            return asyncio.StreamReader(), WrongPeer()

        monkeypatch.setattr(asyncio, "open_connection", connect)
        async with UnixSocketEgressBroker(tmp_path / "egress.sock") as broker:
            response = await request(broker.socket_path, b"CONNECT 1.1.1.1:443 HTTP/1.1\r\n\r\n")
            assert b" 403 " in response
            await asyncio.wait_for(closed.wait(), 1)

    asyncio.run(scenario())


def test_slow_headers_expire_and_capacity_is_released(tmp_path):
    async def scenario():
        async with UnixSocketEgressBroker(
            tmp_path / "egress.sock",
            connection_timeout=0.05,
            max_connections=1,
        ) as broker:
            reader, writer = await asyncio.open_unix_connection(str(broker.socket_path))
            assert b" 403 " in await asyncio.wait_for(reader.read(), 1)
            writer.close()
            await writer.wait_closed()
            assert b" 403 " in await request(
                broker.socket_path,
                b"CONNECT 127.0.0.1:443 HTTP/1.1\r\n\r\n",
            )

    asyncio.run(scenario())


@pytest.mark.parametrize("ip", DENIED)
def test_denied_literal_destinations_never_open_a_connection(tmp_path, monkeypatch, ip):
    async def forbidden(*args, **kwargs):
        pytest.fail("denied literal reached the upstream connector")

    monkeypatch.setattr(asyncio, "open_connection", forbidden)

    async def scenario():
        authority = f"[{ip}]:443" if ":" in ip else f"{ip}:443"
        async with UnixSocketEgressBroker(tmp_path / "egress.sock") as broker:
            response = await request(
                broker.socket_path, f"CONNECT {authority} HTTP/1.1\r\n\r\n".encode()
            )
            assert b" 403 " in response

    asyncio.run(scenario())


def test_mixed_dns_answer_never_opens_a_connection(tmp_path, monkeypatch):
    async def forbidden(*args, **kwargs):
        pytest.fail("mixed DNS answer reached the upstream connector")

    async def scenario():
        async def resolve(*args, **kwargs):
            return answers([PUBLIC[0], "127.0.0.1"], 443)

        monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
        monkeypatch.setattr(asyncio, "open_connection", forbidden)
        async with UnixSocketEgressBroker(tmp_path / "egress.sock") as broker:
            response = await request(
                broker.socket_path, b"CONNECT mixed.example:443 HTTP/1.1\r\n\r\n"
            )
            assert b" 403 " in response

    asyncio.run(scenario())


@pytest.mark.parametrize("interrupt_shutdown", [False, True])
def test_shutdown_aborts_backpressured_tunnel_and_unlinks_socket(
    tmp_path, monkeypatch, interrupt_shutdown
):
    async def scenario():
        accepted = asyncio.Event()
        close_started = asyncio.Event()
        release_peer = asyncio.Event()
        peer_finished = asyncio.Event()
        streams = []
        upstream = None

        async def nonreading_peer(reader, writer):
            streams.append(writer)
            writer.transport.pause_reading()
            accepted.set()
            try:
                await release_peer.wait()
            finally:
                if not writer.is_closing():
                    writer.transport.abort()
                peer_finished.set()

        server = await asyncio.start_server(nonreading_peer, "127.0.0.1", 0)
        local_port = server.sockets[0].getsockname()[1]
        real_connect = asyncio.open_connection

        class CheckedWriter:
            def __init__(self, writer):
                self.writer = writer

            def get_extra_info(self, name):
                assert name == "peername"
                return (PUBLIC[0], 443)

            def close(self):
                self.writer.close()
                close_started.set()

            def __getattr__(self, name):
                return getattr(self.writer, name)

        async def connect(host, port, **kwargs):
            nonlocal upstream
            assert (host, port) == (PUBLIC[0], 443)
            assert kwargs == {"family": socket.AF_INET, "flags": socket.AI_NUMERICHOST}
            reader, writer = await real_connect("127.0.0.1", local_port)
            writer.get_extra_info("socket").setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
            streams.append(writer)
            upstream = writer
            return reader, CheckedWriter(writer)

        monkeypatch.setattr(asyncio, "open_connection", connect)
        broker = UnixSocketEgressBroker(tmp_path / "egress.sock")
        await broker.start()
        try:
            reader, writer = await asyncio.open_unix_connection(str(broker.socket_path))
            streams.append(writer)
            writer.write(f"CONNECT {PUBLIC[0]}:443 HTTP/1.1\r\n\r\n".encode())
            await writer.drain()
            assert b" 200 " in await reader.readuntil(b"\r\n\r\n")
            await accepted.wait()
            assert upstream is not None
            writer.write(b"x" * (16 * 1024 * 1024))

            async def wait_for_backpressure():
                while True:
                    if upstream.transport.get_write_buffer_size() > 65536:
                        await asyncio.sleep(0.1)
                        if upstream.transport.get_write_buffer_size() > 65536:
                            return
                    await asyncio.sleep(0)

            await asyncio.wait_for(wait_for_backpressure(), 2)
            closing = asyncio.create_task(broker.aclose())
            if interrupt_shutdown:
                await asyncio.wait_for(close_started.wait(), 1)
                closing.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(closing, 1)
            else:
                await asyncio.wait_for(closing, 1)
            assert not broker.socket_path.exists()
            assert upstream.transport.get_write_buffer_size() == 0
        finally:
            for stream in streams:
                if not stream.is_closing() or stream.transport.get_write_buffer_size():
                    stream.transport.abort()
            release_peer.set()
            await asyncio.wait_for(broker.aclose(), 1)
            server.close()
            await server.wait_closed()
            await asyncio.wait_for(peer_finished.wait(), 1)

    asyncio.run(scenario())
