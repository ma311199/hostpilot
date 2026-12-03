# Linux STDIO MCP capability profiles — final system evidence

Status: **DONE_WITH_CONCERNS; safe unavailable outcome verified.** Initial evidence run: 2026-12-02; final review fixes and targeted characterization: 2026-12-03. The filename retains the 2026-12-01 plan identifier.

Both `web-screenshot-search` and `web-screenshot-capture` remain **unavailable**, with resources, runtime artifacts and verification records **unset**. Neither sample package installation/startup/discovery nor a real search/screenshot operation was performed. No browser, Windows executable, public live broker probe, or live application configuration change was performed in Task 6. Passing harmless fixtures do not certify sample behavior.

## Requirements, architecture, and scope

Task 6 consumes Tasks 1–5 and updates ADR-0016, ADR-0030, the roadmap and documentation index. Its supported-host sample plan is conditional: on this WSL2 host the required outcome is unavailable with no sample process launch. This report records that outcome and the demonstrated infrastructure dimensions; it does not authorize weaker limits or an unsandboxed fallback.

Worktree: `/home/mameng/.codex/worktrees/4ae3/hostpilot` (detached, isolated). The main checkout's unrelated changes were not modified. Existing untracked plan/spec documents were preserved and excluded from the commit. The initial Task 6 changed no dependencies, lockfiles, production code, resource numbers or live settings. Its final review fixes below change the process/pool modules and tests; resource numbers and live settings remain unchanged.

Module boundaries remain:

| Module | Responsibility and demonstrated scope |
| --- | --- |
| `sandbox/stdio_egress.py` | Host Unix CONNECT broker; public-only destination policy, numeric dialing, peer validation, bounded admission and stream cleanup |
| `sandbox/stdio_process.py` | Verified artifact/controller prerequisites, Bubblewrap launch, namespace-local relay, guarded MCP lease, bounded calls and cleanup; real harmless Node fixture coverage |
| `sandbox/stdio_profiles.py` | Host-owned descriptors, exclusive pool slots, generation rollover, drain and failed-cleanup quarantine; deterministic lifecycle coverage |
| `tools/routing.py`, `tools/mcp.py` | Fixed tool/profile assignment and governed discovery/invocation, atomic registration, no generic transport fallback for the reserved sample connection |
| Harness persistence/API/Vue panel | Strict bounded resource contract, transactional persistence, cancellation-safe runtime transition, measured-default reset, safe unavailable controls |
| `tests/integration/test_stdio_mcp_sandbox.py` | Added unavailable/no-child assertions; existing controlled TLS and harmless protocol fixtures remain separate from sample validation |

## Evidence chain

The committed [Task 1 baseline](2026-12-01-stdio-mcp-profile-baseline.md) is the portable host/provenance source: cached package provenance, 33 harmless boundary checks, resource probes and the unavailable outcome. The historical Task 2–5 verification below is summarized here so this report is usable in an ordinary checkout. These commands were recorded during those tasks; they were not rerun for the documentation correction. Test-file links identify tracked verification code, not separate result logs.

Historical pytest commands used `/home/mameng/hostpilot/.venv/bin/pytest` (or the then-present `.venv/bin/pytest`) from the worktree root. All pytest entries below used `-q`; Tasks 3–5 also used `-p no:cacheprovider`:

