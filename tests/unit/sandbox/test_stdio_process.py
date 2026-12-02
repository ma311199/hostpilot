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
