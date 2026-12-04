# Plan Request-Scoped Pure-Read Cache Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reuse exact successful pure-read tool results across tool tasks and replans within one Plan execution to avoid duplicate provider calls.

**Architecture:** Add a request-scoped async cache that coalesces concurrent exact reads. `OrchestratorPlanExecutor` creates one cache per execution and passes it through every `PlanTaskCall`; `GovernedPlanTaskExecutor` uses it only for `PURE_READ` tools and disables it before dispatching any non-pure-read tool. The existing request budget, per-task read/search limits, authorization, and invocation journal remain authoritative.

**Tech Stack:** Python 3.12, asyncio, pytest, existing `runtime_tool_call_key` and Plan task ports.

**Spec:** `docs/superpowers/specs/2026-12-04-plan-request-read-cache-design.md`

## Global Constraints

- Cache successful exact `PURE_READ` results only; unknown and side-effecting tools never use or populate the cache.
- Cache lifetime is one `OrchestratorPlanExecutor.execute()` call, including all waves and replans; never persist or share across Plan executions.
- A cache hit does not call the provider or consume request tool-call budget, but it still counts toward the current task's read/search limits.
- Disable and clear cache before any non-pure-read provider dispatch; late read completions must not repopulate a disabled cache.
- Preserve existing Stage C changes in the workspace; add no dependencies, settings, or real-model invocation.

## Review Focus

- A second exact read in another task or replan returns the first result without a second provider call; test cross-task reuse and cross-replan cache lifetime.
- Two concurrent exact reads issue one provider call; test the in-flight path rather than only completed-result lookup.
- Different arguments, failed reads, and non-pure-read calls never share a cached result; cover each in cache/executor tests.
- A non-pure dispatch disables cache use and late in-flight reads cannot repopulate it; test disable-during-load and post-write lookup.
- Cache hits preserve budget, per-task limit, cancellation, and journal behavior; assert provider call counts, budget usage, read/search ceilings, and pending-load cleanup.

---

### Task 1: Specify and test the cache lifecycle contract

**Files:**
- Modify: `src/hostpilot/skills/orchestration.py`
- Test: `tests/unit/skills/test_orchestration.py`

**Interfaces:**
- Consumes: key `tuple[str, str]` from `runtime_tool_call_key`; an async loader `Callable[[], Awaitable[Any]]`.
- Produces: Plan-specific `PlanReadResultCache.get_or_load(key, loader) -> tuple[Any, bool]`, where the bool indicates a completed or in-flight result was reused; `async disable() -> None`; `async close() -> None`.

- [x] **Step 1: Write a failing cache test** for exact completed-result reuse and distinct-key separation.
- [x] **Step 2: Run the focused test and confirm the expected assertion failure**

  Run: `.venv/bin/pytest -q -p no:cacheprovider tests/unit/skills/test_orchestration.py -k read_cache_reuses_exact_result`
  Observed: FAIL with `PlanReadResultCache is not implemented`.

- [x] **Step 3: Write cache behavior tests** in `tests/unit/skills/test_orchestration.py` for concurrent in-flight coalescing, failure-not-cached, disable-during-load, late-result non-repopulation, and close/cancellation cleanup.
- [x] **Step 4: Run the cache tests and confirm the expected assertion failure**

  The exact-result test failed as above before implementation.

- [x] **Step 5: Implement `PlanReadResultCache`** in `src/hostpilot/skills/orchestration.py`

  Use an `asyncio.Lock`, a completed-result map, and a per-key in-flight task/future map. Cache successful results only. `disable()` prevents future hits and writes and clears completed values. `close()` disables the cache and cancels/awaits outstanding shared work.

- [x] **Step 6: Run the focused tests and confirm they pass**

  Run: `.venv/bin/pytest -q -p no:cacheprovider tests/unit/skills/test_orchestration.py -k 'read_cache_reuses_exact_result or read_cache_coalesces or read_cache_does_not_store or read_cache_disable or read_cache_close'`
  Observed: 5 passed.

### Task 2: Share the cache through Plan tasks, waves, and replans

**Files:**
- Modify: `src/hostpilot/skills/orchestration.py`
- Modify: `src/hostpilot/skills/model_plan.py`
- Test: `tests/unit/skills/test_model_plan.py`
- Test: `tests/unit/skills/test_orchestration.py`

**Interfaces:**
- Consumes: `PlanReadResultCache` from Task 1.
- Produces: `PlanTaskCall.read_result_cache`; one cache instance created for each Plan execution and passed unchanged to each task call across waves/replans.

- [x] **Step 1: Add a failing executor test** where two Plan tool tasks request the same exact pure-read key; assert one provider invocation, the same result for both tasks, and one request-budget increment. The cache lifecycle test written during Task 1 also remains red until Task 2 adds `PlanTaskCall` propagation.
- [x] **Step 2: Run the test to verify it fails**

  Run: `.venv/bin/pytest -q tests/unit/skills/test_model_plan.py -k 'shared_read_result'`
  Expected: FAIL because `PlanTaskCall` has no shared cache and each task creates its own result map.

- [x] **Step 3: Add one cache to each `OrchestratorPlanExecutor.execute()` call**

  Pass it through `PlanTaskCall` for all ready tasks and replans. Ensure normal completion, failure, and cancellation close it without retaining state on the long-lived executor.

- [x] **Step 4: Use the shared cache for pure reads in `GovernedPlanTaskExecutor`**

  Use `runtime_tool_call_key` for cache keys. Put budget-consuming provider dispatch and invocation journaling inside the cache loader so only the loader consumes budget or writes a journal entry. Keep task read/search counters before cache lookup. Await cache disable before dispatching any tool not classified `PURE_READ`. Preserve existing `cached_read_only_result` diagnostics without arguments or result contents.

- [x] **Step 5: Add orchestration tests** proving the same cache is passed to independent tasks and survives a replan, while a later Plan execution receives a fresh cache.
- [x] **Step 6: Run focused Plan tests**

  Run: `.venv/bin/pytest -q tests/unit/skills/test_model_plan.py tests/unit/skills/test_orchestration.py`
  Expected: PASS, including existing bounded-search, duplicate-read, Plan concurrency, replan, cancellation, and invocation-journal tests.

  Observed: 81 passed. Ruff check and format check passed for the four touched Plan source/test files; mypy passed for 133 source files.

### Task 3: Record the implementation and verification boundary

**Files:**
- Modify: `docs/test-results/2026-11-26-stage-c-v4-plan-003-deepseek.md`
- Modify: this plan

- [x] Record request-local cache behavior and deterministic verification. Keep the 2026-12-03 model failure as historical evidence; do not claim the real-model case passes until the user runs it again.
- [x] Run `git diff --check` and inspect only this feature's changes alongside the preserved pre-existing Stage C changes.

## Self-review

- Spec coverage: request lifetime/replan sharing is Task 2; exact-only pure-read eligibility and successful results are Tasks 1–2; in-flight coalescing, disable/invalidation, failure and cancellation are Task 1; task limits, budget accounting, journal, diagnostics and integration are Task 2; evidence recording is Task 3.
- No full-suite pass is presumed. Existing read-only worktree readiness failure remains a known historical issue; report any fresh full-suite failure separately if a full run is authorized and performed.
