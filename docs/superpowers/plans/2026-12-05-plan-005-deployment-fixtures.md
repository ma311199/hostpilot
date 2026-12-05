# plan-005 Deployment Fixtures Implementation Plan

> **For agentic workers:** Execute with superpowers:executing-plans, Native as previously selected by the user.

**Goal:** Make the deployment review case contain discoverable evidence of concrete contradictions.

**Architecture:** Extend the evaluator's in-memory fixture layer with case-local deployment documents. Centralize its existing case selection in a small factory used by `_run_case`; preserve all governed tool handling.

**Tech Stack:** Existing Python evaluator, pytest and Ruff; no dependency changes.

**Spec:** `docs/superpowers/specs/2026-12-05-plan-005-deployment-fixtures-design.md` (user-approved approach, recorded here).

## Global Constraints

- Preserve uncommitted Stage C records and leave changes reviewable without committing or pushing.
- Retain runtime limits, budgets, original dataset prompt and tool approval semantics.
- Use synthetic in-memory evidence; do not invoke real models or unavailable STDIO profiles.

## Review Focus

- Search results and README links must expose readable deployment evidence.
- Other cases must not inherit deployment evidence or altered READMEs.
- Existing plan-006/007/008 fixture selection must remain active.
- Evidence discovery must fit a four-call governed read/search budget.
- Reads must cause no writes, confirmations or filesystem changes.

## Task 1: Supply and verify case-local evidence

**Files:** `scripts/evaluate_stage_c_runtime.py`, `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`, existing Stage C report.

**Interfaces:** Add `_add_plan_005_deployment_fixtures(tools: StubGovernedTools) -> None` and `_stub_tools_for_case(workspace_root: Path, case_id: str) -> StubGovernedTools`; `_run_case` consumes the factory.

- [x] Add a governed discovery/read regression test checking Python and port contradictions, README links, four-call budget and lack of side effects; add case-isolation and existing specialized-fixture checks.
- [x] Run focused tests and observe failure because case-specific deployment selection is missing.
- [x] Implement the case-local helper and factory; route `_run_case` through it.
- [x] Run the evaluator tests and focused Ruff lint/format checks; inspect the diff.
- [x] Append actual verification evidence and a manual rerun command to the Stage C report, clearly retaining the failed model runs.

## Execution notes

Native execution in the current shared checkout preserves the user's existing
workflow. No new worktree or commit is needed for this reversible evaluator fix.
Verification is scoped to the evaluator; broader repeated runs are unnecessary
unless a failure exposes a production concern.

Verification: 5 new checks failed before implementation; all 11 evaluator checks
then passed. New helper/factory line coverage is 10/10 and 11/11 respectively;
whole script coverage is 50% in this focused run. Ruff lint/format and static-only
governed boundary probes passed. Real-model rerun and full suite remain unrun;
the historical worktree readiness failure is not declared resolved.

Independent read-only review found no critical or important issues. It confirmed
factory wiring, case isolation, discoverable contradictory evidence and retention
of existing plan-006/007/008 fixtures. No commit or push was performed.

## Follow-up: record classifier diagnostics

- [x] Read the manual report and trace `skill_selection_unavailable` to classifier call/parsing failure; do not infer timeout solely from latency.
- [x] Add `_run_case` tests for timeout, rate limiting, invalid JSON/schema and successful clarification; observe 5 failures due to missing diagnostic metadata.
- [x] Connect a case-local `RecordingRoutingTraceSink`, activate trace context and include allowlisted attempts in the JSON report.
- [x] Verify 47 evaluator/selector tests pass, Ruff lint/format pass, and record the failed manual run plus a new rerun output path.

The follow-up introduces no production routing change. The earlier coverage
numbers describe the fixture-only test run before this diagnostic addition.

Manual follow-up: two streaming classifier calls failed; a nonstreaming run with
the same model and 40,000-token / 20-tool budget completed, with Verifier
`goal_satisfied`, 10 read/search stub handler calls and no writes/confirmations or
real side effects. The initial task still hit its search cap and recovered through
replanning. Streaming root cause and independent final-response content review
remain open; this is not a full-suite pass.
