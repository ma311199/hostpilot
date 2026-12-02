"""Unix-only CONNECT broker for network-isolated STDIO children.

The launcher must expose only this socket, never a host network namespace or
TCP proxy listener. Each tunnel resolves afresh, rejects the entire DNS answer
set if any address is nonpublic, and dials a checked numeric address. TLS and
redirect handling stay with clients; each redirected connection repeats policy.
"""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
from pathlib import Path
from types import TracebackType

_HEADER_LIMIT = 8192
_STREAM_CLOSE_TIMEOUT = 0.25
# These special-purpose destinations are not safe Internet endpoints. Explicit
# exclusions keep the boundary stable across Python's changing IANA tables.
_DENIED_NETWORKS = tuple(
    ipaddress.ip_network(value)
    for value in ("168.63.129.16/32", "192.88.99.0/24", "2001:20::/28", "3fff::/20")
)
_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\Z")

# Pin the tested client; launchers must still require a successful host probe.
VERIFIED_NODE_VERSION = "v24.15.0"


class EgressDenied(ValueError):
    """A request cannot cross the public-only network boundary."""


def _public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if any(address in network for network in _DENIED_NETWORKS):
        return False
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return _public_address(str(address.ipv4_mapped))
        # Transition mechanisms can encode nonpublic IPv4 endpoints.
        if address.sixtofour is not None or address.teredo is not None:
            return False
    return address.is_global and not address.is_multicast and not address.is_reserved


def _authority(value: str) -> tuple[str, int]:
    if not value.isascii() or any(c.isspace() for c in value):
        raise EgressDenied("Invalid authority")
    if value.startswith("["):
        match = re.fullmatch(r"\[([0-9a-fA-F:]+)\]:(80|443)", value)
        if match is None:
            raise EgressDenied("Invalid IPv6 authority")
        host, port = match.groups()
        try:
            ipaddress.IPv6Address(host)
        except ValueError as exc:
            raise EgressDenied("Invalid IPv6 address") from exc
    else:
        match = re.fullmatch(r"([^:]+):(80|443)", value)
        if match is None:
            raise EgressDenied("Only explicit HTTP(S) ports are allowed")
        host, port = match.groups()
        if len(host) > 253 or not all(_LABEL.fullmatch(label) for label in host.split(".")):
            raise EgressDenied("Invalid hostname")
        try:
            ipaddress.IPv4Address(host)
        except ValueError:
            # Reject single-label and historical numeric IP spellings before DNS.
            if "." not in host or all(c in "0123456789." for c in host):
                raise EgressDenied("Ambiguous hostname") from None
    return host, int(port)