| Task | Portable evidence summary and tracked verification code |
| --- | --- |
| 2 — broker | `tests/unit/sandbox/test_stdio_egress.py tests/integration/test_stdio_mcp_sandbox.py -k 'not live'` → **95 passed, 1 deselected in 1.40s** after the shutdown fix. Real-socket backpressure regression `tests/unit/sandbox/test_stdio_egress.py -k backpressured` → **2 passed, 92 deselected in 0.56s**. Covers public-only policy, controlled TLS/redirect/rebinding and bounded shutdown; no stable public or sample claim. Code: [broker unit tests](../../tests/unit/sandbox/test_stdio_egress.py), [harmless integration fixtures](../../tests/integration/test_stdio_mcp_sandbox.py). |
| 3 — process and pool | `tests/unit/sandbox/test_stdio_process.py tests/unit/sandbox/test_stdio_profile_pool.py` → **31 passed in 0.96s** after quarantine, owned-startup shutdown and serialized-publication fixes. `tests/integration/test_stdio_mcp_sandbox.py -k 'profile_factory and factory_close_start' --tb=short` → **1 passed, 6 deselected in 0.74s** using a real harmless launcher. No aggregate enforcement controller or real browser/sample was validated. Code: [process tests](../../tests/unit/sandbox/test_stdio_process.py), [pool tests](../../tests/unit/sandbox/test_stdio_profile_pool.py), integration fixtures above. |
| 4 — Provider | `tests/unit/tools/test_mcp.py tests/unit/orchestration/test_mcp_provider_host_plugin.py tests/integration/test_mcp_transport_cancellation.py` → **47 passed, 1 warning in 4.74s**. Covers fixed discovery/dispatch, governance, provider replacement and compatible HTTP behavior. Distinct fixture PIDs are deterministic factory identities, not measured real sample PIDs; discovery fixture fidelity remains qualified below. Code: [MCP tests](../../tests/unit/tools/test_mcp.py), [provider lifecycle tests](../../tests/unit/orchestration/test_mcp_provider_host_plugin.py), [transport cancellation tests](../../tests/integration/test_mcp_transport_cancellation.py). |
| 5 — Harness | `tests/unit/persistence/test_harness_configuration.py tests/unit/api/test_app.py -k 'harness_configuration or harness_stdio or stdio_profiles or stdio_measured_null'` → **21 passed, 83 deselected, 1 warning in 7.10s** after cancellation/null fixes. From `frontend/`, `pnpm test src/HarnessSettingsPanel.test.ts` → **5 passed**. Covers bounded persistence/API/UI, generation replacement, failed replacement, cancellation and null reset with synthetic resource envelopes. Coverage instrumentation limits and their baseline reproduction are retained below. Code: [persistence tests](../../tests/unit/persistence/test_harness_configuration.py), [API tests](../../tests/unit/api/test_app.py), [Harness component tests](../../frontend/src/HarnessSettingsPanel.test.ts). |

Optional local handoff references are `.superpowers/sdd/2026-12-01-linux-stdio-mcp-profile-pool/task-1-report.md` through `task-5-report.md` and `progress.md` in that directory. These ignored workspace artifacts are not repository links or required evidence for readers of this report. The deferred review note is reproduced in full below with tracked source references.

## Current host and readiness

The Task 1 baseline observed Linux x86_64 WSL2 kernel `6.6.87.2-microsoft-standard-WSL2`, Bubblewrap `0.6.1`, `prlimit` `2.37.2`, Node `v24.15.0`, read-only cgroup v2, no usable user service scope and no Linux Edge. Task 6 did not reprovision or remeasure resource enforcement. The passing harmless fixtures independently exercised current Bubblewrap namespaces and the pinned Node executable.

| Reserved registered-tool ID | Trusted profile | Current outcome |
| --- | --- | --- |
| `web-screenshot_search_web` | `web-screenshot-search` | Unavailable; no callable registration, no process launch |
| `web-screenshot_capture_screenshot` | `web-screenshot-capture` | Unavailable; no callable registration, no process launch |

All seven public resource controls remain unset for both profiles: `cpu_quota_percent`, `memory_limit_bytes`, `process_limit`, `startup_timeout_seconds`, `tool_timeout_seconds`, `max_concurrent_calls`, and `pool_size`. No measured bounds or numeric defaults are published. Internal temporary-storage controls are also unverified; no public storage field is offered.

The production factory has no default aggregate resource controller. Read-only cgroup-v2 controller presence does not provide enforcement. Per-process `RLIMIT_CPU`, `RLIMIT_AS`, `RLIMIT_NOFILE` and `RLIMIT_FSIZE` probes from Task 1 do not prove aggregate CPU percentage, memory/RSS, per-profile process count or total storage quotas. The harmless lifecycle controller advertises fixture capabilities solely to exercise plumbing and enforces none of those aggregate dimensions.

Task 1 verified cached `@jiyae/web-screenshot-mcp@1.0.0` tarball/lock provenance read-only; cache presence is not an isolated installation or a verified immutable runtime artifact. The cached sample discovers only Windows Edge paths/`msedge.exe`. No compatible pinned Linux browser, package adaptation or production artifact/controller composition has been supplied. Earlier live broker TLS results were unstable. These gates remain closed.

## Demonstrated dimensions versus missing sample evidence

