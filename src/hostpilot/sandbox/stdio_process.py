"""Fail-closed persistent MCP processes in an isolated Bubblewrap namespace.

No aggregate resource controller is assumed available. A trusted host integration
must supply a verified process-tree boundary before any package can be launched.
Per-process rlimits are deliberately not substituted for aggregate enforcement.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import signal
import stat
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Protocol

from hostpilot.sandbox.ports import StdioEgressService
from hostpilot.sandbox.stdio_profiles import (
    StdioArtifact,
    StdioProfileResources,
    StdioSandboxProfile,
    StdioStartupCleanupError,
    finish_cleanup,
)

_REQUIRED_CONTROLS = frozenset({"cpu", "memory", "pids", "temporary_storage"})
_ENV_NAME = re.compile(r"[A-Z][A-Z0-9_]*\Z")
_RESERVED_ENV = frozenset(
    {
        "PATH",
        "HOME",
        "LANG",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "NO_PROXY",
        "NODE_OPTIONS",
        "NODE_PATH",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
        "HOSTPILOT_EDGE",
        "EDGE_PATH",
    }
)

# Runs inside the private network namespace. Only the mounted Unix socket has a
# host route; neither the TCP listener nor any untrusted Node/browser code runs
# on the host network. The inherited STDIO belongs exclusively to the MCP child.
_RELAY = r"""
const net = require('node:net');
const fs = require('node:fs');
const {spawn} = require('node:child_process');
const listener = net.createServer(client => {
  const upstream = net.connect('/run/egress.sock');
  client.on('error', () => upstream.destroy());
  upstream.on('error', () => client.destroy());
  client.pipe(upstream); upstream.pipe(client);
  client.on('close', () => upstream.destroy());
  upstream.on('close', () => client.destroy());
});
listener.listen(0, '127.0.0.1', () => {
  const proxy = 'http://127.0.0.1:' + listener.address().port;
  const env = {...process.env, HTTP_PROXY: proxy, HTTPS_PROXY: proxy,
    ALL_PROXY: proxy, NO_PROXY: '', http_proxy: proxy, https_proxy: proxy,
    all_proxy: proxy, no_proxy: ''};
  if (fs.existsSync('/runtime/edge/msedge')) {
    const wrapper = `#!/runtime/node/node
const {spawn} = require('node:child_process');
const args = process.argv.slice(2);
// The trusted browser adapter passes only a URL and an explicit small flag set.
const allowed = ['--headless', '--headless=new', '--disable-gpu',
  '--hide-scrollbars', '--no-first-run'];
if (args.some(a => a.startsWith('--') && !allowed.includes(a) &&
  !/^--(screenshot|window-size)=/.test(a))) process.exit(64);
const child = spawn('/runtime/edge/msedge', [...args,
  '--proxy-server=${proxy}', '--proxy-bypass-list=<-loopback>', '--disable-quic',
  '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
  '--host-resolver-rules=MAP * ~NOTFOUND', '--user-data-dir=/tmp/edge-profile',
  '--disk-cache-dir=/tmp/edge-cache', '--disable-extensions'], {stdio: 'inherit'});
child.on('error', () => process.exit(70));
child.on('exit', code => process.exit(code === null ? 1 : code));
`;
    fs.writeFileSync('/tmp/edge', wrapper, {mode: 0o700});
    env.HOSTPILOT_EDGE = '/tmp/edge'; env.EDGE_PATH = '/tmp/edge';
  }
  const child = spawn('/runtime/node/node', ['--use-env-proxy', '/runtime/package/server.js'],
    {env, stdio: 'inherit', cwd: '/tmp'});
  child.on('error', () => process.exit(70));
  child.on('exit', code => process.exit(code === null ? 1 : code));
});
listener.on('error', () => process.exit(70));
"""


class StdioSandboxUnavailable(RuntimeError):
    """A required, independently verified isolation prerequisite is absent."""


class StdioProcessBoundary(Protocol):
    """Prepared process-tree control, applied before any untrusted code executes."""

    def wrap_command(self, command: tuple[str, ...]) -> tuple[str, ...]: ...

    async def aclose(self) -> None:
        """Kill/reap all members, including descendants that create new sessions."""
        ...


class StdioTreeController(Protocol):
    """Trusted aggregate enforcement adapter; this host has no default adapter."""

    @property
    def controller_id(self) -> str: ...

    @property
    def supported_dimensions(self) -> frozenset[str]: ...

    async def unavailable_reason(self) -> str | None:
        """Revalidate delegation/enforcement on the current host."""
        ...

    async def prepare(self, resources: StdioProfileResources) -> StdioProcessBoundary: ...


class StdioMcpClientLease:
    """One initialized MCP process, with exclusive bounded, profile-checked calls."""

    def __init__(
        self,
        profile: StdioSandboxProfile,
        resources: StdioProfileResources,
        process: asyncio.subprocess.Process,
        boundary: StdioProcessBoundary,
        temporary: tempfile.TemporaryDirectory[str],
    ) -> None:
        self.profile_id = profile.profile_id
        self.pid = process.pid
        self.healthy = True
        self._profile = profile
        self._limits = resources
        self._process = process
        self._boundary = boundary
        self._temporary = temporary
        self._session: Any = None
        self._ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._stop = asyncio.Event()
        self._runner = asyncio.create_task(self._run_session())
        self._close_task: asyncio.Task[None] | None = None

    async def _run_session(self) -> None:
        # Keep the SDK's AnyIO session enter/exit in this single owner task.
        import anyio
        from mcp import ClientSession, types
        from mcp.shared.message import SessionMessage

        incoming, reader = anyio.create_memory_object_stream[SessionMessage | Exception](0)
        writer, outgoing = anyio.create_memory_object_stream[SessionMessage](0)

        async def receive() -> None:
            assert self._process.stdout is not None
            try:
                async with incoming:
                    while line := await self._process.stdout.readline():
                        message = types.JSONRPCMessage.model_validate_json(line)
                        await incoming.send(SessionMessage(message))
            except Exception as exc:
                await incoming.send(exc)
            finally:
                self.healthy = False
                self._stop.set()

        async def send() -> None:
            assert self._process.stdin is not None
            async with outgoing:
                async for message in outgoing:
                    data = message.message.model_dump_json(by_alias=True, exclude_none=True)
                    self._process.stdin.write((data + "\n").encode())
                    await self._process.stdin.drain()

        async def discard_stderr() -> None:
            # Drain rather than retain potentially secret package/browser output.
            assert self._process.stderr is not None
            while await self._process.stderr.read(4096):
                pass

        pumps = [
            asyncio.create_task(receive()),
            asyncio.create_task(send()),
            asyncio.create_task(discard_stderr()),
        ]
        try:
            async with ClientSession(reader, writer) as session:
                self._session = session
                await session.initialize()
                self._ready.set_result(None)
                await self._stop.wait()
        except BaseException:
            self.healthy = False
            if not self._ready.done():
                self._ready.set_exception(StdioSandboxUnavailable("Isolated MCP startup failed"))
        finally:
            self._session = None
            for task in pumps:
                task.cancel()
            await asyncio.gather(*pumps, return_exceptions=True)
            for stream in (incoming, reader, writer, outgoing):
                await stream.aclose()

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> Any:
        """Only invoke this profile's trusted tools; failure invalidates the process."""
        if name not in self._profile.tool_names:
            raise PermissionError("Tool is not assigned to this STDIO profile")
        if not self.healthy or self._session is None or self._process.returncode is not None:
            self.healthy = False
            raise RuntimeError("STDIO process is unavailable")
        try:
            async with asyncio.timeout(self._limits.call_timeout):
                result = await self._session.call_tool(name, arguments)
            if result.isError:
                self.healthy = False
                await self.aclose()
            return result
        except BaseException:
            self.healthy = False
            await finish_cleanup(self.aclose())
            raise

    async def list_tools(self) -> Any:
        """Return discovery only for tool assignments owned by this profile."""
        if not self.healthy or self._session is None:
            raise RuntimeError("STDIO process is unavailable")
        try:
            async with asyncio.timeout(self._limits.call_timeout):
                result = await self._session.list_tools()
            return result.model_copy(
                update={
                    "tools": [
                        tool for tool in result.tools if tool.name in self._profile.tool_names
                    ]
                }
            )
        except BaseException:
            self.healthy = False
            await finish_cleanup(self.aclose())
            raise

    async def aclose(self) -> None:
        """Kill the whole boundary, reap the launcher, and discard private files."""
        if self._close_task is None or (
            self._close_task.done()
            and (self._close_task.cancelled() or self._close_task.exception() is not None)
        ):
            self._close_task = asyncio.create_task(self._close())
        await finish_cleanup(self._close_task)

    async def _close(self) -> None:
        self.healthy = False
        self._stop.set()
        self._runner.cancel()
        try:
            os.killpg(self.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            async with asyncio.timeout(self._limits.cleanup_timeout):
                await self._boundary.aclose()
                await self._process.wait()
                await asyncio.gather(self._runner, return_exceptions=True)
        finally:
            if self._process.stdin is not None:
                self._process.stdin.close()
            self._temporary.cleanup()
            if self._ready.done() and not self._ready.cancelled():
                self._ready.exception()


class StdioProcessFactory:
    """Verify prerequisites and own persistent process leases plus one egress service.

    Artifact roots must be dedicated, immutable, host-managed provision stores.
    Verification is not a safe substitute for protecting that store against writes
    between verification and mount. User input must never create these policies,
    inventories, controllers or measurement envelopes.
    """

    def __init__(
        self,
        *,
        artifact_root: Path,
        egress: StdioEgressService | None = None,
        controller: StdioTreeController | None = None,
        bubblewrap_path: str | None = None,
    ) -> None:
        self._artifact_root = artifact_root.resolve()
        self._egress = egress
        self._controller = controller
        self._bwrap = bubblewrap_path or shutil.which("bwrap")
        self._leases: set[StdioMcpClientLease] = set()
        self._egress_lock = asyncio.Lock()
        self._egress_started = False
        self._closed = False
        self._starts: set[asyncio.Task[Any]] = set()
        self._close_task: asyncio.Task[None] | None = None

    def _verify_artifact(self, artifact: StdioArtifact, required_file: str) -> None:
        source = artifact.source
        if (
            not source.is_absolute()
            or source.is_symlink()
            or not source.is_dir()
            or source.resolve() == self._artifact_root
            or not source.resolve().is_relative_to(self._artifact_root)
            or source != source.resolve()
        ):
            raise StdioSandboxUnavailable("Runtime artifact is outside the trusted store")
        if required_file not in artifact.sha256:
            raise StdioSandboxUnavailable("Runtime entrypoint is not pinned")
        found = {}
        for path in source.rglob("*"):
            if path.is_symlink() or (not path.is_dir() and not path.is_file()):
                raise StdioSandboxUnavailable("Runtime contains unsupported file types")
            if path.is_file():
                with path.open("rb") as stream:
                    found[str(path.relative_to(source))] = hashlib.file_digest(
                        stream, "sha256"
                    ).hexdigest()
        if found != dict(artifact.sha256):
            raise StdioSandboxUnavailable("Runtime artifact integrity mismatch")

    def _validate(
        self, profile: StdioSandboxProfile, resources: StdioProfileResources | None
    ) -> StdioProfileResources:
        if self._closed or sys.platform != "linux" or self._bwrap is None:
            raise StdioSandboxUnavailable("Linux Bubblewrap is unavailable")
        if resources is None or profile.verification is None:
            raise StdioSandboxUnavailable("Profile measurements are unavailable")
        if not profile.verification.permits(resources):
            raise StdioSandboxUnavailable("Resource settings are outside verified bounds")
        controller = self._controller
        if (
            controller is None
            or controller.controller_id != profile.verification.controller_id
            or not _REQUIRED_CONTROLS <= controller.supported_dimensions
        ):
            raise StdioSandboxUnavailable("Verified process-tree controls are unavailable")
        runtime = profile.runtime
        if runtime is None:
            raise StdioSandboxUnavailable("Provisioned runtime is unavailable")
        self._verify_artifact(runtime.node, "node")
        self._verify_artifact(runtime.package, "server.js")
        if profile.requires_browser:
            if runtime.browser is None:
                raise StdioSandboxUnavailable("Verified Linux Edge runtime is unavailable")
            self._verify_artifact(runtime.browser, "msedge")
        elif runtime.browser is not None:
            raise StdioSandboxUnavailable("Search profile cannot mount a browser runtime")
        return resources

    def build_command(
        self,
        profile: StdioSandboxProfile,
        resources: StdioProfileResources | None,
        *,
        relay_path: Path,
        broker_socket: Path,
        secrets: Mapping[str, str] | None = None,
    ) -> tuple[str, ...]:
        """Build a mount-minimal plan; only start() additionally probes host readiness."""
        self._validate(profile, resources)
        secrets = secrets or {}
        if (
            not set(secrets) <= profile.secret_names
            or any(
                not _ENV_NAME.fullmatch(name)
                or name in _RESERVED_ENV
                or name.startswith(("LD_", "NODE_", "PYTHON", "BASH", "ENV"))
                for name in secrets
            )
            or any("\x00" in value for value in secrets.values())
        ):
            raise StdioSandboxUnavailable("Invalid profile secret assignment")
        assert profile.runtime is not None
        command = [
            self._bwrap or "bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--cap-drop",
            "ALL",
        ]
        for library in ("/usr/lib", "/lib", "/lib64"):
            if Path(library).exists():
                command.extend(("--ro-bind", library, library))
        command.extend(("--dir", "/etc", "--dir", "/etc/ssl"))
        for source in ("/etc/ld.so.cache", "/etc/ssl/certs"):
            if Path(source).exists():
                command.extend(("--ro-bind", source, source))
        for artifact, target in (
            (profile.runtime.node, "/runtime/node"),
            (profile.runtime.package, "/runtime/package"),
            (profile.runtime.browser, "/runtime/edge"),
        ):
            if artifact is not None:
                command.extend(("--ro-bind", str(artifact.source), target))
        command.extend(
            (
                "--ro-bind",
                str(broker_socket),
                "/run/egress.sock",
                "--ro-bind",
                str(relay_path),
                "/run/relay.js",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--tmpfs",
                "/tmp",
                "--clearenv",
                "--setenv",
                "HOME",
                "/tmp",
                "--setenv",
                "PATH",
                "/runtime/node",
                "--setenv",
                "LANG",
                "C.UTF-8",
            )
        )
        for name, value in sorted(secrets.items()):
            command.extend(("--setenv", name, value))
        command.extend(
            ("--chdir", "/tmp", "--", "/runtime/node/node", "--use-env-proxy", "/run/relay.js")
        )
        return tuple(command)

    async def start(
        self,
        profile: StdioSandboxProfile,
        resources: StdioProfileResources | None,
        *,
        secrets: Mapping[str, str] | None = None,
    ) -> StdioMcpClientLease:
        """Track startup until initialization or complete cancellation cleanup."""
        operation = asyncio.create_task(self._start(profile, resources, secrets=secrets))
        self._starts.add(operation)
        try:
            return await asyncio.shield(operation)
        except BaseException:
            if not operation.done():
                operation.cancel()

            async def cleanup() -> None:
                outcome = (await asyncio.gather(operation, return_exceptions=True))[0]
                if isinstance(outcome, StdioStartupCleanupError):
                    raise outcome
                if not isinstance(outcome, BaseException):
                    await outcome.aclose()

            try:
                await finish_cleanup(cleanup())
            except StdioStartupCleanupError:
                raise
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                raise StdioStartupCleanupError("STDIO startup left an unreaped boundary") from exc
            raise
        finally:
            self._starts.discard(operation)

    async def _start(
        self,
        profile: StdioSandboxProfile,
        resources: StdioProfileResources | None,
        *,
        secrets: Mapping[str, str] | None = None,
    ) -> StdioMcpClientLease:
        """Initialize only inside verified controls; reap before propagating failure."""
        limits = self._validate(profile, resources)
        assert self._controller is not None
        if self._egress is None:
            raise StdioSandboxUnavailable("Unix egress service is unavailable")
        boundary = None
        temporary = None
        lease = None
        process = None
        spawn = None
        try:
            async with asyncio.timeout(limits.startup_timeout):
                if await self._controller.unavailable_reason() is not None:
                    raise StdioSandboxUnavailable("Process-tree control probe failed")
                async with self._egress_lock:
                    if not self._egress_started:
                        await self._egress.start()
                        self._egress_started = True
                if not stat.S_ISSOCK(self._egress.socket_path.stat().st_mode):
                    raise StdioSandboxUnavailable("Egress Unix socket is unavailable")
                temporary = tempfile.TemporaryDirectory(prefix="hostpilot-stdio-")
                relay = Path(temporary.name) / "relay.js"
                relay.write_text(_RELAY)
                command = self.build_command(
                    profile,
                    limits,
                    relay_path=relay,
                    broker_socket=self._egress.socket_path,
                    secrets=secrets,
                )
                boundary = await self._controller.prepare(limits)
                spawn = asyncio.create_task(
                    asyncio.create_subprocess_exec(
                        *boundary.wrap_command(command),
                        stdin=asyncio.subprocess.PIPE,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                        env={},
                        start_new_session=True,
                        limit=1048576,
                    )
                )
                process = await asyncio.shield(spawn)
                lease = StdioMcpClientLease(profile, limits, process, boundary, temporary)
                # Retain ownership even if startup cleanup later fails.
                self._leases.add(lease)
                await asyncio.shield(lease._ready)
                if not lease.healthy or process.returncode is not None or self._closed:
                    raise StdioSandboxUnavailable("Isolated MCP process exited during startup")
                self._leases = {
                    item
                    for item in self._leases
                    if (
                        item._close_task is None
                        or not item._close_task.done()
                        or item._close_task.cancelled()
                        or item._close_task.exception() is not None
                    )
                }
                self._leases.add(lease)
                return lease
        except BaseException:

            async def cleanup() -> None:
                nonlocal process
                if lease is not None:
                    await lease.aclose()
                    return
                # A cancellation during spawn cannot leave an untracked launcher.
                if spawn is not None:
                    try:
                        process = await spawn
                    except Exception:
                        pass
                if process is not None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                try:
                    async with asyncio.timeout(limits.cleanup_timeout):
                        if boundary is not None:
                            await boundary.aclose()
                        if process is not None:
                            await process.wait()
                finally:
                    if temporary is not None:
                        temporary.cleanup()

            try:
                await finish_cleanup(cleanup())
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                raise StdioStartupCleanupError("STDIO startup left an unreaped boundary") from exc
            raise

    async def aclose(self) -> None:
        """Close every process and the owned egress lifecycle, even during cancellation."""
        self._closed = True
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await finish_cleanup(self._close_task)

    async def _close(self) -> None:
        try:
            starts = tuple(self._starts)
            for task in starts:
                task.cancel()
            await asyncio.gather(*starts, return_exceptions=True)
            await asyncio.gather(*(lease.aclose() for lease in self._leases))
        finally:
            if self._egress is not None and self._egress_started:
                await self._egress.aclose()
