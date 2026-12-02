"""Trusted STDIO capability profiles and generation-scoped exclusive process leases.

Resource values come from profile measurements, never package metadata or guessed
host defaults. This module does not grant readiness: the process factory verifies
artifacts, current host controls, and the trusted measurement envelope at startup.
"""

from __future__ import annotations

import asyncio
import math
from collections.abc import AsyncIterator, Awaitable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, fields
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Protocol, TypeVar

if TYPE_CHECKING:
    from hostpilot.sandbox.stdio_process import StdioMcpClientLease

_T = TypeVar("_T")


async def finish_cleanup(operation: Awaitable[_T]) -> _T:
    """Complete owned teardown even if its waiting caller is cancelled repeatedly."""
    task = asyncio.ensure_future(operation)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result


@dataclass(frozen=True, slots=True)
class StdioProfileResources:
    """Measured process-tree limits and bounded pool/lifecycle settings."""

    cpu_percent: int
    memory_bytes: int
    max_processes: int
    temporary_bytes: int
    startup_timeout: float
    call_timeout: float
    acquisition_timeout: float
    cleanup_timeout: float
    drain_timeout: float
    pool_size: int
    concurrency: int

    def __post_init__(self) -> None:
        for item in fields(self):
            value = getattr(self, item.name)
            if isinstance(value, bool) or not isinstance(value, (float, int)):
                raise ValueError("Resource settings must be finite positive numbers")
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Resource settings must be finite positive numbers")
            if not item.name.endswith("timeout") and not isinstance(value, int):
                raise ValueError("Resource counts must be positive integers")


@dataclass(frozen=True, slots=True)
class StdioArtifact:
    """Immutable provisioned tree, with an exact trusted relative-file digest inventory."""

    source: Path
    sha256: Mapping[str, str]

    def __post_init__(self) -> None:
        object.__setattr__(self, "sha256", MappingProxyType(dict(self.sha256)))


@dataclass(frozen=True, slots=True)
class StdioRuntimeArtifacts:
    """Dedicated runtime/package artifacts; never host browser profiles or npm cache."""

    node: StdioArtifact
    package: StdioArtifact
    browser: StdioArtifact | None = None


@dataclass(frozen=True, slots=True)
class StdioProfileVerification:
    """Trusted measurement envelope, issued only after independent profile verification.

    These fields belong to host-managed code/evidence, not persisted user settings.
    A controller must additionally verify its current host before every launch.
    """

    evidence_id: str
    controller_id: str
    minimum: StdioProfileResources
    maximum: StdioProfileResources

    def __post_init__(self) -> None:
        if not self.evidence_id or not self.controller_id:
            raise ValueError("Verification must identify its evidence and controller")
        if any(
            getattr(self.minimum, f.name) > getattr(self.maximum, f.name)
            for f in fields(self.minimum)
        ):
            raise ValueError("Invalid measurement envelope")

    def permits(self, resources: StdioProfileResources) -> bool:
        """Reject every setting outside the separately measured envelope."""
        return all(
            getattr(self.minimum, f.name)
            <= getattr(resources, f.name)
            <= getattr(self.maximum, f.name)
            for f in fields(resources)
        )


@dataclass(frozen=True, slots=True)
class StdioSandboxProfile:
    """Host-owned capability policy, independent from adjustable resource values."""

    profile_id: str
    tool_names: frozenset[str]
    runtime: StdioRuntimeArtifacts | None = None
    resources: StdioProfileResources | None = None
    verification: StdioProfileVerification | None = None
    requires_browser: bool = False
    secret_names: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if not self.profile_id or not self.tool_names:
            raise ValueError("Profiles need an identity and explicit tool assignments")


# Task 1 produced no measured limits or verified provisioned runtime. Fresh trusted
# host evidence can replace these descriptors; user settings cannot enable them.
SAMPLE_STDIO_PROFILES: Mapping[str, StdioSandboxProfile] = MappingProxyType(
    {
        "web-screenshot-search": StdioSandboxProfile(
            "web-screenshot-search", frozenset({"search_web"})
        ),
        "web-screenshot-capture": StdioSandboxProfile(
            "web-screenshot-capture", frozenset({"capture_screenshot"}), requires_browser=True
        ),
    }
)


class _ProcessFactory(Protocol):
    async def start(
        self, profile: StdioSandboxProfile, resources: StdioProfileResources | None
    ) -> StdioMcpClientLease: ...


@dataclass(eq=False)
class _ProfileState:
    profile: StdioSandboxProfile
    idle: list[StdioMcpClientLease] = field(default_factory=list)
    active: dict[StdioMcpClientLease, asyncio.Task[object]] = field(default_factory=dict)
    starting: set[asyncio.Task[object]] = field(default_factory=set)
    draining: bool = False


