"""Trusted launch plans and fail-closed readiness; never execute the sample."""

import asyncio
import hashlib
from dataclasses import replace

import pytest

from hostpilot.sandbox.stdio_process import StdioProcessFactory, StdioSandboxUnavailable
from hostpilot.sandbox.stdio_profiles import (
    SAMPLE_STDIO_PROFILES,
    StdioArtifact,
    StdioProfileResources,
    StdioProfileVerification,
    StdioRuntimeArtifacts,
    StdioSandboxProfile,
)


def resources(**changes):
    values = dict(
        cpu_percent=20,
        memory_bytes=100000000,
        max_processes=12,
        temporary_bytes=1000000,
        startup_timeout=1,
        call_timeout=1,
        acquisition_timeout=0.1,
        cleanup_timeout=1,
        drain_timeout=0.1,
        pool_size=1,
        concurrency=1,
    )
    values.update(changes)
    return StdioProfileResources(**values)


def profile_fixture(tmp_path, *, browser=False):
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()

    def artifact(name, file):
        path = artifacts / name
        path.mkdir()
        (path / file).write_text("harmless fixture")
        return StdioArtifact(path, {file: hashlib.sha256(b"harmless fixture").hexdigest()})

    runtime = StdioRuntimeArtifacts(
        node=artifact("node", "node"),
        package=artifact("package", "server.js"),
        browser=artifact("edge", "msedge") if browser else None,
    )
    limits = resources()
    verification = StdioProfileVerification(
        evidence_id="harmless-test-measurement",
        controller_id="test-tree-controller",
        minimum=limits,
        maximum=limits,
    )
    return StdioSandboxProfile(
        profile_id="fixture-capture" if browser else "fixture-search",
        tool_names=frozenset({"fixture_tool"}),
        runtime=runtime,
        resources=limits,
        verification=verification,
        requires_browser=browser,
        secret_names=frozenset({"FIXTURE_TOKEN"}),
    ), artifacts


class Controller:
    controller_id = "test-tree-controller"
    supported_dimensions = frozenset({"cpu", "memory", "pids", "temporary_storage"})

    async def unavailable_reason(self):
        return None


def test_samples_remain_unavailable_without_measured_resources(tmp_path):
    async def scenario():
        factory = StdioProcessFactory(artifact_root=tmp_path)
        for profile in SAMPLE_STDIO_PROFILES.values():
            assert profile.resources is None
            assert profile.verification is None
            with pytest.raises(StdioSandboxUnavailable):
                await factory.start(profile, None)

    asyncio.run(scenario())


def test_launch_plan_clears_environment_isolates_network_and_mounts_only_artifacts(
    tmp_path, monkeypatch
):
    profile, root = profile_fixture(tmp_path)
    monkeypatch.setenv("HOSTPILOT_PRIVATE_TOKEN", "must-not-leak")
    factory = StdioProcessFactory(artifact_root=root, controller=Controller())
    plan = factory.build_command(
        profile,
        profile.resources,
        relay_path=tmp_path / "relay.js",
        broker_socket=tmp_path / "broker.sock",
        secrets={"FIXTURE_TOKEN": "profile-secret"},
    )
    assert "--unshare-all" in plan and "--share-net" not in plan
    assert "--clearenv" in plan
    assert "--tmpfs" in plan and "/tmp" in plan
    assert "--cap-drop" in plan and "ALL" in plan
    assert "--ro-bind" in plan
    assert "/runtime/node" in plan and "/runtime/package" in plan
    assert "/run/egress.sock" in plan
    assert "profile-secret" in plan and "must-not-leak" not in plan
    assert str(root.parent.parent / ".config") not in plan
    assert "npx" not in plan
    assert plan[-3:] == ("/runtime/node/node", "--use-env-proxy", "/run/relay.js")


@pytest.mark.parametrize(
    "change",
    [
        dict(pool_size=0),
        dict(concurrency=0),
        dict(startup_timeout=float("inf")),
        dict(call_timeout=0),
        dict(cpu_percent=-1),
    ],
)
def test_invalid_resource_settings_are_rejected(change):
    with pytest.raises(ValueError):
        resources(**change)


