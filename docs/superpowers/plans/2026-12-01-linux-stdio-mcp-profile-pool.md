# Linux STDIO MCP Profile Pool Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Run the configured `web-screenshot` STDIO MCP tools in Linux OS-isolated, profile-specific process pools with safe public Internet access and user-adjustable resource limits.

**Architecture:** HostPilot code maps the stable `web-screenshot` tool IDs to trusted profiles. A Linux process manager launches one MCP server instance per profile inside Bubblewrap, enforces egress through a public-destination filter, and pools instances without sharing them across profiles. Harness configuration persists only bounded resource tunables and applies them by draining/rebuilding the affected pool.

**Tech Stack:** Python 3.12, FastAPI/Pydantic, FastMCP stdio transport, asyncio, Bubblewrap, Linux resource controls (verified on the target host), SQLite, Vue 3/TypeScript, pytest, Vitest.

**Spec:** `docs/superpowers/specs/2026-12-01-stdio-mcp-capability-profile-design.md`

## Global Constraints

- Follow ADR-0030: different capability profiles never share an STDIO process; unsupported or unproven isolation fails closed.
- First-release tool-to-profile mapping is code-owned; Harness settings can tune only bounded resource and lifecycle values for known profiles.
- `web-screenshot` may reach arbitrary public Internet destinations; loopback, private, link-local, multicast, and cloud metadata destinations must be blocked at connection time, including DNS answers and redirects.
- Do not execute package installation or server code outside its declared sandbox as part of provisioning or launch. Pin the package and transitive runtime inputs before enabling the sample.
- Do not mount the user's browser profile or inherit the complete HostPilot environment. Inject only profile-scoped variables and secrets.
- Set resource defaults and editable ranges only after measuring both sample tools and confirming which Linux controls work in the target WSL2 host.
- Never log secret values, page contents, screenshots, full tool arguments, or unrestricted subprocess output.
- No unsandboxed fallback is permitted when the sandbox, egress guard, browser runtime, or resource control is unavailable.

## Review Focus

- **DNS rebinding, redirects, and browser subrequests to private or metadata addresses:** the egress tests in Task 2 must prove that every resolved connection target is checked, not only the initial URL.
- **A package cache hit hiding an unpinned or host-side install path:** Task 1 records exact package/runtime provenance and proves installation/startup occurs inside the isolation boundary.
- **Cross-profile process reuse or dispatch to a tool outside the profile allowlist:** Task 4 tests two profiles for one server and verifies distinct processes and rejected cross-profile calls.
- **Runtime reconfiguration while calls are active:** Task 5 tests that old leases drain safely, new calls use the new bounded settings, and failed replacement leaves the profile unavailable.
- **Cancellation or timeout leaving Edge/Node descendants alive:** Task 3/4 integration tests inspect and reap the entire process tree before releasing a pool slot.

---

### Task 1: Measure the sample and establish the host/provisioning baseline

**Files:**
- Create: `docs/test-results/2026-12-01-stdio-mcp-profile-baseline.md`
- Temporary spike artifacts: `/tmp/hostpilot-stdio-profile-probe/` (remove after recording the report; do not add unsandboxed launch code to the repository)

**Interfaces:**
- Consumes: current configured `web-screenshot` server and approved sample design.
- Produces: measured baseline for `search_web` and `capture_screenshot`, supported host controls, exact package/browser provisioning requirements, and initial bounded profile values if the sample can run safely. If required host controls or a Linux browser are unavailable, record the exact blockers and leave both profiles unavailable with resource values unset. This task does not newly enable either tool under the isolated product runtime.

- [x] **Step 1: Record read-only host capabilities and current package provenance**

  Inspect Linux kernel/WSL version, Bubblewrap probe, cgroup v2 availability, `prlimit`, Node/npm versions, Edge executable/runtime, and the currently cached package version. Do not print environment values or invoke an unsandboxed server.

