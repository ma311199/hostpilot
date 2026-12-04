# Plan `search_files` Contract Guidance Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Prevent Plan tool agents from spending their bounded search calls on unsupported recursive patterns by making the `search_files` input contract explicit.

**Architecture:** Keep the existing basename-glob validator and search limits. Make the production descriptor, isolated evaluation fixture, and Plan tool-agent instructions state the same `path`/`pattern` contract, with regression tests at each public boundary.

**Tech Stack:** Python 3.12, Pydantic tool descriptors, pytest.

**Spec:** `docs/superpowers/specs/2026-12-04-plan-search-files-contract-design.md`

## Global Constraints

- `pattern` contains a file-name glob without `/` or `\\`.
- `path` contains the optional relative directory to search.
- Existing runtime validation and per-task search limits remain unchanged.
- Evaluation tools remain in-memory stubs; no real tool side effects or unavailable STDIO sample profiles.

## Review Focus

- Production and evaluator schemas describe the same pattern restriction; test both descriptions and property schemas.
- Plan agent instructions make path and basename-glob usage explicit; inspect the actual model request in a regression test.
- Existing search validation and per-task cap remain active; existing focused tests cover both.

---

### Task 1: Expose the same `search_files` contract in production and evaluation descriptors

**Files:**
- Modify: `src/hostpilot/tools/mcp.py`
- Modify: `scripts/evaluate_stage_c_runtime.py`
- Test: `tests/unit/tools/test_mcp.py`
- Test: `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`

**Interfaces:**
- Consumes: existing `search_files` descriptors and `validate_search_files` / `_validate_search` validators.
- Produces: matching descriptions and schema property descriptions explaining slash-free filename globs and directory selection through `path`.

- [x] Add failing tests asserting production and stub descriptors explain the same `pattern` and `path` rules.
- [x] Run the focused descriptor tests and confirm they fail on missing guidance.

  Observed: both failed because the production and evaluator descriptions omit the slash-free `pattern` and relative-directory `path` contract.
- [x] Update the production and evaluator descriptions/schema properties without changing validation or handler behavior.
- [x] Run the focused tests and confirm they pass.

  Observed: 2 passed; validators and handlers were not changed.

### Task 2: Guide Plan tool agents and verify the actual model request

**Files:**
- Modify: `src/hostpilot/skills/model_plan.py`
- Test: `tests/unit/skills/test_model_plan.py`

**Interfaces:**
- Consumes: `ToolDescriptor.description` and `input_schema` already passed to `ModelToolDefinition`.
- Produces: Plan tool-agent system instructions explicitly use a directory in `path`, a slash-free basename glob in `pattern`, and avoid `**/` in `pattern`.

- [x] Add a failing test that inspects the first model request and verifies the search contract appears in agent instructions and the exposed search schema.
- [x] Run the focused test and confirm it fails because the instructions/schema do not explain the constraint.

  Observed: the assertion for `relative directory` failed against the captured system prompt.
- [x] Update the Plan tool-agent instruction text to match the descriptor contract; do not change the search ceiling or denial handling.
- [x] Run the focused Plan tests and the combined Plan/tool/evaluator test suites.
- [x] Run Ruff and mypy on the affected source files.

  Observed: combined Plan/tool/evaluator tests 87 passed; Ruff check/format passed; mypy passed for both changed Python source files.

### Task 3: Record deterministic verification and prepare the manual v4 check

**Files:**
- Modify: `docs/test-results/2026-11-26-stage-c-v4-plan-003-deepseek.md`
- Modify: this plan

- [x] Record focused test/static-check results and the v4 evaluation command with a fresh output path. Do not claim a new model result until the user runs it.
- [x] Run `git diff --check` and inspect the feature diff while preserving the preceding cache evaluation record.

  Initial manual v4 evaluation attempt was blocked before any model request because `HOSTPILOT_MODEL_API_KEY` was unavailable in the shell. The user reran from a secure terminal; the v4 Runtime completed and Verifier accepted, with one bounded-read task failure recovered by replanning. Full details are in the Stage C report.

## Self-review

- No validator, limit, budget, or recursive-search behavior changes; existing validation and limit tests remain the safety checks.
- The focused tests inspect both user-facing model instructions and the descriptors actually sent to the model.
- The manual model run is needed to measure behavior; deterministic tests do not establish end-to-end model success.
