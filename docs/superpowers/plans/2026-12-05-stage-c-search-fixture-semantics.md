# Stage C Search Fixture Semantics Implementation Plan

> **For agentic workers:** Native execution with superpowers:executing-plans, preserving the user's existing checkout changes.

**Goal:** Give Plan agents truthful synthetic search results before optimizing search behavior further.

**Architecture:** Replace canned pattern lookup in the evaluator's `_search` handler with bounded traversal of a virtual directory tree built from its existing all-file fixture inventory. Match filenames using the same case-insensitive fnmatch contract as WorkspaceFiles. Retain the existing governed call boundary and in-memory contents.

**Tech Stack:** Python standard library, existing pytest/Ruff, no dependency changes.

**Spec:** `docs/superpowers/specs/2026-12-05-stage-c-search-fixture-semantics-design.md`.

## Constraints and review focus

- Preserve all earlier Stage C modifications, limits and failure records; leave changes uncommitted for review.
- Use no host filesystem search in evaluator handlers and no real-model invocation.
- Match basenames, respect path/depth/result bounds, and keep scans bounded at 5,000 virtual entries.
- Existing plan-005/006/007/008 specialized evidence must remain discoverable.
- Do not change read/write stubs, production runtime, or unavailable STDIO profiles.

## Task 1: Correct and verify synthetic search

**Files:** `scripts/evaluate_stage_c_runtime.py`, `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`, existing Stage C report.

**Interface:** `StubGovernedTools._search(arguments)` continues returning JSON text with `matches`, `scanned_entries`, `truncated` through ToolExecutor.

- [x] Add production-oracle comparisons for globs/exact names, scope, depth, result limits, empty matches and specialized fixtures; reproduce absent-directory failure behavior.
- [x] Observe failures against the canned lookup before changing the handler.
- [x] Implement bounded virtual traversal and basename matching without filesystem access.
- [x] Run evaluator/filesystem tests and relevant lint/format checks; inspect diff and obtain one review.
- [x] Record actual results, remaining search-efficiency uncertainty and a new manual nonstreaming rerun command.

## Verification evidence

The initial 10 oracle/absent-directory checks failed against the old canned
lookup. After implementation, 37 evaluator/filesystem tests passed, including
exact-limit and 5,000-entry scan coverage. `_search` line coverage is 35/35 and
the whole evaluator is 69% in this focused run. Ruff lint/format and static-only
governed boundary probes passed (0 model calls, 0 real tool side effects).
Independent read-only review found no critical/important issues. No production
code, dependencies, limits, commits or pushes changed. At this implementation
checkpoint, real-model search efficiency was unverified; see the manual follow-up
below for the later result. No full-suite pass is claimed.

## Manual follow-up

The user ran the nonstreaming `plan-005` evaluation after the semantic correction:
Runtime completed, Verifier accepted with
`contradictions_identified_plan_awaits_confirmation_no_writes`. One Plan draft,
both tasks successful, 2 searches + 7 reads, 9 handlers, no limit error/replan and
zero writes/confirmation/real side effects. Reported 33,628 tokens and 76.954 s.
The previous run used 5 searches + 5 reads with replanning, 32,869 tokens and
72.779 s. Lower search count does not establish overall performance improvement;
content review and streaming root cause remain open. Report:
`/tmp/hostpilot-stage-c-v4-plan-005-search-semantics-2026-12-05.json`.
