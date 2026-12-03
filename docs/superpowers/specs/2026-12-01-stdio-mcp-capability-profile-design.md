# Linux STDIO MCP Capability Profiles and Process Pool

## Intent

Implement the Linux STDIO MCP isolation direction in [ADR-0030](../../decisions/0030-cross-platform-code-and-mcp-sandbox-boundaries.md), using the currently configured `web-screenshot` server as the first real sample. Today HostPilot starts an external STDIO server as a local child process without an OS sandbox. Tool policy and confirmation govern whether a tool may be called, but do not restrict that child process's operating-system access.

The configured sample currently exposes `web-screenshot_search_web` and `web-screenshot_capture_screenshot`. The first is described as web search; the second opens a requested page and uses Microsoft Edge to capture a screenshot. Both need network access, while screenshot capture also needs a browser runtime and its child processes. The live connection reports two discovered tools. This is configuration and catalog evidence; it is not a resource baseline or a claim that either tool has been exercised for this design.

## Goals

- Run configured Linux STDIO MCP Server processes inside an OS-enforced sandbox and fail closed when its required isolation is unavailable.
- Select a trusted, HostPilot-managed capability profile for each tool. In the first release, stable `web-screenshot` tool IDs map to profiles in code; each process instance serves only tools assigned to its profile, and instances with different profiles never share a process.
- Let the user tune supported resource limits for the existing profiles in Harness configuration, persist those values, validate them against safe bounds and host support, and apply changes by draining/rebuilding the affected pool.
- Allow a profile-specific pool to serve concurrent calls without starting a new MCP server for every call.
- Preserve MCP discovery, stable tool IDs, Tool Registry/Policy/approval/budget/audit behavior, request cancellation, timeouts, and provider replacement/close semantics.
- Use `web-screenshot` to measure startup and peak resource use, process-tree behavior, filesystem access, network behavior, browser dependencies, concurrency, cancellation, and cleanup before setting profile limits.
- Ensure package preparation and startup do not execute an untrusted package outside its declared isolation boundary. The current unpinned `npx -y` configuration must not silently download or run package code on the host as a side effect of enabling sandboxed execution.
- Document which isolation dimensions are enforced by Linux mechanisms and which are unsupported. Do not claim a hard limit where the host has no enforcing mechanism.

## Non-goals

- Windows STDIO isolation or a Windows Agent.
- Treating process separation, confirmation, tool allowlisting, or a container name alone as proof of OS isolation.
- Trusting server-provided tool descriptions or schemas to grant capabilities.
- Automatically enabling arbitrary third-party STDIO servers in a sandbox profile without an explicit HostPilot capability assignment.
- Choosing universal CPU, memory, storage, concurrency, or timeout values before measuring the sample and verifying the host mechanisms.
- Changing remote Streamable HTTP or in-process built-in MCP execution.

## Anti-goals

- Do not fall back to an unsandboxed child when Bubblewrap, resource controls, a required runtime mount, or a profile-specific probe fails.
- Do not let a process with browser/network access also serve a lower-privilege tool profile.
- Do not inherit the HostPilot environment wholesale or expose unrelated model, RAG, or MCP credentials to the child.
- Do not write secret values, full tool arguments, browser page contents, or screenshots into configuration, logs, trace, or audit records.
- Do not imply that a network-enabled profile can only reach a particular website unless that restriction is enforced and tested at the OS/network boundary.
- Do not make profile resource values immutable code constants when they can be safely exposed as bounded Harness settings.

## Approaches considered

1. **One generic profile per STDIO server.** This has the smallest implementation footprint, but grants every discovered tool the union of that server's permissions. It conflicts with ADR-0030's per-tool capability model and is too broad for the sample, where screenshot capture needs a browser runtime and search does not.
2. **A new process for every tool call.** This gives each call a fresh process, but discards useful server state, increases startup cost, complicates MCP initialization and cancellation, and does not itself provide an OS boundary.
3. **HostPilot-managed per-tool capability profiles with isolated per-profile process pools.** HostPilot maps stable tool IDs to trusted profiles in code for the initial sample; bounded resource values are user-adjustable in Harness settings. The MCP client starts or reuses an isolated server instance for that profile, and different profiles never share an instance. This follows ADR-0030 and is the selected approach.

## Architecture and boundaries

