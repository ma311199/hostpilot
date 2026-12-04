# Plan Tool Agent Bounded Search Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Stop one Plan tool task from exhausting the shared request budget through expanding or duplicate searches.

**Architecture:** Enforce per-task limits inside `GovernedPlanTaskExecutor` while retaining the request budget as the overall ceiling. Cache exact repeated read-only calls within one task, and instruct the sub-agent to start from supplied paths and avoid speculative searches.

**Tech Stack:** Python, pytest, existing `ModelProvider` and governed tool ports.

**Spec:** `docs/superpowers/specs/2026-11-26-plan-tool-agent-bounded-search-design.md`

## Global Constraints

- Keep all tool access through the existing governed provider and policy path.
- Never cache or skip side-effecting tool calls.
- Do not include tool result contents in diagnostics or test output beyond existing behavior.
- Do not invoke a real model; leave manual Runtime evaluation to the user.

## Review Focus

- A model response may batch many tool calls in one turn; pure-read limits must apply inside the batch before each provider invocation, while side-effecting calls remain executable.
- Repeated read-only calls must match both tool name and canonical arguments; different arguments must still execute.
- If a side-effecting call has the same arguments as a prior read-only call, it must execute normally.
- The read and search limits must preserve existing request-budget accounting, leave side-effecting calls unaffected, and expose stable failure codes for replanning.
- Cached results must remain scoped to one Plan tool task and cannot leak into another task.

---

### Task 1: Bound Plan tool-task searches and duplicate reads

**Files:**
- Modify: `src/hostpilot/skills/model_plan.py`
- Test: `tests/unit/skills/test_model_plan.py`
- Modify: `docs/test-results/2026-11-26-stage-c-v4-plan-003-deepseek.md`

**Interfaces:**
- Consumes: `PlanTaskCall`, `ToolDescriptor`, `runtime_tool_call_key`, and the existing request budget.
- Produces: task failure codes `tool_task_read_call_limit_exceeded` and `tool_task_search_limit_exceeded`; exact duplicate read-only results are reused within `_execute_tool_task`.

- [x] **Step 1: Add failing tests** for pure-read task cap, search-call cap, exact duplicate read-only result reuse, and unchanged execution of side-effecting calls.
- [x] **Step 2: Run focused tests** and confirm failures show the current executor keeps calling tools or calls duplicate reads twice.
- [x] **Step 3: Implement** a 10-call pure-read task ceiling, a 5-call `search_files` ceiling, task-local exact read-only result caching, and search-scope guidance in the system instruction.
- [x] **Step 4: Run focused tests** and confirm all new and existing Plan tool-agent tests pass.
- [x] **Step 5: Update the Plan-003 evaluation record** with the new limits and a manual rerun command; do not run the model evaluation.
- [x] **Step 6: Run full quality checks** with `UV_CACHE_DIR=/tmp/hostpilot-uv-cache bash scripts/check_quality.sh`, then `git diff --check` and inspect the final diff.

## Follow-up from the 2026-12-01 manual rerun

- [x] Found that Stage C evaluator read/search tool descriptors omitted `side_effect=NONE`, so they were classified as `UNKNOWN` and bypassed the pure-read limits.
- [x] Added a regression test for the evaluator descriptors and corrected both read-only stub declarations.
- [x] Changed Plan tool-agent limit tests to use production-equivalent `ACTION + side_effect=NONE` descriptors.
- [x] Re-ran full quality checks: **786 passed**, Ruff/format/mypy passed; one third-party Authlib deprecation warning.
- [x] Run the corrected `plan-003` model evaluation manually. Per-task `search_files` stayed at or below five, but Runtime still failed with `tool_call_budget_exceeded`; see the 2026-12-03 result in `docs/test-results/2026-11-26-stage-c-v4-plan-003-deepseek.md`.