| Dimension | Actual evidence | Remaining limit |
| --- | --- | --- |
| Public/nonpublic destination policy | Broker unit cases; real Python/Node namespace clients reach controlled TLS fixture through Unix broker/relay; private, loopback, link-local, metadata and mixed-answer denials | Controlled connector substitutes the approved numeric public endpoint with a local TLS fixture and checked peer identity; no real Internet success claimed in Task 6 |
| Redirect and DNS rebind policy | Controlled HTTP 302 to loopback/metadata denied during actual Node following; next resolution of a rebound hostname denied | Not tested through the sample or real browser subrequests/navigation |
| Direct egress | Harmless Python direct IPv4/IPv6 attempts and Node raw TCP bypass fail in the isolated namespace | No real Edge UDP/QUIC/WebRTC behavior measured |
| Filesystem/environment | Baseline hidden host paths/read-only mounts and empty environment; real harmless factory fixture checks private HOME, absent host config, profile-only secret and no inherited host secret | Not a sample filesystem/environment probe; no sample storage peak or hard total quota |
| Process separation and cleanup | Deterministic profile-specific lease/PID identities; actual harmless launcher PID reaping, startup exit/timeout/cancel, call timeout/cancel/error and factory-close cleanup | No real sample two-profile PID measurement; no aggregate CPU/memory/PID enforcement or escaped-descendant controller proof |
| Pool and Provider | Exclusive admission, generation switch, old-lease drain, failed teardown quarantine; fixed mapping, fail-closed discovery, governed direct/model calls and serialized replacement | Deterministic factories do not certify actual sample concurrency or measured envelopes |
| Harness | API/persistence and Vue tests cover strict bounds, invalid payload rejection, atomic save, replacement/cancellation, null reset and unavailable controls | Synthetic measured ranges are test data; no editable resources or runnable production sample on this host |
| Sample `search_web` / `capture_screenshot` | HostPilot rejects both stable IDs and never launches a child in added integration cases | No package install/start/discovery, public URL success, screenshot, sample timeout/resource peak or browser validation performed |

The controlled TLS integration executes real TLS and the production broker policy, but its test connector deliberately supplies the public peer identity after mapping `1.1.1.1:443` to the local fixture. It proves relay/policy integration, not production Internet routing. The harmless protocol fixture's Edge executable is a small Node program used to inspect wrapper arguments, not Edge.

## Task 6 integration assertion

`test_registered_sample_ids_remain_unavailable_without_any_child_launch` covers both the default missing pool and an attached real pool with the unchanged unmeasured shipped descriptors. It checks the exact mapping, `resources/runtime/verification is None`, explicit acquisition denial for each profile, failed sample connection with zero discovered tools, empty callable registry, and denial through `MCPToolProvider.call_tool` for **both** stable IDs. Guards fail before any `subprocess.Popen`, asyncio subprocess exec/shell, or generic transport construction; recorded child attempts stay empty after cleanup. This verifies current shipped readiness, not a permanent WSL2 platform deny.

The initial new-test run reported `2 failed, 7 deselected, 1 warning in 1.21s` because the test used nonexistent `ToolConnectionStatus.server_name`; it was corrected to the existing `connection_id` contract. This was a test-authoring error, not a production regression or product red/green claim. The initial integration additions changed no production implementation; the final review fixes below do change the process/pool modules.

Final scoped command:

```text
/home/mameng/hostpilot/.venv/bin/pytest -q -p no:cacheprovider tests/integration/test_stdio_mcp_sandbox.py -k 'not live' --tb=short
8 passed, 1 deselected, 1 warning in 4.87s
```

The eight cases comprise two unavailable/no-child cases, one controlled namespace/TLS egress case, and five harmless protocol lifecycle cases. The only deselected case is the unstable public `[live]` broker probe. The warning is the inherited FastMCP `AuthlibDeprecationWarning` for `authlib.jose`.

## Complete authorized quality checks

The worktree has no `.venv`; the existing project environment was used directly without creating a symlink or installing dependencies. Cache output goes to `/tmp`. `UV_NO_SYNC=1` reuses that installed environment; `--locked` and a separate lock check retain lock validation. The sole public broker parameter is excluded by `PYTEST_ADDOPTS`; unlike `-k 'not live'`, this expression keeps all other local tests containing “live”.

