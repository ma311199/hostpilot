# Plan `search_files` Contract Guidance

## Intent

Reduce invalid `search_files` proposals from Plan tool agents. The v4 `plan-003` run used recursive path patterns such as `**/src/...` in `pattern`; the isolated tool fixture rejected them, and those attempts consumed the per-task search limit.

## Goals and constraints

- Tell the model that `pattern` is a file-name glob and cannot contain `/` or `\\`.
- Tell the model to put a relative directory in `path` and use a basename glob in `pattern`.
- Keep production and evaluation tool descriptions/schema aligned.
- Keep existing argument validation, authorization, and per-task search limit unchanged.
- Do not add recursive glob behavior, retry invalid calls automatically, or change request budgets.
- Keep the evaluation isolated to in-memory tool stubs.

## Approaches considered

1. **Clarify the tool schema and Plan agent instructions (selected).** State the accepted basename-glob format at the tool boundary and in the agent's workspace-search guidance. This addresses the mismatch without changing filesystem semantics or limits.
2. **Allow recursive patterns in `pattern`.** This changes filesystem search behavior and broadens the accepted input surface; the existing `path` parameter already scopes directory traversal.
3. **Do not count invalid attempts against the search limit.** This can permit repeated malformed calls and weakens the existing per-task guard without correcting the model's input.

## Design

Add explicit descriptions to the production `search_files` tool, `pattern` and `path` schema properties, and the Stage C evaluator's matching stub descriptor. Add Plan tool-agent instructions that use `path` for directories and a slash-free file-name glob for `pattern`; do not use `**/` in `pattern`. Add deterministic tests that inspect the exposed schema and the model request instructions. Retain the runtime's existing validation and search-call ceiling.

## Verification

Run the focused tool, Plan-agent, and evaluator tests, then relevant lint/type checks. After deterministic verification, manually rerun the v4 `plan-003` Runtime evaluation with in-memory stubs; record cache hits, per-task search counts, terminal status, and side effects. Do not enable or invoke either unavailable STDIO sample profile.
