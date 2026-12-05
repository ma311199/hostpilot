# Stage C synthetic file search semantics

## Intent and scope

Continuing the user-authorized effort to reduce low-value Plan searches exposed
an evaluator defect: `_search` uses a lookup of canned patterns, returns no files
for `README*`, returns all Markdown files for many exact-name queries, and ignores
`path`, `max_depth` and `max_results`. This distorts the evidence a Plan receives.

Correct the evaluator before judging further model search changes. Use the
existing all-file synthetic inventory as the source of searchable paths. Apply
case-insensitive basename glob matching, directory scope, relative depth and
result limits. Return workspace-relative paths and an accurate truncation flag.
Validate virtual directory existence from the inventory; keep all content reads
in memory and retain path/policy/approval validation through ToolExecutor.
`scanned_entries` counts inspected virtual entries, including directories.

Alternatives: further prompt instructions would still leave false tool results;
materializing the fixture on disk would change the evaluation isolation model.
No production tool or Plan policy changes, new dependencies, budget changes,
model calls or STDIO sample invocations are required.

## Verification

Compare governed stub results with `WorkspaceFiles.search_files` on a separate
test-only copy of the same synthetic inventory. Cover README globs, exact names,
case folding, directory scope, depth, result truncation, empty matches and existing
case-local YAML/SQL/Python files. Keep an absent-directory regression and assert
the evaluator workspace remains empty. Test-only disk files serve as an oracle;
the evaluator never reads them. Existing fixture discovery and routing diagnostic
tests must remain green. A later manual nonstreaming model run is required to
evaluate model search efficiency; deterministic checks cannot promise improvement.