```bash
UV_NO_SYNC=1 UV_PROJECT_ENVIRONMENT=/home/mameng/hostpilot/.venv \
UV_CACHE_DIR=/tmp/hostpilot-task6-uv RUFF_CACHE_DIR=/tmp/hostpilot-task6-ruff \
MYPY_CACHE_DIR=/tmp/hostpilot-task6-mypy \
PYTEST_ADDOPTS="-p no:cacheprovider -k 'not (isolated_python_and_pinned_node_use_only_unix_broker and live)'" \
bash scripts/check_quality.sh
```

Exact output summaries:

```text
243 files already formatted
All checks passed!
Success: no issues found in 133 source files
FAILED tests/unit/api/test_app.py::test_tool_catalog_reports_safe_configuration_and_approval_status
1 failed, 923 passed, 1 deselected, 1 warning in 128.51s (0:02:08)
```

Script exit **1**. The sole failure at `tests/unit/api/test_app.py:1172` remains `write_text_file.configured == False` versus a fresh `LinuxWorkspaceSandbox().host_supported == True`. It recurs from Tasks 3–5 and was present in Task 5's pre-change red run. Final review characterization below reproduces it on clean pre-branch source and attributes it to read-only cwd plus an existing test assumption, rather than failed Bubblewrap readiness. All **924 non-public tests** executed; the single public broker case did not. No new full-suite failure was observed.

Because the shell script uses `set -e`, its trailing lock check was not reached. It was run separately:

```text
UV_CACHE_DIR=/tmp/hostpilot-task6-uv uv lock --check
Using CPython 3.11.18
Resolved 208 packages in 7ms
[exit 0]

git diff --check
[exit 0, no output]
```

Frontend commands ran from `frontend/`:

| Command | Actual result |
| --- | --- |
| `pnpm test` (default sandbox) | Exit 1 before tests: EROFS writing Vite temporary bundled config under the worktree |
| `pnpm test` (normal approval retry) | Exit 1: `Test Files no tests`, `Tests no tests`, `Errors 18 errors`, duration `80.51s`; fork worker startup/termination timeouts |
| `pnpm test --maxWorkers=1` (normal approval) | Exit 0: **18 test files passed, 96 tests passed**, duration **10.34s** |
| `pnpm lint` | Exit 0, `$ eslint .` |
| `pnpm build` (default sandbox) | Exit 1: TS5033/EROFS writing two `.tsbuildinfo` files |
| `pnpm build` (normal approval retry) | Exit 0: `vue-tsc -b --pretty false` passed; Vite **53 modules transformed**, built in **450ms** |

The bounded-worker retry changed only the test invocation; no test was excluded and no frontend source/configuration changed. Default fork startup remains an environment limitation; no unmeasured root cause such as memory exhaustion is asserted. Approved build assets were `dist/index.html` (0.58 kB), CSS (65.93 kB) and JS (190.29 kB). No running-browser journey or Playwright suite was executed.

Raw Task 6 command logs remain at `/tmp/hostpilot-task6-quality.log` and `/tmp/hostpilot-task6-frontend-{test,test-approved,test-single,lint,build,build-approved}.log` for this session; the summaries above are the durable record.

## Coverage, known concerns, and next gate

No new coverage instrumentation was run. Task 2 recorded broker 88% statement coverage; Task 3 recorded process/profile modules 93% each; these are historical task-specific measurements, not current whole-branch percentages. Task 5 isolated persistence coverage was 85% (123 statements, 18 missed). Full coverage instrumentation failed in MCP/Pydantic generic imports with `KeyError: 'pydantic.root_model'`; Task 5 reproduced that import failure on exported unchanged Task 4 baseline `c230baa`. Plain pytest succeeds in those import paths. No reliable aggregate/API coverage percentage is claimed and no dependency workaround was introduced.

The final whole-branch review addressed the **Task 4 low-priority test-fidelity note**: discovery test factories return raw tools while the production lease filters by profile ([MCP discovery tests](../../tests/unit/tools/test_mcp.py); [production lease `list_tools`](../../src/hostpilot/sandbox/stdio_process.py)). Unknown tools remain uncallable, but raw-fixture rejection coverage does not independently demonstrate the combined production wrapper/provider path. The new composed wrapper/pool/Provider test below covers that path: unknown raw tools are filtered, while duplicate assigned or missing assigned tools cause atomic discovery rejection. The note is resolved without changing authorization behavior.

Remaining gates before either sample profile may become available:

1. A concrete trusted adapter must prove aggregate process-tree CPU/memory/PID control, all-member cleanup and any required total temporary-storage limits on the target Linux host. Controller protocol/fixture claims do not satisfy this.
2. Isolated reproducible provisioning must produce immutable hash-verified Node/package artifacts from the pinned provenance; capture additionally needs a compatible pinned Linux Edge artifact and reviewed sample browser lookup adaptation.
3. Verify stable real broker public TLS and real sample/browser redirects, subrequests and direct-egress prevention without controlled connectors or host fallback.
4. Measure each real profile's startup, peak resource use, sequential/concurrent calls, timeouts, cancellation, cleanup and distinct process IDs; derive independent bounded resource envelopes from those measurements.
5. Retain the documented independent read-only-workspace quality-test limitation, coverage instrumentation failure and default frontend worker-start limitation with their recorded scope; the discovery-fidelity note is resolved below.

No skipped or unavailable sample operation counts as passing. The initial Task 6 documentation/integration additions and final process/pool fixes remain reviewable separately; no live migration, package cleanup or configuration rollback is required.


## Final review fixes and readiness ruling (2026-12-03)

The [process factory](../../src/hostpilot/sandbox/stdio_process.py) now propagates a distinct startup-cleanup failure. The [pool](../../src/hostpilot/sandbox/stdio_profiles.py) locks that profile unavailable across generations and makes shutdown report unreaped startup boundaries. Factory ownership is retained; the conservative latch requires manager replacement after verified cleanup. A profile configuration change now preserves equal profile states and drains only changed/removed states, so changing search cannot cancel active capture or discard idle capture. Stale generation requests remain rejected.

[Process regressions](../../tests/unit/sandbox/test_stdio_process.py) and [pool regressions](../../tests/unit/sandbox/test_stdio_profile_pool.py) first reproduced two failures: two spawn attempts after failed initialization/cleanup, and capture cancellation after a search-only transition. After repair, [composed discovery/call coverage](../../tests/unit/tools/test_mcp.py) uses production lease filtering and dispatch through real pool/Provider, including an active capture call completing after search's drain deadline. Unknown raw tools are filtered and stay uncallable; duplicate assigned/missing assigned tools cause Provider rejection without partial registration. These fixture results do not certify the sample or browser.

Final scoped verification reused the existing virtual environment; no full suite or public/sample operation was run:

```text
/home/mameng/hostpilot/.venv/bin/pytest -q -p no:cacheprovider tests/unit/sandbox/test_stdio_process.py tests/unit/sandbox/test_stdio_profile_pool.py -k 'failed_startup_cleanup or preserves_active' --tb=short
2 failed, 31 deselected in 0.32s [before repair]

/home/mameng/hostpilot/.venv/bin/pytest -q -p no:cacheprovider tests/unit/sandbox/test_stdio_process.py tests/unit/sandbox/test_stdio_profile_pool.py tests/unit/tools/test_mcp.py tests/unit/orchestration/test_mcp_provider_host_plugin.py tests/integration/test_mcp_transport_cancellation.py tests/integration/test_stdio_mcp_sandbox.py -k 'not live' --tb=short
91 passed, 1 deselected, 1 warning in 12.58s

/home/mameng/hostpilot/.venv/bin/pytest -q -p no:cacheprovider tests/unit/persistence/test_harness_configuration.py tests/unit/api/test_app.py -k 'harness_configuration or harness_stdio or stdio_profiles or stdio_measured_null' --tb=short
21 passed, 83 deselected, 1 warning in 6.86s
```

Ruff check passes and format reports **5 files already formatted** for the two changed production modules and three changed unit-test files; mypy with `/tmp/hostpilot-final-review-mypy` reports **no issues in 2 source files**. No new coverage percentage is claimed. The historical complete quality gate remains red as recorded above.

Targeted readiness characterization disproves the previous variable-probe explanation: all observed Bubblewrap probes exit **0**, with empty stderr. The catalog correctly reports **OS 沙箱已就绪**; write-tool configuration is false because `inspect_workspace` cannot write the isolated worktree under the ordinary filesystem sandbox. Its safe status message explicitly says the workspace is read-only. The existing test at line 1172 compares configuration only to `host_supported` and omits that independent write-permission condition.