class UnixSocketEgressBroker:
    """Own a private Unix listener and its bounded, cancellable CONNECT tunnels."""

    def __init__(
        self,
        socket_path: Path,
        *,
        connection_timeout: float = 10.0,
        idle_timeout: float = 30.0,
        max_connections: int = 32,
    ) -> None:
        if connection_timeout <= 0 or idle_timeout <= 0 or max_connections < 1:
            raise ValueError("Egress limits must be positive")
        self.socket_path = socket_path
        self._connection_timeout = connection_timeout
        self._idle_timeout = idle_timeout
        self._max_connections = max_connections
        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task[None]] = set()
        self._socket_identity: tuple[int, int] | None = None

    async def resolve_target(self, authority: str) -> tuple[tuple[str, int], ...]:
        """Resolve afresh and return only numeric, public TCP destinations."""
        host, port = _authority(authority)
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            async with asyncio.timeout(self._connection_timeout):
                records = await asyncio.get_running_loop().getaddrinfo(
                    host,
                    port,
                    family=socket.AF_UNSPEC,
                    type=socket.SOCK_STREAM,
                    proto=socket.IPPROTO_TCP,
                )
            addresses = tuple(dict.fromkeys(record[4][0] for record in records))
        else:
            addresses = (str(literal),)
        if not addresses or any(not _public_address(address) for address in addresses):
            raise EgressDenied("Destination is not exclusively public")
        return tuple((address, port) for address in addresses)

    async def start(self) -> None:
        """Bind an owner-only socket without replacing another process's path."""
        if self._server is not None:
            raise RuntimeError("Egress broker already started")
        # asyncio's Unix server may unlink an existing socket; reserve it ourselves.
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(self.socket_path))
            stat = self.socket_path.stat()
            self._socket_identity = (stat.st_dev, stat.st_ino)
            self.socket_path.chmod(0o600)
            listener.setblocking(False)
            self._server = await asyncio.start_unix_server(
                self._accept,
                sock=listener,
                limit=_HEADER_LIMIT,
            )
        except BaseException:
            listener.close()
            self._unlink_owned_socket()
            raise

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._serve(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _read_authority(self, reader: asyncio.StreamReader) -> str:
        header = await reader.readuntil(b"\r\n\r\n")
        if len(header) > _HEADER_LIMIT:
            raise EgressDenied("Header too large")
        try:
            lines = header[:-4].decode("ascii").split("\r\n")
        except UnicodeDecodeError as exc:
            raise EgressDenied("Invalid header encoding") from exc
        parts = lines[0].split(" ")
        if len(parts) != 3 or parts[0] != "CONNECT" or parts[2] != "HTTP/1.1":
            raise EgressDenied("Only HTTP/1.1 CONNECT is supported")
        authority = parts[1]
        seen: set[str] = set()
        for line in lines[1:]:
            name, separator, value = line.partition(":")
            name = name.lower()
            if (
                not separator
                or not re.fullmatch(r"[a-z0-9-]+", name)
                or name in seen
                or any(ord(c) < 32 or ord(c) == 127 for c in value)
            ):
                raise EgressDenied("Invalid CONNECT header")
            seen.add(name)
            if name in {"content-length", "transfer-encoding"}:
                raise EgressDenied("CONNECT request bodies are forbidden")
            if name == "host" and value.strip() not in {authority, authority.rsplit(":", 1)[0]}:
                raise EgressDenied("Conflicting Host header")
        return authority

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        upstream: asyncio.StreamWriter | None = None
        established = False
        try:
            if len(self._tasks) > self._max_connections:
                raise EgressDenied("Connection capacity reached")
            async with asyncio.timeout(self._connection_timeout):
                authority = await self._read_authority(reader)
                addresses = await self.resolve_target(authority)
                for address, port in addresses:
                    try:
                        upstream_reader, upstream = await asyncio.open_connection(
                            address,
                            port,
                            family=socket.AF_INET6 if ":" in address else socket.AF_INET,
                            flags=socket.AI_NUMERICHOST,
                        )
                    except OSError:
                        continue
                    peer = upstream.get_extra_info("peername")
                    if not peer or peer[0] != address or peer[1] != port:
                        raise EgressDenied("Connected peer differs from checked destination")
                    break
                else:
                    raise OSError("No public destination reachable")
                writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await writer.drain()
                established = True
            async with asyncio.TaskGroup() as pumps:
                pumps.create_task(self._pump(reader, upstream))
                pumps.create_task(self._pump(upstream_reader, writer))
        except (
            EgressDenied,
            OSError,
            ValueError,
            TimeoutError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            ExceptionGroup,
        ):
            if not established:
                writer.write(b"HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n")
                try:
                    await writer.drain()
                except (OSError, TimeoutError):
                    pass
        finally:
            streams = tuple(stream for stream in (upstream, writer) if stream is not None)
            for stream in streams:
                stream.close()
            flushed = False
            try:
                # A peer that stops reading must not keep a lease alive forever.
                async with asyncio.timeout(_STREAM_CLOSE_TIMEOUT):
                    await asyncio.gather(
                        *(stream.wait_closed() for stream in streams), return_exceptions=True
                    )
                flushed = True
            except TimeoutError:
                pass
            finally:
                if not flushed:
                    for stream in streams:
                        # Empty closing transports already have close callbacks
                        # scheduled; abort only those still waiting to flush.
                        if stream.transport.get_write_buffer_size():
                            stream.transport.abort()

    async def _pump(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while True:
            async with asyncio.timeout(self._idle_timeout):
                data = await reader.read(65536)
                if not data:
                    if writer.can_write_eof():
                        writer.write_eof()
                    return
                writer.write(data)
                await writer.drain()

    def _unlink_owned_socket(self) -> None:
        try:
            stat = self.socket_path.stat()
        except FileNotFoundError:
            return
        if self._socket_identity == (stat.st_dev, stat.st_ino):
            self.socket_path.unlink()
        self._socket_identity = None

    async def aclose(self) -> None:
        """Stop accepting, cancel every tunnel, and remove only our own socket."""
        try:
            if self._server is not None:
                self._server.close()
                server, self._server = self._server, None
                await server.wait_closed()
        finally:
            tasks = tuple(self._tasks)
            for task in tasks:
                task.cancel()
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            finally:
                self._unlink_owned_socket()

    async def __aenter__(self) -> UnixSocketEgressBroker:
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()