def test_unmeasured_settings_and_unsupported_tree_controls_are_rejected(tmp_path):
    profile, root = profile_fixture(tmp_path)
    factory = StdioProcessFactory(artifact_root=root, controller=Controller())
    with pytest.raises(StdioSandboxUnavailable):
        factory.build_command(
            profile,
            resources(memory_bytes=200000000),
            relay_path=tmp_path / "relay.js",
            broker_socket=tmp_path / "s",
        )
    controller = Controller()
    controller.supported_dimensions = frozenset({"cpu"})
    factory = StdioProcessFactory(artifact_root=root, controller=controller)
    with pytest.raises(StdioSandboxUnavailable):
        factory.build_command(
            profile, profile.resources, relay_path=tmp_path / "r", broker_socket=tmp_path / "s"
        )


@pytest.mark.parametrize("bad", ["outside", "symlink", "modified", "extra"])
def test_untrusted_or_changed_runtime_mounts_are_rejected(tmp_path, bad):
    profile, root = profile_fixture(tmp_path)
    package = profile.runtime.package.source
    if bad == "outside":
        profile = replace(
            profile,
            runtime=replace(
                profile.runtime, package=StdioArtifact(tmp_path, {"anything": "0" * 64})
            ),
        )
    elif bad == "symlink":
        (package / "server.js").unlink()
        (package / "server.js").symlink_to("/etc/passwd")
    elif bad == "modified":
        (package / "server.js").write_text("changed")
    else:
        (package / "unverified.js").write_text("extra")
    factory = StdioProcessFactory(artifact_root=root, controller=Controller())
    with pytest.raises(StdioSandboxUnavailable):
        factory.build_command(
            profile, profile.resources, relay_path=tmp_path / "r", broker_socket=tmp_path / "s"
        )


def test_browser_requires_verified_runtime_and_secret_allowlist(tmp_path):
    profile, root = profile_fixture(tmp_path)
    factory = StdioProcessFactory(artifact_root=root, controller=Controller())
    with pytest.raises(StdioSandboxUnavailable):
        factory.build_command(
            replace(profile, requires_browser=True),
            profile.resources,
            relay_path=tmp_path / "r",
            broker_socket=tmp_path / "s",
        )
    with pytest.raises(StdioSandboxUnavailable):
        factory.build_command(
            profile,
            profile.resources,
            relay_path=tmp_path / "r",
            broker_socket=tmp_path / "s",
            secrets={"OTHER_TOKEN": "secret"},
        )


def test_factory_shutdown_waits_only_for_dedicated_startup_cleanup(tmp_path):
    async def scenario():
        entered, reaped, caught, continue_app = (asyncio.Event() for _ in range(4))

        class StartingFactory(StdioProcessFactory):
            async def _start(self, profile, limits, *, secrets=None):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    reaped.set()

        factory = StartingFactory(artifact_root=tmp_path)
        profile = SAMPLE_STDIO_PROFILES["web-screenshot-search"]

        async def application():
            try:
                await factory.start(profile, None)
            except asyncio.CancelledError:
                caught.set()
                await continue_app.wait()

        owner = asyncio.create_task(application())
        await entered.wait()
        close = asyncio.create_task(factory.aclose())
        try:
            await asyncio.wait_for(reaped.wait(), 1)
            await asyncio.wait_for(caught.wait(), 1)
            await asyncio.wait_for(asyncio.shield(close), 0.2)
            assert not owner.done()
        finally:
            continue_app.set()
            await asyncio.gather(owner, close, return_exceptions=True)

    asyncio.run(scenario())


def test_failed_process_boundary_close_can_be_retried_without_losing_ownership(tmp_path):
    import sys
    import tempfile

    from hostpilot.sandbox.stdio_process import StdioMcpClientLease

    async def scenario():
        class Boundary:
            fail = True
            closed = False

            def wrap_command(self, command):
                return command

            async def aclose(self):
                if self.fail:
                    raise RuntimeError("boundary still alive")
                self.closed = True

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            "import time; time.sleep(60)",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
        boundary = Boundary()
        lease = StdioMcpClientLease(
            SAMPLE_STDIO_PROFILES["web-screenshot-search"],
            resources(),
            process,
            boundary,
            tempfile.TemporaryDirectory(dir=tmp_path),
        )
        try:
            with pytest.raises(RuntimeError, match="boundary still alive"):
                await lease.aclose()
            assert not boundary.closed
            boundary.fail = False
            await lease.aclose()
            assert boundary.closed and process.returncode is not None
        finally:
            boundary.fail = False
            await process.wait()

    asyncio.run(scenario())