- [x] **Step 2: Build a disposable isolated feasibility probe**

  In `/tmp/hostpilot-stdio-profile-probe/`, create a throwaway launcher and public-only egress proxy prototype. The launcher must place package installation/startup and Edge inside Bubblewrap, enforce private-address denial, clear the environment, and use only host controls confirmed in Step 1. Do not add this prototype to the product tree.

- [x] **Step 3: Prove the probe's safety boundary before invoking the sample**

  From a harmless process inside the temporary sandbox, prove public HTTPS works through the proxy and loopback/private/link-local/multicast/metadata/direct-egress attempts fail. If any test fails or the host cannot enforce it, stop and mark the sample unavailable; do not run either MCP tool.

- [x] **Step 4: Measure each sample tool only in the proven disposable sandbox**

  Use a harmless public test page for screenshot capture and the configured search tool. Capture cold/warm startup, idle/peak RSS and CPU, descendant PIDs, temporary storage, network destinations, sequential/concurrent behavior, timeout, cancellation, and clean shutdown. Do not capture or persist page contents or screenshots. If the host cannot provide enforced public egress plus private-address blocking, record the profile as unavailable and stop before enabling tool execution.

- [x] **Step 5: Record pinned provisioning inputs and measured supported limits**

  Write exact package/browser evidence, package source/cache strategy, host/kernel details, measurement method, supported controls, measured defaults/ranges if available, or explicit unset values and blockers if not. A profile limit is accepted only when the mechanism enforces it on this host.

**Expected deliverable:** an evidence-backed baseline that either supplies measured profile ranges and reproducible isolated provisioning inputs, or records why the profiles must remain unavailable. No product tool is enabled by this task.

---

### Task 2: Implement public-only egress for isolated networked MCP processes

**Files:**
- Create: `src/hostpilot/sandbox/stdio_egress.py`
- Modify: `src/hostpilot/sandbox/ports.py`
- Test: `tests/unit/sandbox/test_stdio_egress.py`
- Create: `tests/integration/test_stdio_mcp_sandbox.py`

**Interfaces:**
- Consumes: Task 1 host probe and the public/private destination requirements.
- Produces: an async egress service usable by isolated Node/Edge processes through a mounted Unix socket or another verified local-only channel; destination decisions are re-evaluated after DNS resolution and on every redirect/connection.

- [ ] **Step 1: Write tests for allowed public targets and denied address classes**

  Cover public IPv4/IPv6, loopback, RFC1918/ULA, link-local, multicast, cloud metadata addresses, mixed DNS answers, DNS rebinding, redirects, CONNECT, malformed hostnames, and proxy bypass attempts. Exercise Node 24 environment-proxy fetch through a test-only sandbox-local TCP-to-Unix relay. Assert blocked targets never receive a connection and direct network access fails. Browser-wrapper behavior is tested with the process launcher in Task 3.

- [ ] **Step 2: Run the focused tests and confirm they fail**

  Run: `.venv/bin/pytest -q tests/unit/sandbox/test_stdio_egress.py`
  Expected: FAIL because no STDIO egress service exists.

- [ ] **Step 3: Implement a default-deny egress broker**

  Resolve names in the broker, reject every non-public result, connect only to the checked address, and re-check each new connection. Keep the host broker on a Unix socket; implement a narrow CONNECT client protocol that can be reached only through a test relay inside a network namespace. No host TCP interface is reachable from the sandbox. Pin Node to the version whose environment-proxy support is verified. Leave browser launch/proxy adaptation to Task 3; if no Linux browser is available, capture remains unavailable.

- [ ] **Step 4: Add host integration probes**

  Prove a harmless Python and pinned Node client inside an isolated network namespace can reach a public HTTPS test endpoint only through the Unix-socket broker relay, while loopback, private, link-local, multicast, metadata, DNS-rebound targets, redirects to blocked targets, and direct-network bypass fail. This does not enable the sample profiles; Task 3 must separately prove package/browser startup.

- [ ] **Step 5: Run focused unit and integration tests**

  Run: `.venv/bin/pytest -q tests/unit/sandbox/test_stdio_egress.py tests/integration/test_stdio_mcp_sandbox.py`
  Expected: PASS, including blocked-target assertions.

