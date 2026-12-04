# Plan Request-Scoped Pure-Read Result Cache

## Intent

Reduce repeated read-only tool executions across Plan tasks and replans. The 2026-12-03 `plan-003` report contains at least six repeated `read_text_file` calls with identical tool names and arguments across task boundaries. The current exact-result cache is local to one tool task, so it cannot reuse those results.

## Goals and non-goals

- Share successful exact pure-read results across every tool task and replan in one Plan execution.
- Coalesce concurrent requests for the same pure-read key so only one provider call consumes request budget.
- Keep the existing per-task read/search limits and the request-level tool-call budget as hard limits. A cache hit does not call the provider or consume request tool budget, but still counts toward the calling tool task's read/search limits.
- Keep results in memory for the Plan execution only; never persist them or add result values/arguments to diagnostics.
- Do not change planner task limits, request budgets, tool authorization, or behavior outside Plan tool tasks.
- Do not promise that the selected `plan-003` case completes within 20 provider calls; model decisions and other unique reads can still exhaust the budget.

## Approaches considered

1. **Keep task-local caching.** This is already implemented and has the smallest scope, but it cannot remove the cross-task duplicates observed in the report.
2. **Share an exact pure-read cache for one Plan execution (selected).** Reuse exact tool/argument matches across tasks and replans, including concurrent in-flight reads. This directly addresses measured duplicate calls while keeping cache lifetime bounded. It has a same-request freshness tradeoff for external changes that HostPilot cannot observe.
3. **Rely on Planner/Replanner prompts to reuse Blackboard evidence.** This avoids cached reads but depends on model compliance and does not prevent repeated provider calls. It can be considered separately if evaluation shows the model still creates redundant tasks after caching.

## Design

- The cache is created for one `OrchestratorPlanExecutor.execute()` call and is shared with all `PlanTaskCall`s from its waves and replans. It is not keyed globally by session or stored in checkpoints.
- A cache key uses the existing canonical `runtime_tool_call_key`: exact tool ID plus canonicalized arguments. Only tools classified as `ToolRetryClass.PURE_READ` are eligible. Unknown or side-effecting tools never read from or populate the cache.
- Store only successful provider results. Failed, denied, or cancelled reads are not cached. Concurrent identical reads share one in-flight result; cancellation of the Plan clears the cache and cancels pending shared work safely.
- Before dispatching any non-pure-read tool call, disable and clear the shared cache. In-flight reads completing after disable must not repopulate it. This is conservative for denied calls and protects later tasks from reusing values after possible Plan mutations.
- Cache hits return the prior result to the requesting model tool call, are represented as `cached_read_only_result` in existing safe diagnostics, and do not increment provider tool-call usage or Plan invocation-journal indices. They still count against the requesting task's read/search limits to prevent repeated cache hits from bypassing the task guard.
- Exact reuse assumes read state remains stable during one Plan execution unless a non-pure-read call is dispatched. External concurrent changes are not detectable; the cache is discarded when the Plan returns, fails, or is cancelled.

## Verification

- Unit tests prove cross-task and cross-replan reuse, exact-argument separation, one provider execution for concurrent duplicate reads, no caching of failures or non-pure reads, cache disable after non-pure dispatch, cancellation cleanup, unchanged request-budget accounting, and unchanged per-task read/search limits.
- A deterministic Plan integration test proves a duplicate read in a later task/replan is served from the shared cache and does not consume another provider call.
- Run focused Plan tests, relevant quality checks, and `git diff --check`. Do not run a real-model evaluation automatically; the user may run it manually after reviewing the implementation.

## Constraints and remaining decisions

- Preserve existing uncommitted Stage C changes and add no dependencies or Harness settings.
- Keep the cache object scoped to one Plan invocation; do not retain it on a long-lived executor or Runtime service.
- The implementation may choose the smallest testable carrier for the cache state between the orchestrator and task executor, provided the lifetime, cancellation, and invalidation rules above hold.
