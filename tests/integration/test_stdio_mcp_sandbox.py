"""Harmless namespace clients only; never install or launch an MCP package.

These probes require Bubblewrap, OpenSSL, and the pinned Node runtime. The
live case additionally requires public HTTPS connectivity. The relay is test-only
and listens inside the empty network namespace. The product broker has no TCP listener.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import ssl
import subprocess

import pytest

from hostpilot.sandbox.stdio_egress import VERIFIED_NODE_VERSION, UnixSocketEgressBroker


@pytest.mark.parametrize("attach_unmeasured_pool", [False, True])
def test_registered_sample_ids_remain_unavailable_without_any_child_launch(
    tmp_path, monkeypatch, attach_unmeasured_pool
):
    """Exercise reserved tool IDs through the provider, never the sample package."""
    from fastmcp import FastMCP

    from hostpilot.budget import RequestBudget
    from hostpilot.config import RemoteMCPServerSettings
    from hostpilot.contracts import BudgetContext, BudgetLimits, ToolConnectionState
    from hostpilot.sandbox.stdio_process import StdioProcessFactory
    from hostpilot.sandbox.stdio_profiles import SAMPLE_STDIO_PROFILES, StdioProfilePool
    from hostpilot.tools.executor import ToolDeniedError
    from hostpilot.tools.mcp import MCPToolProvider
    from hostpilot.tools.routing import SAMPLE_STDIO_TOOL_PROFILES

    expected = {
        "web-screenshot_search_web": "web-screenshot-search",
        "web-screenshot_capture_screenshot": "web-screenshot-capture",
    }
    assert dict(SAMPLE_STDIO_TOOL_PROFILES) == expected
    for profile in SAMPLE_STDIO_PROFILES.values():
        assert profile.resources is None
        assert profile.verification is None
        assert profile.runtime is None

    child_attempts = []

    def forbidden_child(*args, **kwargs):
        child_attempts.append(args)
        pytest.fail("An unavailable sample must not attempt any child process launch")

    def forbidden_transport(*args, **kwargs):
        pytest.fail("Reserved sample must never fall back to generic STDIO")

    # Fail before creation, even if a future regression swallows ordinary errors.
    monkeypatch.setattr(subprocess, "Popen", forbidden_child)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden_child)
    monkeypatch.setattr(asyncio, "create_subprocess_shell", forbidden_child)
    monkeypatch.setattr("hostpilot.tools.mcp._remote_transport", forbidden_transport)

    async def scenario():
        factory = StdioProcessFactory(artifact_root=tmp_path / "unprovisioned")
        pool = (
            StdioProfilePool(factory, SAMPLE_STDIO_PROFILES, generation=1)
            if attach_unmeasured_pool
            else None
        )
        provider = MCPToolProvider(
            FastMCP("unavailable-sample-fixture"),
            (),
            remote_servers=(
                RemoteMCPServerSettings(
                    name="web-screenshot",
                    transport="stdio",
                    command="npx",
                    args=("-y", "@jiyae/web-screenshot-mcp"),
                ),
            ),
            stdio_profile_pool=pool,
            stdio_profile_generation=1,
        )
        try:
            if pool is not None:
                for profile_id in expected.values():
                    with pytest.raises(RuntimeError, match="no measured resource settings"):
                        async with pool.acquire(profile_id, 1):
                            pytest.fail("An unmeasured profile must not yield a lease")
            assert await provider.start() == []
            assert provider.registry.descriptors() == ()
            status = next(c for c in provider.connections() if c.connection_id == "web-screenshot")
            assert status.state is ToolConnectionState.FAILED
            assert status.discovered_tool_count == 0
            for tool_id in expected:
                budget = RequestBudget.start(
                    BudgetContext(
                        limits=BudgetLimits(
                            total_tokens=100, tool_calls=1, retrieval_calls=1, timeout_seconds=5
                        )
                    )
                )
                with pytest.raises(ToolDeniedError):
                    await provider.call_tool(tool_id, {}, budget=budget)
        finally:
            await provider.aclose()
            await factory.aclose()
        assert child_attempts == []

    asyncio.run(scenario())


# Self-contained helper mounted read-only into the disposable namespace.
_CLIENT = r'''
import json, os, socket, ssl, subprocess, sys, threading


def pump(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def relay():
    while True:
        client, _ = listener.accept()
        upstream = socket.socket(socket.AF_UNIX)
        upstream.connect('/egress.sock')
        def forward(client=client, upstream=upstream):
            one = threading.Thread(target=pump, args=(client, upstream), daemon=True)
            one.start()
            pump(upstream, client)
            one.join(timeout=2)
            client.close()
            upstream.close()
        threading.Thread(target=forward, daemon=True).start()


def connect(authority):
    stream = socket.socket(socket.AF_UNIX)
    stream.settimeout(15)
    stream.connect('/egress.sock')
    header = 'CONNECT ' + authority + ' HTTP/1.1\r\nHost: ' + authority + '\r\n\r\n'
    stream.sendall(header.encode())
    response = b''
    while not response.endswith(b'\r\n\r\n'):
        chunk = stream.recv(1)
        if not chunk:
            raise EOFError('broker closed before CONNECT response')
        response += chunk
    return stream, response


listener = socket.socket()
listener.bind(('127.0.0.1', 0))
listener.listen(32)
threading.Thread(target=relay, daemon=True).start()
live = sys.argv[1] == 'live'
origin = 'example.com' if live else 'fixture.example'
stream, response = connect(origin + ':443')
assert b' 200 ' in response, response
context = ssl.create_default_context(cafile=None if live else '/fixture-ca.pem')
with context.wrap_socket(stream, server_hostname=origin) as tls:
    tls.sendall(('HEAD / HTTP/1.1\r\nHost: ' + origin + '\r\nConnection: close\r\n\r\n').encode())
    assert b' 200 ' in tls.recv(1024).split(b'\r\n')[0]

blocked = [
    '127.0.0.1:443', '10.0.0.1:443', '172.16.0.1:443', '192.168.0.1:443',
    '169.254.1.1:443', '169.254.169.254:80', '224.0.0.1:443', '[::1]:443',
    '[fc00::1]:443', '[fe80::1]:443', '[ff02::1]:443', '[fd00:ec2::254]:443',
    'mixed.example:443', '168.63.129.16:80', '192.88.99.1:443', '[2001:20::1]:443',
]
for target in blocked:
    stream, response = connect(target)
    stream.close()
    assert b' 403 ' in response, (target, response)
# The same DNS name must be resolved again for the next tunnel.
stream, response = connect('rebind.example:443')
stream.close()
assert b' 200 ' in response
stream, response = connect('rebind.example:443')
stream.close()
assert b' 403 ' in response

for target in [('1.1.1.1', 443), ('10.0.0.1', 443), ('169.254.169.254', 80),
               ('127.0.0.1', 443), ('2606:4700:4700::1111', 443)]:
    try:
        socket.create_connection(target, timeout=.3).close()
    except OSError:
        pass
    else:
        raise AssertionError(('direct route escaped namespace', target))

node_script = r"""
const assert = require('node:assert/strict');
const net = require('node:net');
(async () => {
  const live = process.env.HOSTPILOT_EGRESS_PROBE_MODE === "live";
  {
    const origin = live ? 'https://example.com' : 'https://fixture.example';
    const result = await fetch(origin, {signal: AbortSignal.timeout(15000)});
    assert.equal(result.status, 200);
    await result.body.cancel();
  }
  for (const url of ['https://127.0.0.1', 'https://10.0.0.1',
                    'https://169.254.169.254', 'https://[::1]',
                    'https://node-blocked.example']) {
    await assert.rejects(fetch(url, {signal: AbortSignal.timeout(5000)}));
  }
  // Controlled TLS responses exercise actual Node redirect following.
  if (!live) {
    for (const [path, target] of [
      ['/redirect-loopback', 'https://127.0.0.1/'],
      ['/redirect-metadata', 'https://169.254.169.254/']
    ]) {
      const redirect = 'https://fixture.example' + path;
      const first = await fetch(redirect, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
      assert.equal(first.status, 302);
      assert.equal(first.headers.get('location'), target);
      await first.body.cancel();
      await assert.rejects(fetch(redirect, {signal: AbortSignal.timeout(5000)}));
    }
  }
  // Ignoring proxy settings cannot grant a route out of this namespace.
  await assert.rejects(new Promise((resolve, reject) => {
    const sock = net.connect({host: '1.1.1.1', port: 443});
    sock.setTimeout(500, () => sock.destroy(new Error('timeout')));
    sock.once('connect', () => { sock.destroy(); resolve(); });
    sock.once('error', reject);
  }));
  console.log(JSON.stringify({node_public: live, node_fixture: !live, node_denied: 5,
                              redirect_denied: !live,
                              node_direct_denied: true}));
})().catch(error => { console.error(error); process.exitCode = 1; });
"""
env = {'PATH': '/usr/bin', 'HOME': '/tmp', 'LANG': 'C.UTF-8',
       'HTTPS_PROXY': 'http://127.0.0.1:' + str(listener.getsockname()[1]),
       'HTTP_PROXY': 'http://127.0.0.1:' + str(listener.getsockname()[1]), 'NO_PROXY': '',
       'HOSTPILOT_EGRESS_PROBE_MODE': sys.argv[1], 'NODE_EXTRA_CA_CERTS': '/fixture-ca.pem'}
node = subprocess.run(['/runtime/node', '--use-env-proxy', '-e', node_script],
                      env=env, capture_output=True, text=True, timeout=65)
assert node.returncode == 0, node.stderr
print(json.dumps({'python_public': live, 'python_fixture': not live, 'python_denied': len(blocked),
                  'rebind_denied': True, 'python_direct_denied': 5,
                  'node': json.loads(node.stdout)}))
'''


@pytest.mark.parametrize("mode", ["blocked", "live"])
def test_isolated_python_and_pinned_node_use_only_unix_broker(tmp_path, monkeypatch, mode):
    bwrap = shutil.which("bwrap")
    node = shutil.which("node")
    if not bwrap or not node:
        pytest.skip("Requires Bubblewrap and the verified Node runtime")
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=True)
    if version.stdout.strip() != VERIFIED_NODE_VERSION:
        pytest.skip(f"Requires verified Node {VERIFIED_NODE_VERSION}")
    probe = subprocess.run(
        [
            bwrap,
            "--unshare-all",
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind",
            "/lib",
            "/lib",
            "--ro-bind",
            "/lib64",
            "/lib64",
            "/usr/bin/true",
        ],
        capture_output=True,
        text=True,
    )
    if probe.returncode:
        pytest.skip("Bubblewrap namespace unavailable: " + probe.stderr.strip())
    if mode == "live":
        # A failed independent host TLS prerequisite is an environment skip.
        # Once this succeeds, failures through the broker remain real failures.
        try:
            with socket.create_connection(("example.com", 443), timeout=5) as stream:
                with ssl.create_default_context().wrap_socket(
                    stream, server_hostname="example.com"
                ):
                    pass
        except OSError as exc:
            pytest.skip(f"Direct host HTTPS prerequisite unavailable: {type(exc).__name__}: {exc}")
    openssl = shutil.which("openssl")
    if not openssl:
        pytest.skip("Requires OpenSSL for the controlled TLS fixture")
    certificate = tmp_path / "fixture-ca.pem"
    key = tmp_path / "fixture-key.pem"
    subprocess.run(
        [
            openssl,
            "req",
            "-x509",
            "-newkey",
            "rsa:2048",
            "-nodes",
            "-days",
            "1",
            "-subj",
            "/CN=fixture.example",
            "-addext",
            "subjectAltName=DNS:fixture.example",
            "-keyout",
            str(key),
            "-out",
            str(certificate),
        ],
        capture_output=True,
        check=True,
        timeout=10,
    )
    helper = tmp_path / "client.py"
    helper.write_text(_CLIENT)

    async def scenario():
        loop = asyncio.get_running_loop()
        resolver = loop.getaddrinfo
        public_ip = "1.1.1.1"
        if mode == "live":
            public = await resolver("example.com", 443, type=socket.SOCK_STREAM)
            public_ip = public[0][4][0]
        looked_up = []
        rebind_calls = 0

        async def controlled_resolver(host, port, **kwargs):
            nonlocal rebind_calls
            looked_up.append(host)
            if host == "fixture.example":
                return [
                    (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("1.1.1.1", port))
                ]
            if host == "node-blocked.example":
                return [
                    (
                        socket.AF_INET,
                        socket.SOCK_STREAM,
                        socket.IPPROTO_TCP,
                        "",
                        ("127.0.0.1", port),
                    )
                ]
            if host in {"mixed.example", "rebind.example"}:
                rebind_calls += host == "rebind.example"
                ips = (
                    [public_ip, "127.0.0.1"]
                    if host == "mixed.example"
                    else ([public_ip] if rebind_calls == 1 else ["127.0.0.1"])
                )
                return [
                    (
                        socket.AF_INET6 if ":" in ip else socket.AF_INET,
                        socket.SOCK_STREAM,
                        socket.IPPROTO_TCP,
                        "",
                        (ip, port, 0, 0) if ":" in ip else (ip, port),
                    )
                    for ip in ips
                ]
            return await resolver(host, port, **kwargs)

        monkeypatch.setattr(loop, "getaddrinfo", controlled_resolver)
        # Real numeric connections remain real; record each to prove denied
        # destinations never reach connect(), including redirected connections.
        real_connect = asyncio.open_connection
        connections = []

        fixture_requests = []

        async def fixture_response(reader, writer):
            try:
                header = await reader.readuntil(b"\r\n\r\n")
                path = header.split(b" ")[1]
                fixture_requests.append(path)
                target = {
                    b"/redirect-loopback": b"https://127.0.0.1/",
                    b"/redirect-metadata": b"https://169.254.169.254/",
                }.get(path)
                if target:
                    writer.write(
                        b"HTTP/1.1 302 Found\r\nLocation: "
                        + target
                        + b"\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    )
                else:
                    writer.write(
                        b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                    )
                await writer.drain()
            finally:
                writer.close()
                await writer.wait_closed()

        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls_context.load_cert_chain(certificate, key)
        fixture_server = await asyncio.start_server(
            fixture_response, "127.0.0.1", 0, ssl=tls_context
        )
        fixture_port = fixture_server.sockets[0].getsockname()[1]

        class PinnedFixtureWriter:
            def __init__(self, writer):
                self.writer = writer

            def get_extra_info(self, name):
                assert name == "peername"
                return ("1.1.1.1", 443)

            def __getattr__(self, name):
                return getattr(self.writer, name)

        async def checked_connect(host, port, **kwargs):
            connections.append((host, port))
            if mode == "blocked":
                # A controlled public destination stands in for an Internet
                # server only in this case. Policy and relay remain real.
                assert (host, port) == ("1.1.1.1", 443)
                assert kwargs == {"family": socket.AF_INET, "flags": socket.AI_NUMERICHOST}
                reader, writer = await real_connect("127.0.0.1", fixture_port)
                return reader, PinnedFixtureWriter(writer)
            return await real_connect(host, port, **kwargs)

        monkeypatch.setattr(asyncio, "open_connection", checked_connect)
        async with fixture_server, UnixSocketEgressBroker(tmp_path / "egress.sock") as broker:
            args = [
                bwrap,
                "--die-with-parent",
                "--unshare-all",
                "--new-session",
                "--cap-drop",
                "ALL",
                "--clearenv",
                "--ro-bind",
                "/usr",
                "/usr",
                "--ro-bind",
                "/lib",
                "/lib",
                "--ro-bind",
                "/lib64",
                "/lib64",
                "--ro-bind",
                "/etc/ssl/certs",
                "/etc/ssl/certs",
                "--proc",
                "/proc",
                "--dev",
                "/dev",
                "--tmpfs",
                "/tmp",
                "--dir",
                "/runtime",
                "--ro-bind",
                node,
                "/runtime/node",
                "--ro-bind",
                str(certificate),
                "/fixture-ca.pem",
                "--ro-bind",
                str(helper),
                "/client.py",
                "--ro-bind",
                str(broker.socket_path),
                "/egress.sock",
                "--setenv",
                "HOME",
                "/tmp",
                "--setenv",
                "PATH",
                "/usr/bin",
                "--setenv",
                "LANG",
                "C.UTF-8",
                "--chdir",
                "/",
                "/usr/bin/python3",
                "/client.py",
                mode,
            ]
            process = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(), 90)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            assert process.returncode == 0, stderr.decode()
            assert not stderr, stderr.decode()
            assert json.loads(stdout) == {
                "python_public": mode == "live",
                "python_fixture": mode == "blocked",
                "python_denied": 16,
                "rebind_denied": True,
                "python_direct_denied": 5,
                "node": {
                    "node_public": mode == "live",
                    "node_fixture": mode == "blocked",
                    "node_denied": 5,
                    "redirect_denied": mode == "blocked",
                    "node_direct_denied": True,
                },
            }
            # This proves Node actually consulted the relay/broker; a fetch
            # failure alone could merely mean proxy support was ignored.
            assert "node-blocked.example" in looked_up
            assert connections
            if mode == "blocked":
                assert fixture_requests.count(b"/redirect-loopback") == 2
                assert fixture_requests.count(b"/redirect-metadata") == 2
                assert set(connections) == {("1.1.1.1", 443)}
            assert all(
                ip not in {"127.0.0.1", "10.0.0.1", "169.254.169.254", "::1"}
                for ip, _ in connections
            )

    asyncio.run(scenario())


# These fixtures run a tiny protocol server, never the configured sample package.
# The test controller verifies lifecycle plumbing only: it deliberately supplies
# no aggregate resource enforcement and therefore is not host readiness evidence.
@pytest.mark.parametrize(
    "lifecycle",
    ["normal", "startup_timeout", "startup_cancel", "startup_exit", "factory_close_start"],
)
def test_profile_factory_runs_harmless_protocol_fixture_and_reaps(tmp_path, monkeypatch, lifecycle):
    import hashlib
    import os
    from dataclasses import replace
    from pathlib import Path

    from hostpilot.sandbox.stdio_process import StdioProcessFactory, StdioSandboxUnavailable
    from hostpilot.sandbox.stdio_profiles import (
        StdioArtifact,
        StdioProfileResources,
        StdioProfileVerification,
        StdioRuntimeArtifacts,
        StdioSandboxProfile,
    )

    bwrap, node = shutil.which("bwrap"), shutil.which("node")
    if not bwrap or not node:
        pytest.skip("Requires Bubblewrap and pinned Node")
    if subprocess.check_output([node, "--version"], text=True).strip() != VERIFIED_NODE_VERSION:
        pytest.skip("Requires verified Node version")
    probe = subprocess.run(
        [
            bwrap,
            "--unshare-all",
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind",
            "/lib",
            "/lib",
            "--ro-bind",
            "/lib64",
            "/lib64",
            "/usr/bin/true",
        ],
        capture_output=True,
    )
    if probe.returncode:
        pytest.skip("Bubblewrap namespaces unavailable")
    store = tmp_path / "store"
    node_root, package_root, edge_root = (store / name for name in ("node", "package", "edge"))
    for directory in (node_root, package_root, edge_root):
        directory.mkdir(parents=True)
    shutil.copyfile(Path(node).resolve(), node_root / "node")
    (node_root / "node").chmod(0o700)
    (edge_root / "msedge").write_text(
        "#!/runtime/node/node\nconsole.log(JSON.stringify(process.argv.slice(2)))"
    )
    (edge_root / "msedge").chmod(0o700)
    (package_root / "server.js").write_text(r"""
const readline = require('node:readline');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const rl = readline.createInterface({input: process.stdin});
rl.on('line', async line => {
  const m = JSON.parse(line);
  if (!Object.hasOwn(m, 'id')) return;
  let result;
  if (m.method === 'initialize' && process.env.FIXTURE_MODE === 'startup_exit') process.exit(1);
  if (m.method === 'initialize' && process.env.FIXTURE_MODE?.startsWith('startup_')) return;
  if (m.method === 'initialize' && process.env.FIXTURE_MODE === 'factory_close_start') return;
  if (m.method === 'initialize') result = {protocolVersion: '2025-03-26',
    capabilities: {tools: {}}, serverInfo: {name: 'harmless-fixture', version: '1'}};
  else if (m.method === 'tools/list') result = {tools: [
    {name: 'fixture_tool', inputSchema: {type: 'object'}},
    {name: 'unassigned', inputSchema: {type: 'object'}}]};
  else if (m.method === 'tools/call') {
    if (m.params.arguments?.hang) return;
    if (m.params.arguments?.fail) {
      console.log(JSON.stringify({jsonrpc: '2.0', id: m.id, result: {isError: true, content: []}}));
      return;
    }
    try {await fetch('https://fixture-denied.example/',
      {signal: AbortSignal.timeout(200)});} catch {}
    const args = JSON.parse(execFileSync(process.env.EDGE_PATH,
      ['--headless', 'https://fixture.example/'], {encoding: 'utf8'}));
    let blocked = false;
    try {execFileSync(process.env.EDGE_PATH, ['--proxy-server=http://evil']);}
    catch (e) {blocked = e.status === 64;}
    let direct = false;
    const net = require('node:net');
    try {await new Promise((resolve, reject) => {
      const s = net.connect({host: '1.1.1.1', port: 443});
      s.on('connect', () => {s.destroy(); resolve();}); s.on('error', reject);
    }); direct = true;} catch {}
    result = {content: [{type: 'text', text: JSON.stringify({args, blocked, direct,
      secret: process.env.FIXTURE_TOKEN === 'fixture-value',
      unrelated: Object.hasOwn(process.env, 'UNRELATED_HOST_SECRET'),
      privateHome: process.env.HOME === '/tmp',
      hostFile: fs.existsSync('/home/mameng/.config'),
      proxy: process.env.HTTPS_PROXY.startsWith('http://127.0.0.1:')})}]};
  } else result = {};
  console.log(JSON.stringify({jsonrpc: '2.0', id: m.id, result}));
});
""")

    def artifact(path):
        return StdioArtifact(
            path,
            {
                str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in path.iterdir()
            },
        )

    limits = StdioProfileResources(
        cpu_percent=20,
        memory_bytes=100000000,
        max_processes=12,
        temporary_bytes=1000000,
        startup_timeout=5,
        call_timeout=0.5,
        acquisition_timeout=0.2,
        cleanup_timeout=2,
        drain_timeout=0.1,
        pool_size=1,
        concurrency=1,
    )
    if lifecycle == "startup_timeout":
        limits = replace(limits, startup_timeout=0.3)
    profile = StdioSandboxProfile(
        "harmless-capture",
        frozenset({"fixture_tool"}),
        runtime=StdioRuntimeArtifacts(
            artifact(node_root), artifact(package_root), artifact(edge_root)
        ),
        resources=limits,
        requires_browser=True,
        secret_names=frozenset({"FIXTURE_TOKEN", "FIXTURE_MODE"}),
        verification=StdioProfileVerification(
            "test-fixture-only", "fixture-controller", limits, limits
        ),
    )
    boundaries = []

    class Boundary:
        closed = False

        def wrap_command(self, command):
            return command

        async def aclose(self):
            self.closed = True

    class Controller:
        controller_id = "fixture-controller"
        supported_dimensions = frozenset({"cpu", "memory", "pids", "temporary_storage"})

        async def unavailable_reason(self):
            return None

        async def prepare(self, resources):
            boundary = Boundary()
            boundaries.append(boundary)
            return boundary

    monkeypatch.setenv("UNRELATED_HOST_SECRET", "must-not-enter")

    async def scenario():
        spawned = asyncio.Event()
        processes = []
        original_spawn = asyncio.create_subprocess_exec

        async def observe_spawn(*args, **kwargs):
            process = await original_spawn(*args, **kwargs)
            processes.append(process)
            spawned.set()
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", observe_spawn)
        loop = asyncio.get_running_loop()
        original_resolver = loop.getaddrinfo
        denied_lookups = []

        async def resolve(host, port, **kwargs):
            if host == "fixture-denied.example":
                denied_lookups.append(host)
                return [
                    (
                        socket.AF_INET,
                        socket.SOCK_STREAM,
                        socket.IPPROTO_TCP,
                        "",
                        ("127.0.0.1", port),
                    )
                ]
            return await original_resolver(host, port, **kwargs)

        monkeypatch.setattr(loop, "getaddrinfo", resolve)
        broker = UnixSocketEgressBroker(tmp_path / "factory-broker.sock")
        factory = StdioProcessFactory(artifact_root=store, controller=Controller(), egress=broker)
        try:
            if lifecycle != "normal":
                task = asyncio.create_task(
                    factory.start(profile, limits, secrets={"FIXTURE_MODE": lifecycle})
                )
                await asyncio.wait_for(spawned.wait(), limits.startup_timeout + 1)
                if lifecycle == "startup_cancel":
                    task.cancel()
                if lifecycle == "factory_close_start":
                    await factory.aclose()
                    assert task.done(), "factory shutdown returned before starting process reaped"
                expected = (
                    TimeoutError
                    if lifecycle == "startup_timeout"
                    else StdioSandboxUnavailable
                    if lifecycle == "startup_exit"
                    else asyncio.CancelledError
                )
                with pytest.raises(expected):
                    await task
                assert boundaries[-1].closed
                assert processes[-1].returncode is not None
                with pytest.raises(ProcessLookupError):
                    os.kill(processes[-1].pid, 0)
                return
            lease = await factory.start(profile, limits, secrets={"FIXTURE_TOKEN": "fixture-value"})
            tools = await lease.list_tools()
            assert [t.name for t in tools.tools] == ["fixture_tool"]
            with pytest.raises(PermissionError):
                await lease.call_tool("unassigned", {})
            result = await lease.call_tool("fixture_tool", {})
            value = json.loads(result.content[0].text)
            assert denied_lookups == ["fixture-denied.example"]
            assert value["blocked"] and not value["direct"]
            assert value["secret"] and not value["unrelated"]
            assert value["privateHome"] and not value["hostFile"] and value["proxy"]
            args = value["args"]
            assert "--disable-quic" in args
            assert "--proxy-bypass-list=<-loopback>" in args
            assert "--force-webrtc-ip-handling-policy=disable_non_proxied_udp" in args
            assert "--user-data-dir=/tmp/edge-profile" in args
            assert any(a.startswith("--proxy-server=http://127.0.0.1:") for a in args)
            pid = lease.pid
            with pytest.raises(TimeoutError):
                await lease.call_tool("fixture_tool", {"hang": True})
            assert not lease.healthy and boundaries[-1].closed
            with pytest.raises(ProcessLookupError):
                os.kill(pid, 0)
            lease = await factory.start(profile, limits)
            call = asyncio.create_task(lease.call_tool("fixture_tool", {"hang": True}))
            await asyncio.sleep(0.02)
            call.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call
            assert not lease.healthy and boundaries[-1].closed
            lease = await factory.start(profile, limits)
            failed = await lease.call_tool("fixture_tool", {"fail": True})
            assert failed.isError and not lease.healthy and boundaries[-1].closed
        finally:
            await factory.aclose()
        assert not broker.socket_path.exists()

    asyncio.run(scenario())