---

### Task 3: Add an isolated persistent STDIO process supervisor and profile pool

**Files:**
- Create: `src/hostpilot/sandbox/stdio_process.py`
- Create: `src/hostpilot/sandbox/stdio_profiles.py`
- Modify: `src/hostpilot/sandbox/__init__.py`
- Test: `tests/unit/sandbox/test_stdio_process.py`
- Test: `tests/unit/sandbox/test_stdio_profile_pool.py`
- Modify: `tests/integration/test_stdio_mcp_sandbox.py`

**Interfaces:**
- Consumes: Task 1 pinned runtime/profile measurements and Task 2 egress broker.
- Produces: `StdioSandboxProfile`, `StdioProcessFactory.start(profile, resources) -> StdioMcpClientLease`, and `StdioProfilePool.acquire(profile_id, generation) -> AsyncContextManager[StdioMcpClientLease]`; pool reconfiguration drains a generation while existing leases finish or reach bounded cancellation.

- [ ] **Step 1: Write unit tests for sandbox command construction and profile validation**

  Assert Bubblewrap uses an isolated namespace, read-only minimal runtime/browser mounts, a private temporary directory, cleared environment, profile-only secrets, a local relay to the Unix egress broker, measured resource controls, bounded startup/call timeouts, and no user browser profile. Assert the capture-profile Edge wrapper forces the broker proxy and disables UDP/QUIC bypass. Reject unsupported controls and untrusted mounts.

- [ ] **Step 2: Write pool lifecycle tests**

  Assert same-profile concurrent leases obey configured pool/concurrency limits; different profile IDs never share a PID/client; acquisition timeout is bounded; unhealthy, cancelled, timed-out, or failed-start processes are removed and reaped; `aclose()` drains all sessions and descendants.

- [ ] **Step 3: Run focused tests and confirm they fail**

  Run: `.venv/bin/pytest -q tests/unit/sandbox/test_stdio_process.py tests/unit/sandbox/test_stdio_profile_pool.py`
  Expected: FAIL because the profile process manager and pool do not exist.

- [ ] **Step 4: Implement the process factory using verified Linux controls**

  Launch the pinned Node package and, only when present, Linux Edge runtime inside Bubblewrap. Apply only controls proven by Task 1; expose unsupported dimensions as unavailable. Do not use `npx -y` in a way that downloads or runs package install code outside the sandbox. Place the TCP-to-Unix relay inside the isolated network namespace and route the Edge wrapper through it. If Linux Edge or aggregate resource controls are absent, capture/search profiles remain unavailable.

- [ ] **Step 5: Implement profile-keyed pool leases, generation rollover, and teardown**

  Keep a persistent MCP process per pool slot. Bound queueing and startup; after timeout/cancellation kill and reap the entire process group before returning the slot. On reconfiguration, mark the old generation draining, prevent new leases, and close it after current leases finish; never return a failed or generation-stale process to the pool.

- [ ] **Step 6: Run focused process and pool tests**

  Run: `.venv/bin/pytest -q tests/unit/sandbox/test_stdio_process.py tests/unit/sandbox/test_stdio_profile_pool.py`
  Expected: PASS.

---

### Task 4: Route the sample's stable tool IDs through code-owned profiles

**Files:**
- Modify: `src/hostpilot/tools/mcp.py`
- Modify: `src/hostpilot/tools/routing.py`
- Modify: `src/hostpilot/orchestration/mcp_provider_host_plugin.py`
- Test: `tests/unit/tools/test_mcp.py`
- Test: `tests/unit/orchestration/test_mcp_provider_host_plugin.py`
- Test: `tests/integration/test_mcp_transport_cancellation.py`

**Interfaces:**
- Consumes: `StdioProfilePool` from Task 3 and stable exposed names `web-screenshot_search_web` / `web-screenshot_capture_screenshot`.
- Produces: code-owned mapping `web-screenshot_search_web -> web-screenshot-search` and `web-screenshot_capture_screenshot -> web-screenshot-capture`; MCP discovery is accepted only after profile readiness; calls route only through a lease for the mapped profile.

