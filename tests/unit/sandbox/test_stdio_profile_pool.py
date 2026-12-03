"""Profile pool admission and teardown with deterministic harmless lease doubles."""

import asyncio
from dataclasses import replace

import pytest
from test_stdio_process import resources

from hostpilot.sandbox.stdio_profiles import StdioProfilePool, StdioSandboxProfile


class Lease:
    def __init__(self, pid):
        self.pid = pid
        self.healthy = True
        self.closed = False

    async def aclose(self):
        self.closed = True
        self.healthy = False


class Factory:
    def __init__(self):
        self.leases = []
        self.fail = False
        self.block = None

    async def start(self, profile, limits):
        if self.block:
            await self.block.wait()
        if self.fail:
            raise RuntimeError("failed startup")
        lease = Lease(len(self.leases) + 1)
        self.leases.append(lease)
        return lease


def profiles():
    return {
        name: StdioSandboxProfile(
            profile_id=name, tool_names=frozenset({name}), resources=resources()
        )
        for name in ("a", "b")
    }


def test_pool_reuses_only_same_profile_and_bounds_acquisition():
    async def scenario():
        factory = Factory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        async with pool.acquire("a", 1) as first:
            async with pool.acquire("b", 1) as other:
                assert first.pid != other.pid
                with pytest.raises(TimeoutError):
                    async with pool.acquire("a", 1):
                        pytest.fail("over-admitted")
        async with pool.acquire("a", 1) as again:
            assert again is first
        await pool.aclose()
        assert all(lease.closed for lease in factory.leases)

    asyncio.run(scenario())


@pytest.mark.parametrize("failure", ["error", "timeout", "cancel", "unhealthy"])
def test_dirty_or_cancelled_lease_is_closed_before_replacement(failure):
    async def scenario():
        factory = Factory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        try:
            async with pool.acquire("a", 1) as first:
                if failure == "unhealthy":
                    first.healthy = False
                elif failure == "cancel":
                    raise asyncio.CancelledError()
                elif failure == "timeout":
                    raise TimeoutError()
                else:
                    raise RuntimeError()
        except (RuntimeError, TimeoutError, asyncio.CancelledError):
            pass
        assert first.closed
        async with pool.acquire("a", 1) as second:
            assert second.pid != first.pid
        await pool.aclose()

    asyncio.run(scenario())


def test_failed_and_cancelled_start_release_reserved_slots():
    async def scenario():
        factory = Factory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        factory.fail = True
        with pytest.raises(RuntimeError):
            async with pool.acquire("a", 1):
                pass
        factory.fail = False
        factory.block = asyncio.Event()

        async def acquire():
            async with pool.acquire("a", 1):
                pass

        task = asyncio.create_task(acquire())
        await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        factory.block = None
        async with pool.acquire("a", 1):
            pass
        await pool.aclose()

    asyncio.run(scenario())


def test_generation_rollover_drains_active_old_leases_and_rejects_stale_requests():
    async def scenario():
        factory = Factory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        async with pool.acquire("a", 1) as old:
            changed = profiles()
            changed["a"] = replace(changed["a"], resources=resources(memory_bytes=200000000))
            await pool.reconfigure(changed, generation=2)
            assert not old.closed
            with pytest.raises(RuntimeError):
                async with pool.acquire("a", 1):
                    pass
            async with pool.acquire("a", 2) as new:
                assert new.pid != old.pid
        assert old.closed
        await pool.aclose()

    asyncio.run(scenario())


def test_shutdown_and_drain_deadline_cancel_hung_lease_owners():
    async def scenario():
        factory = Factory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        started = asyncio.Event()

        async def hold():
            async with pool.acquire("a", 1):
                started.set()
                await asyncio.Event().wait()

        owner = asyncio.create_task(hold())
        await started.wait()
        changed = profiles()
        changed["a"] = replace(changed["a"], resources=resources(memory_bytes=200000000))
        await pool.reconfigure(changed, generation=2)
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(owner, 1)
        assert factory.leases[0].closed
        await pool.aclose()
        with pytest.raises(RuntimeError):
            async with pool.acquire("a", 2):
                pass

    asyncio.run(scenario())


def test_concurrency_limit_is_independent_of_pool_size():
    async def scenario():
        configured = profiles()
        configured["a"] = replace(configured["a"], resources=resources(pool_size=2, concurrency=1))
        factory = Factory()
        pool = StdioProfilePool(factory, configured, generation=1)
        async with pool.acquire("a", 1):
            with pytest.raises(TimeoutError):
                async with pool.acquire("a", 1):
                    pass
        assert len(factory.leases) == 1
        await pool.aclose()

    asyncio.run(scenario())


def test_close_waits_for_cancelled_start_to_finish_reaping():
    async def scenario():
        entered = asyncio.Event()
        reaped = asyncio.Event()

        class SlowCleanupFactory(Factory):
            async def start(self, profile, limits):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    await asyncio.sleep(0.05)
                    reaped.set()

        pool = StdioProfilePool(SlowCleanupFactory(), profiles(), generation=1)

        async def start():
            async with pool.acquire("a", 1):
                pass

        task = asyncio.create_task(start())
        await entered.wait()
        await pool.aclose()
        assert reaped.is_set(), "shutdown returned before cancelled startup reaped"
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())


def test_idle_unhealthy_process_is_reaped_and_replaced_on_acquire():
    async def scenario():
        factory = Factory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        async with pool.acquire("a", 1) as first:
            pass
        first.healthy = False
        async with pool.acquire("a", 1) as second:
            assert first.closed and second.pid != first.pid
        await pool.aclose()

    asyncio.run(scenario())