| Source and working directory | Exact targeted test result | Workspace and catalog |
| --- | --- | --- |
| Clean pre-branch `043b600`, writable `/tmp` export | **1 passed, 1 warning in 1.74s** | Probe success; no mismatch |
| Clean pre-branch `043b600`, original read-only worktree cwd | **1 failed, 2 warnings in 1.54s** | `read_only=True`, `configured=False`, same line 1172 failure |
| Current source, writable `/tmp` export cwd | **1 passed, 2 warnings in 1.61s** | `read_only=False`, `configured=True` |
| Current source, original read-only worktree cwd | **1 failed, 2 warnings in 1.97s** | `read_only=True`, `configured=False`, same line 1172 failure |

The temporary diagnostic runs only `tests/unit/api/test_app.py::test_tool_catalog_reports_safe_configuration_and_approval_status`, captures harmless probe stderr and safe workspace/catalog status, and independently selects source/cwd. The extra warning in the final diagnostic is AnyIO assertion rewriting after early TestClient import; the original warning is FastMCP/Authlib deprecation. The pre-branch export contains the unchanged test and source. `git diff 043b600 -- src/hostpilot/workspace.py src/hostpilot/sandbox/linux.py src/hostpilot/sandbox/filesystem.py` produces no output.

**Ruling:** this is an independently reproduced environment/test-assumption limitation accepted outside the branch's fix scope. No unrelated production/test readiness change is made, and no full quality success is claimed. A future quality run must select a writable workspace or separately correct the old test's writability assumption. Both shipped sample profiles and all unverified resource/runtime/verification values remain unavailable/unset.


## Cancellation cleanup review follow-up (2026-12-03)

The scoped re-review found that `StdioProcessFactory.start()` ignored a `StdioStartupCleanupError` returned by its cancelled owned startup task. The follow-up now preserves that error, allowing `StdioProfilePool._start_operation()` to latch the profile unavailable; later generations remain blocked, and pool shutdown reports the unreaped startup boundary.

The regression first failed as expected: the startup timeout surfaced as `TimeoutError` and the profile was not latched. After the fix:

```text
/home/mameng/hostpilot/.venv/bin/pytest -q -p no:cacheprovider tests/unit/sandbox/test_stdio_process.py tests/unit/sandbox/test_stdio_profile_pool.py
34 passed in 1.26s

RUFF_CACHE_DIR=/tmp/hostpilot-stdio-ruff-cache /home/mameng/hostpilot/.venv/bin/ruff check src/hostpilot/sandbox/stdio_process.py tests/unit/sandbox/test_stdio_process.py
All checks passed!

/home/mameng/hostpilot/.venv/bin/mypy --cache-dir=/tmp/hostpilot-stdio-mypy-cache --follow-imports=silent src/hostpilot/sandbox/stdio_process.py src/hostpilot/sandbox/stdio_profiles.py
Success: no issues found in 2 source files

git diff --check
[exit 0, no output]
```

No full suite, public live test, sample install, or sample execution was run for this follow-up. The prior whole-branch quality run remains red as documented above. The cancellation/timeout cleanup finding is **fixed and regression-tested**; both shipped sample profiles/resources remain unavailable/unset pending the independent host-readiness gates.

## Pre-merge verification (2026-12-03)

The standard quality script could not create a worktree-local `.venv` because this managed worktree is read-only. Running it with the main checkout's existing environment then stopped while uv attempted to build an editable install into read-only `src/hostpilot.egg-info`. The equivalent checks were run directly against this worktree source with temporary caches:

```text
/home/mameng/hostpilot/.venv/bin/ruff format --check src/hostpilot tests
243 files already formatted

/home/mameng/hostpilot/.venv/bin/ruff check src/hostpilot tests
All checks passed!

/home/mameng/hostpilot/.venv/bin/mypy --cache-dir=/tmp/hostpilot-merge-mypy --follow-imports=silent src/hostpilot
Success: no issues found in 133 source files

PYTEST_ADDOPTS="-p no:cacheprovider -k 'not (isolated_python_and_pinned_node_use_only_unix_broker and live)'" /home/mameng/hostpilot/.venv/bin/pytest -q
1 failed, 929 passed, 1 deselected, 1 warning in 109.73s
```

The sole failure is the previously characterized `tests/unit/api/test_app.py::test_tool_catalog_reports_safe_configuration_and_approval_status`: in this read-only worktree, `write_text_file.configured` is false while `LinuxWorkspaceSandbox().host_supported` is true. The same baseline/current source comparison in the earlier section shows this assertion passes with a writable cwd and fails with the read-only worktree cwd. Preserve this as a known environment/test-assumption limitation; the complete quality run is **not green**. No public live or sample operation was included.
