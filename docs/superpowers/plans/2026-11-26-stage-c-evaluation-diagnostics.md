# Stage C Evaluation Diagnostics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Stage C evaluation reports identify rejected tool argument shapes and Plan replan schema errors without recording argument values or raw exception messages.

**Architecture:** Keep diagnostics inside the isolated evaluation script. Record argument key names and value types, missing/extra schema keys, and validation error type. Capture Pydantic error locations and types for Planner/Replanner failures. Never serialize input values, Pydantic `input`/`ctx`, or exception text.

**Tech Stack:** Python, pytest, Pydantic, existing in-memory Stage C tool stubs.

**Spec:** User-approved diagnostic follow-up to the 2026-11-26 Stage C v4 `plan-002` report.

## Global Constraints

- Keep real model evaluation user-run; do not load credentials or call the provider during unit tests.
- Tool handlers remain in-memory and real side effects remain zero.
- Existing workspace changes must be preserved.
- New diagnostic fields must omit argument values and raw Pydantic exception messages; existing `path` and `pattern` summary fields remain unchanged.

## Review Focus

- Missing required write fields are visible by field name without content values; test an omitted `content` field.
- Pydantic input values do not leak through planner diagnostics; test with a sensitive fixture value and assert it is absent.
- Existing successful evaluator invocation still wraps budget and confirmation in `RequestContext`; retain its regression test.

### Task 1: Report safe tool argument validation shape

**Files:**
- Modify: `scripts/evaluate_stage_c_runtime.py`
- Test: `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`

- [x] Add a failing test for a rejected `write_text_file` call that checks argument key/type metadata, missing required keys, and absence of values.
- [x] Run the focused test and confirm it fails because the metadata is not recorded.
- [x] Add safe metadata to the in-memory tool call record and include it in the JSON report.
- [x] Run the focused test and confirm it passes.

### Task 2: Report safe Planner/Replanner schema validation details

**Files:**
- Modify: `scripts/evaluate_stage_c_runtime.py`
- Test: `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`

- [x] Add a failing test for a Replanner Pydantic validation error, asserting only phase, field location, and error type are recorded.
- [x] Run the focused test and confirm it fails because the failed replan is not captured.
- [x] Record sanitized validation locations/types in evaluator diagnostics and expose them in the case report.
- [x] Run the focused test and confirm it passes.

### Verification

- [x] Run the focused evaluation diagnostic tests.
- [x] Run Ruff check and format check on changed Python files.
- [x] Run `git diff --check` and inspect the final diff.