- [ ] **Step 1: Add tests for static tool-to-profile mapping and fail-closed discovery**

  Assert unknown tools, duplicate IDs, missing mappings, unavailable profile probes, or mismatched server tools are not registered as callable. Assert `search_web` and `capture_screenshot` use only their mapped profile clients.

- [ ] **Step 2: Add tests proving cross-profile separation**

  Use fake process factories with distinct PIDs and assert the MCP call reaches the matching process only; a process from one profile cannot service the other's tool even when both sessions expose both server tools.

- [ ] **Step 3: Run focused tests and confirm they fail**

  Run: `.venv/bin/pytest -q tests/unit/tools/test_mcp.py tests/unit/orchestration/test_mcp_provider_host_plugin.py`
  Expected: FAIL because current routing creates one unsandboxed `StdioTransport` per server.

- [ ] **Step 4: Integrate profile-aware discovery and invocation**

  Preserve existing authorization, confirmation, budget, timeout, audit, and result-validation flow. Tool discovery may inspect a server only inside its profile process; register only the tool IDs allowed by the mapping. HTTP MCP and built-in in-process MCP retain their current transports.

- [ ] **Step 5: Integrate provider replacement and close**

  Drain and close the prior profile pools on provider replacement, configuration disable/delete, and Host shutdown. Prevent replacement from closing a process still leased to an active invocation until its lease drains or reaches bounded cancellation.

- [ ] **Step 6: Run MCP lifecycle and cancellation regressions**

  Run: `.venv/bin/pytest -q tests/unit/tools/test_mcp.py tests/unit/orchestration/test_mcp_provider_host_plugin.py tests/integration/test_mcp_transport_cancellation.py`
  Expected: PASS; HTTP and in-process MCP behavior remains unchanged.

---

### Task 5: Expose bounded profile resource tuning in Harness settings

**Files:**
- Modify: `src/hostpilot/persistence/harness_configuration.py`
- Modify: `src/hostpilot/api/app.py`
- Modify: `frontend/src/api/harness.ts`
- Modify: `frontend/src/HarnessSettingsPanel.vue`
- Test: `tests/unit/persistence/test_harness_configuration.py`
- Test: `tests/unit/api/test_app.py`
- Test: `frontend/src/HarnessSettingsPanel.test.ts`

**Interfaces:**
- Consumes: profile IDs and measured bounds/defaults from Tasks 1 and 3; process-pool reconfigure API from Task 3.
- Produces: `HarnessConfiguration.stdio_mcp_profiles: dict[StdioMcpProfileId, StdioMcpProfileResources]`, keyed by `web-screenshot-search` and `web-screenshot-capture`. `StdioMcpProfileResources` contains only measured/supported values for `cpu_quota_percent`, `memory_limit_bytes`, `process_limit`, `startup_timeout_seconds`, `tool_timeout_seconds`, `max_concurrent_calls`, and `pool_size`; a temporary-storage field is included only if Task 1 proves a hard host limit. If Task 1 cannot establish safe values, both entries remain unset and the UI reports them unavailable instead of showing speculative tunables. No API field can change tool mappings, mounts, network permissions, or secrets.

- [ ] **Step 1: Add model and store tests**

  Cover defaults, bounds, unsupported dimensions, legacy JSON load with missing new fields, atomic save/reload, and rejection of unknown profile IDs or extra permission fields.

- [ ] **Step 2: Add API tests**

  Assert GET returns safe profile tunables, PUT validates bounded values and persists them, and responses never expose command environments or secret values. Invalid values return 422 without partially applying configuration.

- [ ] **Step 3: Add frontend tests for display, editing, validation, and save**

  Assert each fixed profile shows only supported resource controls and that returned values update the form after save. Explain unavailable controls without presenting a false editable limit.