def test_failed_startup_cleanup_blocks_pool_admission_and_reports_unreaped_state(
    tmp_path, monkeypatch
):
    import socket
    from types import SimpleNamespace

    from hostpilot.sandbox.stdio_profiles import StdioProfilePool

    async def scenario():
        profile, artifacts = profile_fixture(tmp_path)
        launches, leases = [], []
        socket_path = tmp_path / "egress.sock"

        class Egress:
            async def start(self):
                pass

            async def aclose(self):
                pass

        class PreparedController(Controller):
            async def prepare(self, limits):
                return SimpleNamespace(wrap_command=lambda command: command)

        class FailedLease:
            def __init__(self, profile, limits, process, boundary, temporary):
                self.healthy = False
                self.temporary = temporary
                self._ready = asyncio.get_running_loop().create_future()
                self._ready.set_exception(RuntimeError("initialization failed"))
                leases.append(self)

            async def aclose(self):
                raise RuntimeError("boundary still alive")

        async def spawn(*args, **kwargs):
            launches.append(args)
            return SimpleNamespace(returncode=None)

        egress = Egress()
        egress.socket_path = socket_path
        factory = StdioProcessFactory(
            artifact_root=artifacts, controller=PreparedController(), egress=egress
        )
        pool = StdioProfilePool(factory, {profile.profile_id: profile}, generation=1)
        monkeypatch.setattr("hostpilot.sandbox.stdio_process.StdioMcpClientLease", FailedLease)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(socket_path))
            try:
                for _ in range(2):
                    with pytest.raises(RuntimeError):
                        async with pool.acquire(profile.profile_id, 1):
                            pytest.fail("failed startup cannot yield a lease")
                assert len(launches) == 1, "unreaped startup must prevent another process"
                await pool.reconfigure(
                    {profile.profile_id: replace(profile, secret_names=frozenset())}, generation=2
                )
                with pytest.raises(RuntimeError):
                    async with pool.acquire(profile.profile_id, 2):
                        pass
                assert len(launches) == 1, "generation changes cannot bypass failed cleanup"
                with pytest.raises(RuntimeError, match="unreaped"):
                    await pool.aclose()
                with pytest.raises(RuntimeError, match="boundary still alive"):
                    await factory.aclose()
            finally:
                for lease in leases:
                    lease.temporary.cleanup()

    asyncio.run(scenario())


def test_startup_timeout_cleanup_failure_latches_profile_unavailable(tmp_path):
    from hostpilot.sandbox.stdio_profiles import StdioProfilePool, StdioStartupCleanupError

    async def scenario():
        profile, artifacts = profile_fixture(tmp_path)
        profile = replace(profile, resources=resources(startup_timeout=0.02))
        entered = asyncio.Event()

        class CleanupFailureFactory(StdioProcessFactory):
            starts = 0

            async def _start(self, profile, limits, *, secrets=None):
                self.starts += 1
                entered.set()
                try:
                    await asyncio.Event().wait()
                except asyncio.CancelledError as exc:
                    raise StdioStartupCleanupError("startup boundary could not be reaped") from exc

        factory = CleanupFailureFactory(artifact_root=artifacts)
        pool = StdioProfilePool(factory, {profile.profile_id: profile}, generation=1)
        try:
            with pytest.raises(StdioStartupCleanupError, match="could not be reaped"):
                async with pool.acquire(profile.profile_id, 1):
                    pytest.fail("an unclean startup must not yield a lease")
            assert entered.is_set()
            with pytest.raises(RuntimeError, match="unavailable"):
                async with pool.acquire(profile.profile_id, 1):
                    pytest.fail("a profile with an unreaped startup must stay unavailable")
            assert factory.starts == 1, "an unreaped startup must not be retried"
        finally:
            with pytest.raises(StdioStartupCleanupError, match="unreaped"):
                await pool.aclose()

    asyncio.run(scenario())