- Code owns the trusted tool-ID-to-profile mapping and the profile's filesystem, network, credential, and isolation policy. Harness configuration stores only bounded, non-secret resource tunables for those known profiles: supported CPU/memory/PID/storage controls, startup and call timeouts, concurrency, and pool size. Values must be supported by measured Linux mechanisms; the UI cannot grant a new filesystem mount, network capability, secret, or profile.
- The sample uses separate `web-screenshot-search` and `web-screenshot-capture` profiles. Search needs the pinned Node package and public egress; capture additionally needs a Linux browser runtime and browser subprocesses. Keeping them separate avoids granting browser runtime/process access to search. Measurements set each profile's resource defaults but do not merge their capability boundary.
- Saving changed resource values validates them against profile-defined ranges and available host controls. The affected pool drains safely and is rebuilt with the new settings; in-flight calls retain their original process lease until completion or bounded cancellation. A failed rebuild leaves the profile unavailable rather than restoring an unsandboxed process.
- The MCP connection layer continues to own protocol sessions and tool discovery. A profile-aware process manager owns process creation, reuse, health, cancellation, and cleanup. The Tool Registry and Policy Engine continue to authorize stable tool IDs before transport dispatch.
- Discovery must not make tools callable until their profile assignment and sandbox readiness are validated. A server process may expose several tools, but a profile instance can dispatch only the tool IDs assigned to that profile.
- Linux Bubblewrap provides namespace and mount boundaries; resource controls such as `prlimit` or cgroups must be selected only for dimensions they can actually enforce. The screenshot profile allows arbitrary public Internet destinations because accepting arbitrary public URLs is part of its intended behavior. It must deny loopback, private, link-local, multicast, and cloud metadata destinations, including after DNS resolution and redirects, using an enforcement mechanism that covers browser subrequests. If this cannot be enforced in the target environment, screenshot execution remains unavailable. The existing script sandbox is not reused as-is: it assumes no network, no host workspace access, and one-shot source execution.
- Process-pool acquisition is bounded by profile concurrency. A failed, timed-out, or cancelled start/call must terminate and reap its process tree within a bounded cleanup period. A dirty or unhealthy session is removed from the pool rather than reused.
- Package/runtime preparation is a first-class boundary. The current `npx -y @jiyae/web-screenshot-mcp` can fetch and execute a package. The implementation must determine a reproducible, isolated provisioning path for the package and Edge runtime before enabling this sample under the pool; it must not bootstrap by running the package unsandboxed.
- Resource limits remain unset until sample measurements and host capability probes support concrete values. If a required dimension cannot be enforced, the profile is unavailable and the UI/API must report that state without falling back.

## Sample evaluation

Before selecting limits or marking the profile usable, record separately for `search_web` and `capture_screenshot`:

- exact package/runtime versions and provisioning source;
- cold and warm startup duration, idle CPU/RSS, peak CPU/RSS, process-tree/PID count, and temporary-storage use;
- filesystem reads/writes and required runtime/browser mounts, with no user browser profile mounted;
- network destinations and whether the requested URL can cause additional navigation or subprocess/network access;
- sequential and concurrent call behavior, timeout and cancellation behavior, child-process termination, and clean shutdown;
- sandbox probe and denial results for host filesystem, unrelated credentials/environment, and disallowed network/filesystem paths.

Record measurement method, host/kernel/runtime versions, and limitations. Do not include page contents, screenshots, secrets, or full user arguments in the report. Any destination allowlist or resource value must be justified by observed behavior and tested enforcement, not inferred from package documentation.

## Requirements and verification

- A profile cannot start when the host is unsupported, the sandbox probe fails, a required dependency is absent, or a requested control cannot be enforced.
- Two profiles for the same logical server use distinct process instances. A tool call is dispatched only to an instance whose profile explicitly includes its stable tool ID.
- Pool concurrency, queue timeout, cancellation, process-tree cleanup, provider replacement, and application shutdown have deterministic tests.
- Child environment contains only the explicit runtime allowlist and profile-scoped secrets; unrelated HostPilot secrets never reach the process.
- Discovery and runtime status expose profile ID, readiness, and safe error codes, never secrets, raw environment, page content, or command output containing sensitive material.
- Existing local and remote MCP behavior remains covered by regression tests; local STDIO remains fail-closed when isolation is unavailable.
- System-level tests prove namespace, mount, network, process-tree, and resource behavior. Unit tests alone are not evidence of OS isolation.

## Open implementation decisions

- Which package provisioning mechanism can pin `@jiyae/web-screenshot-mcp` and its transitive dependencies while executing install scripts only inside a controlled boundary. The cached sample currently searches only for Windows Edge paths; capture remains unavailable until a Linux-compatible browser and an explicitly reviewed adapter path are available.
- How to provide the required Microsoft Edge binary/runtime to the isolated process without exposing the user's browser profile or allowing unrestricted host filesystem access.
- Which egress policy is actually enforceable and useful for arbitrary screenshot URLs, including redirects and browser subrequests.
- Which measured resource values and controls are supported for each of the two fixed profiles; resource values remain independently adjustable. Until the required controls and a sample baseline are verified on a host, keep both profiles unavailable and leave resource values unset.
- Which resource controls are available in the target Linux deployment (namespaces, `prlimit`, cgroups, filesystem quotas) and the values justified by measurements.

These decisions must be resolved in the implementation plan or by evidence from the sample before the corresponding profile is enabled. Unknown requirements remain unavailable rather than being granted broad host access.