class StdioProfilePool:
    """Keep one persistent process per slot; each lease has one exclusive caller."""

    def __init__(
        self,
        factory: _ProcessFactory,
        profiles: Mapping[str, StdioSandboxProfile],
        *,
        generation: int,
    ) -> None:
        self._factory = factory
        self._generation = generation
        self._states = self._new_states(profiles, generation)
        self._condition = asyncio.Condition()
        self._closed = False
        self._drainers: set[asyncio.Task[None]] = set()
        self._close_task: asyncio.Task[None] | None = None

    @staticmethod
    def _new_states(
        profiles: Mapping[str, StdioSandboxProfile], generation: int
    ) -> dict[tuple[str, int], _ProfileState]:
        if any(name != profile.profile_id for name, profile in profiles.items()):
            raise ValueError("Profile mapping keys must match profile identities")
        return {(name, generation): _ProfileState(profile) for name, profile in profiles.items()}

    def _unavailable(self, state: _ProfileState) -> bool:
        return self._closed or state.draining

    @asynccontextmanager
    async def acquire(self, profile_id: str, generation: int) -> AsyncIterator[StdioMcpClientLease]:
        """Bound admission and startup; dirty or generation-stale sessions never return."""
        owner = asyncio.current_task()
        assert owner is not None
        state = self._states.get((profile_id, generation))
        if self._closed or state is None or state.draining:
            raise RuntimeError("STDIO profile generation is unavailable")
        limits = state.profile.resources
        if limits is None:
            raise RuntimeError("STDIO profile has no measured resource settings")
        lease = None
        reserved = False
        try:
            async with asyncio.timeout(limits.acquisition_timeout):
                async with self._condition:
                    while True:
                        if self._unavailable(state):
                            raise RuntimeError("STDIO profile generation is draining")
                        admitted = len(state.active) + len(state.starting)
                        if admitted < limits.concurrency:
                            if state.idle:
                                lease = state.idle.pop()
                                state.active[lease] = owner
                                if not lease.healthy:
                                    await finish_cleanup(lease.aclose())
                                    state.active.pop(lease, None)
                                    lease = None
                                    self._condition.notify_all()
                                    continue
                                break
                            if admitted < limits.pool_size:
                                state.starting.add(owner)
                                reserved = True
                                break
                        await self._condition.wait()
            if lease is None:
                async with asyncio.timeout(limits.startup_timeout):
                    lease = await self._factory.start(state.profile, limits)
                async with self._condition:
                    state.starting.discard(owner)
                    reserved = False
                    if self._unavailable(state):
                        await finish_cleanup(lease.aclose())
                        lease = None
                        raise RuntimeError("STDIO generation changed during startup")
                    state.active[lease] = owner
            if not lease.healthy:
                raise RuntimeError("STDIO process is unhealthy")
            try:
                yield lease
            except BaseException:
                lease.healthy = False
                raise
        finally:

            async def release() -> None:
                if reserved:
                    async with self._condition:
                        state.starting.discard(owner)
                        self._condition.notify_all()
                if lease is not None:
                    async with self._condition:
                        if lease.healthy and not state.draining and not self._closed:
                            state.active.pop(lease, None)
                            state.idle.append(lease)
                            self._condition.notify_all()
                            return
                    # Reap before freeing a dirty process slot. Check reuse under
                    # the condition so reconfiguration cannot race an idle return.
                    try:
                        await lease.aclose()
                    finally:
                        async with self._condition:
                            state.active.pop(lease, None)
                            self._condition.notify_all()

            await finish_cleanup(release())

    async def reconfigure(
        self, profiles: Mapping[str, StdioSandboxProfile], *, generation: int
    ) -> None:
        """Publish a new generation atomically, allowing old owners a bounded drain."""
        if self._closed or generation <= self._generation:
            raise ValueError("Generation must increase on an open pool")
        new = self._new_states(profiles, generation)
        async with self._condition:
            old = [state for state in self._states.values() if not state.draining]
            for state in old:
                state.draining = True
            self._states.update(new)
            self._generation = generation
            self._condition.notify_all()
        for state in old:
            self._schedule_drain(state)

    def _schedule_drain(self, state: _ProfileState) -> asyncio.Task[None]:
        task = asyncio.create_task(self._drain(state))
        self._drainers.add(task)

        def completed(done: asyncio.Task[None]) -> None:
            # Retain failed teardown for aclose() to report, rather than losing it
            # as an unobserved background-task exception.
            if not done.cancelled() and done.exception() is None:
                self._drainers.discard(done)

        task.add_done_callback(completed)
        return task

    async def _drain(self, state: _ProfileState) -> None:
        idle, state.idle = state.idle, []
        await asyncio.gather(*(lease.aclose() for lease in idle))
        limits = state.profile.resources
        if limits is not None:
            try:
                async with asyncio.timeout(limits.drain_timeout):
                    async with self._condition:
                        await self._condition.wait_for(
                            lambda: not state.active and not state.starting
                        )
            except TimeoutError:
                owners = set(state.active.values()) | state.starting
                for owner in owners:
                    owner.cancel()
                # A caller can suppress cancellation; close the owned process anyway.
                await asyncio.gather(*(lease.aclose() for lease in tuple(state.active)))
                # Factory cancellation includes its own bounded, shielded reaping.
                # Await it before shutdown claims that no process is starting.
                if state.starting:
                    await asyncio.gather(*tuple(state.starting), return_exceptions=True)
        async with self._condition:
            self._states = {key: value for key, value in self._states.items() if value is not state}
            self._condition.notify_all()

    async def aclose(self) -> None:
        """Drain every generation, then cancel owners and reap all remaining sessions."""
        if self._close_task is None:
            self._close_task = asyncio.create_task(self._close())
        await finish_cleanup(self._close_task)

    async def _close(self) -> None:
        async with self._condition:
            self._closed = True
            states = [state for state in self._states.values() if not state.draining]
            for state in states:
                state.draining = True
            self._condition.notify_all()
        for state in states:
            self._schedule_drain(state)
        await asyncio.gather(*tuple(self._drainers))