- [ ] **Step 4: Run the focused tests and confirm they fail**

  Run: `.venv/bin/pytest -q tests/unit/persistence/test_harness_configuration.py tests/unit/api/test_app.py`; from `frontend/`, run `pnpm test src/HarnessSettingsPanel.test.ts`.
  Expected: FAIL because Harness has no STDIO profile settings.

- [ ] **Step 5: Implement bounded persistence, API apply, and UI controls**

  Extend the existing Harness configuration model/store and UI. Validate supported ranges from the trusted profile definitions. After persistence succeeds, ask the MCP profile manager to roll to a new generation; keep old leases alive until released, and report the profile unavailable if replacement fails.

- [ ] **Step 6: Run focused backend and frontend tests**

  Run: `.venv/bin/pytest -q tests/unit/persistence/test_harness_configuration.py tests/unit/api/test_app.py`; from `frontend/`, run `pnpm test src/HarnessSettingsPanel.test.ts`.
  Expected: PASS.

---

### Task 6: Verify the real sample under isolation and update architecture records

**Files:**
- Modify: `docs/decisions/0030-cross-platform-code-and-mcp-sandbox-boundaries.md`
- Modify: `docs/decisions/0016-local-stdio-mcp-servers.md`
- Modify: `docs/roadmap.md`
- Modify: `docs/README.md`
- Create: `docs/test-results/2026-12-01-linux-stdio-mcp-profile-pool.md`
- Test: `tests/integration/test_stdio_mcp_sandbox.py`

**Interfaces:**
- Consumes: Tasks 1–5, including final sample limits, readiness state, profile UI, and provider lifecycle.
- Produces: system-level evidence and current docs that distinguish implemented isolation from unsupported controls.

- [ ] **Step 1: Add end-to-end sample tests**

  Exercise `search_web` and `capture_screenshot` through HostPilot's registered tool IDs. Verify public URLs work; private, loopback, link-local, metadata, redirect-to-private, DNS-rebind, and direct-egress probes fail; filesystem/environment probes cannot access the host; separate profile PIDs and cleanup are proven.

- [ ] **Step 2: Run sample integration tests and record measurements**

  Run: `.venv/bin/pytest -q tests/integration/test_stdio_mcp_sandbox.py`
  Expected: PASS on a supported Linux host; on this WSL2 host, assert safe unavailable status and no process launch. Record any dimensions actually measured and retain unsupported CPU, aggregate memory, PID, storage, browser, and sample behavior as unavailable; never substitute unsandboxed execution. Do not label skipped sample operations as passing sample behavior.

- [ ] **Step 3: Update ADRs, roadmap, and test index**

  Mark only demonstrated dimensions as implemented. Preserve explicit unsupported limits and the fail-closed behavior; link the sample report from the roadmap and docs index.

- [ ] **Step 4: Run the complete authorized quality checks**

  Run from the repository root: `bash scripts/check_quality.sh` and `git diff --check`. From `frontend/`, run `pnpm test`, `pnpm lint`, and `pnpm build`.
  Expected: all pass; report exact Python/frontend counts and any pre-existing failures separately.

---

## Plan self-review

- **Spec coverage:** capability mapping and process separation are Tasks 3–4; public egress safety is Task 2 and Task 6; package/browser provenance and measurements are Tasks 1 and 6; resource tuning and runtime replacement are Task 5; fail-closed status and safe diagnostics are Tasks 1, 4, and 5; docs and system evidence are Task 6.
- **Dependencies:** Task 1 establishes host constraints and sample inputs; Task 2 supplies egress to Task 3; Task 3 supplies the process pool used by Tasks 4–5; Task 6 validates the integrated behavior.
- **Open evidence gates:** if Task 1 or Task 2 proves that package provisioning, public-only egress, browser runtime isolation, or a required resource limit cannot be enforced, the affected profile remains unavailable. Do not weaken the approved boundary to make the sample pass.
- **Workspace constraint:** the current `main` checkout already contains unrelated uncommitted work. Execute this plan in an isolated worktree or another explicitly approved isolated workspace; do not alter, stage, or discard those existing changes.