def test_two_slots_serve_two_concurrent_owners_but_never_a_third():
    async def scenario():
        configured = profiles()
        configured["a"] = replace(configured["a"], resources=resources(pool_size=2, concurrency=2))
        factory = Factory()
        pool = StdioProfilePool(factory, configured, generation=1)
        async with pool.acquire("a", 1) as first:
            async with pool.acquire("a", 1) as second:
                assert first.pid != second.pid
                with pytest.raises(TimeoutError):
                    async with pool.acquire("a", 1):
                        pass
        await pool.aclose()

    asyncio.run(scenario())


def test_failed_teardown_quarantines_capacity_until_reaping_succeeds():
    async def scenario():
        class UnreapedLease(Lease):
            fail_close = True

            async def aclose(self):
                if self.fail_close:
                    raise RuntimeError("boundary still alive")
                await super().aclose()

        class UnreapedFactory(Factory):
            async def start(self, profile, limits):
                lease = UnreapedLease(len(self.leases) + 1)
                self.leases.append(lease)
                return lease

        factory = UnreapedFactory()
        pool = StdioProfilePool(factory, profiles(), generation=1)
        try:
            with pytest.raises(RuntimeError, match="boundary still alive"):
                async with pool.acquire("a", 1) as first:
                    first.healthy = False
            try:
                async with pool.acquire("a", 1):
                    pass
            except (RuntimeError, TimeoutError):
                pass
            assert len(factory.leases) == 1, "unreaped boundary must keep its only slot"
            first.fail_close = False
            async with pool.acquire("a", 1) as replacement:
                assert first.closed and replacement is not first
                replacement.fail_close = False
        finally:
            for lease in factory.leases:
                lease.fail_close = False
            await pool.aclose()

    asyncio.run(scenario())


def test_pool_shutdown_awaits_startup_cleanup_without_awaiting_caller_continuation():
    async def scenario():
        entered, reaped, caught, continue_app = (asyncio.Event() for _ in range(4))

        class StartingFactory(Factory):
            async def start(self, profile, limits):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    reaped.set()

        pool = StdioProfilePool(StartingFactory(), profiles(), generation=1)

        async def application():
            try:
                async with pool.acquire("a", 1):
                    pass
            except asyncio.CancelledError:
                caught.set()
                await continue_app.wait()

        owner = asyncio.create_task(application())
        await entered.wait()
        close = asyncio.create_task(pool.aclose())
        try:
            await asyncio.wait_for(reaped.wait(), 1)
            await asyncio.wait_for(caught.wait(), 1)
            await asyncio.wait_for(asyncio.shield(close), 0.2)
            assert not owner.done(), "shutdown must not wait for unrelated application work"
        finally:
            continue_app.set()
            await asyncio.gather(owner, close, return_exceptions=True)

    asyncio.run(scenario())


@pytest.mark.parametrize("transition", ["newer_generation", "closed"])
def test_queued_reconfiguration_rechecks_current_state_before_publication(transition):
    async def scenario():
        pool = StdioProfilePool(Factory(), profiles(), generation=1)
        try:
            # Hold the publication lock so both requests inspect the same initial
            # generation before either may publish; then let FIFO ordering run.
            async with pool._condition:
                if transition == "newer_generation":
                    first = asyncio.create_task(pool.reconfigure(profiles(), generation=3))
                else:
                    first = asyncio.create_task(pool.aclose())
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                stale = asyncio.create_task(pool.reconfigure(profiles(), generation=2))
                await asyncio.sleep(0)
            await first
            with pytest.raises(ValueError):
                await stale
            if transition == "newer_generation":
                async with pool.acquire("a", 3):
                    pass
            else:
                with pytest.raises(RuntimeError):
                    async with pool.acquire("a", 2):
                        pass
        finally:
            await pool.aclose()

    asyncio.run(scenario())


def test_reconfiguration_preserves_active_and_idle_unchanged_profile():
    async def scenario():
        configured = profiles()
        factory = Factory()
        pool = StdioProfilePool(factory, configured, generation=1)
        entered, release = asyncio.Event(), asyncio.Event()

        async def capture():
            async with pool.acquire("b", 1) as lease:
                entered.set()
                await release.wait()
                assert lease.healthy and not lease.closed
                return lease

        owner = asyncio.create_task(capture())
        try:
            await entered.wait()
            async with pool.acquire("a", 1) as search:
                pass
            changed = dict(configured)
            changed["a"] = replace(configured["a"], resources=resources(memory_bytes=200000000))
            await pool.reconfigure(changed, generation=2)
            # Cross the changed profile's drain deadline while capture stays active.
            await asyncio.sleep(0.2)
            assert search.closed
            assert not owner.done(), "search transition cancelled unchanged capture"
            release.set()
            capture_lease = await owner
            with pytest.raises(RuntimeError):
                async with pool.acquire("b", 1):
                    pass
            async with pool.acquire("b", 2) as again:
                assert again is capture_lease
            # A second search change must also preserve an idle capture process.
            await pool.reconfigure(configured, generation=3)
            await asyncio.sleep(0)
            async with pool.acquire("b", 3) as again:
                assert again is capture_lease and not again.closed
        finally:
            release.set()
            await asyncio.gather(owner, return_exceptions=True)
            await pool.aclose()

    asyncio.run(scenario())
