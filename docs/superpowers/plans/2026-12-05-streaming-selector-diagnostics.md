# Streaming Selector Diagnostics Implementation Plan

> **For agentic workers:** Native execution with superpowers:executing-plans, preserving the user's existing uncommitted work.

**Goal:** Diagnose the first streaming model call without repeatedly executing Plan.

**Architecture:** Add a selector-only branch to the existing Stage C evaluator, preserving request construction and budgets. Wrap its provider to summarize safe exception metadata before the selector catches failures; keep production adapters unchanged.

**Tech Stack:** Existing Python/pytest/Ruff; no new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-05-streaming-selector-diagnostics-design.md`.

## Constraints and review focus

- Never execute Skill/Plan/tool work in selector-only mode; never fabricate a Runtime result.
- Retain normal full-runtime evaluation, budget accounting and failure handling.
- Capture only safe types/category/status/known signatures, excluding arbitrary exception strings, responses and credentials.
- Bound exception traversal even with cyclic/long chains; no automatic retries or transport fallback.
- Validate incompatible CLI flags before running probes or requesting credentials.

## Task 1: Add focused routing diagnosis

**Files:** `scripts/evaluate_stage_c_runtime.py`, `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`, existing Stage C report.

**Interfaces:** Add `RecordingModelProvider.complete(request)` forwarding the existing provider contract; `_run_case(..., selector_only: bool = False)`; CLI `--selector-only`; additive per-case `model_call_diagnostics` and `runtime_executed`.

- [x] Add regression tests for a real selector request choosing Plan without execution, safe SDK exception context capture and bounded traversal, normal clarification, and incompatible CLI flags.
- [x] Observe expected failures, then implement the evaluator-only provider wrapper and selector branch.
- [x] Run evaluator/model/selector tests and relevant lint/format checks; review the incremental change.
- [x] Record deterministic evidence and a manual streaming selector-only command; preserve original failure and nonstreaming success records.

## Evidence

Initial targeted checks: 5 failed on missing selector-only support/collector, 1
existing argparse rejection passed. Added end-to-end fake-provider CLI and bounded
long-chain checks. Final evaluator/model/selector run: 77 passed; evaluator line
coverage 78%. Ruff lint/format passed. Independent read-only review found no
critical/important issues. No production source changes, real model calls,
dependency changes, STDIO sample execution or commit/push were performed. At this
implementation checkpoint, the selector-only report was pending; its later result
is recorded below. Historical readiness failure remains unverified, with no
full-suite pass claimed.

## Manual follow-up

The user ran the streaming selector-only command. One model call completed,
correct Plan route/Skill selected, 1,789 tokens, 2.534 seconds total. Runtime and
tool probes remained unexecuted, with no Plan/tools/writes/confirmations. Prior
streaming failures did not reproduce in this attempt; root cause remains unknown,
and this is not a full streaming Runtime pass. Preserve earlier failures and the
diagnostic entry point rather than repeatedly invoking the same request.
