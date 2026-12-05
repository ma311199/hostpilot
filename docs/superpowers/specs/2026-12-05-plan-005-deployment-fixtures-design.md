# plan-005 deployment review fixtures

## Intent and approved approach

The user approved adding case-local synthetic deployment evidence after the v4
`plan-005` rerun failed with `deployment_steps_not_found`. The shared fixture
contains no deployment steps, so it cannot establish the requested contradictions.

Selected approach: add configuration and deployment Markdown fixtures, discoverable
from the existing README and file search. Keep the original evaluation question.
Increasing runtime search/read limits would not supply the missing evidence;
changing general Plan search policy would affect unrelated requests.

## Design and constraints

- Add `docs/configuration.md` and `docs/deployment.md` only for `plan-005`.
  Include conflicting Python requirements (3.11+ versus 3.10+) and a deployment
  command listening on 8000 while the configuration and health check use 8080.
- Label all commands as synthetic examples. Keep contents in memory and retain
  governed read/search/write stubs and approval handling.
- Link both files from the root and documentation READMEs; include them in the
  existing Markdown and all-file search inventories. Links expose evidence paths,
  without telling the model which contradictions to report.
- Extract the existing case-specific fixture selection into
  `_stub_tools_for_case(workspace_root: Path, case_id: str) -> StubGovernedTools`.
  Preserve the fixture selection for plan-006/007/008 and the default cases.
- Change no production runtime policy, budget, dataset prompt, dependencies or
  STDIO profile. Preserve the existing uncommitted Stage C report.

## Verification and limits

Use deterministic governed calls to discover both documents and read the evidence
within four tool calls, with no writes, confirmation or filesystem changes. Check
case isolation and retention of the existing specialized fixtures. Run evaluator
tests and focused lint/format checks. Real-model rerun remains a separate manual
check: these tests cannot establish model planning quality or Verifier acceptance.
Do not claim a full-suite pass; the historical read-only worktree readiness failure
has not been reverified.

## Follow-up: classifier failure visibility

The first manual run after the fixture change did not reach Plan: classification
failed and returned `skill_selection_unavailable`. Its original report lacks the
exception category, so the exact provider/parsing cause remains unknown. Add a
case-local Trace sink in the evaluator, activate its trace context around the
adapter call and export allowlisted `skill.routing_model` metadata as
`routing_model_diagnostics`. Record only role, attempt, status, reason code and
duration; preserve all production routing behavior and exclude raw responses and
exception messages. Deterministic `_run_case` tests distinguish provider failures,
JSON/schema failures and a normal successful clarification.
