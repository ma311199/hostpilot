# Diagnose streaming selector failures without executing Plan

## Intent

Two streaming plan-005 evaluations failed in the first model call after about
61 seconds, normalized to `unknown`. Two later nonstreaming evaluations reached
Plan and completed. The provider/SDK cause remains unknown; repeatedly executing
a full Plan is unnecessary for diagnosing a classifier call.

## Selected approach

Extend the existing Stage C runtime evaluator with `--selector-only`. Preserve
its fixture registry and real selector request, budget wrapper, trace collection
and routing report. Execute selection only; never enter SkillEngine or Plan.
Mark the report explicitly as selector-only and keep runtime results null.
Keep the default full-runtime mode compatible. Reject the contradictory
`--selector-only --static-only` combination before any calls.

Wrap the model provider only inside the evaluator. Collect call count, status,
normalized category, safe HTTP status and a bounded exception-type chain. The
adapter suppresses raw SDK tracebacks with `raise ... from None`, but Python
retains the underlying `__context__`, allowing exception-type diagnosis without
logging its text. Recognize only exact known SDK empty-stream messages as a
stable `empty_stream` hint; never retain arbitrary message text, response bodies,
URLs, credential values or provider error codes.

## Alternatives and constraints

- Repeating full plan-005 costs more and mixes routing failure with task quality.
- Changing global streaming defaults or adding automatic fallback would change
  production behavior before the root cause is known.
- A tiny generic model ping could miss failures tied to the real routing request.

Use the existing evaluator and Python standard library, no new dependencies or
production contract changes. Preserve all earlier uncommitted Stage C work and
unavailable STDIO profiles. Do not invoke a real model during implementation.

## Verification

Use fake providers through real `_run_case` to prove selector-only makes one
classifier call for plan-005, does not dispatch Plan/Skill/tools, and exports a
correct selected route with no runtime result. Verify normalized unknown errors
retain bounded SDK exception types and HTTP status without raw sensitive text,
including cyclic exception chains and an exact known empty-stream signature.
Keep full-runtime and existing classifier diagnostics regressions green. Real
streaming reproduction must be performed manually with local credentials; do not
claim the production streaming issue is fixed from deterministic diagnostics.
