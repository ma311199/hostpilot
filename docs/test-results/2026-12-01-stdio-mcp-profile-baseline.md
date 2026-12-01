# Linux STDIO MCP profile baseline — 2026-12-01

## Result and scope

**Both `web-screenshot-search` and `web-screenshot-capture` remain unavailable. No sample package was installed or started, neither MCP tool was invoked, and no product code or live configuration changed.** The harmless sandbox/network feasibility checks passed, but this host provides no demonstrated profile-wide CPU, memory, or PID controls; capture additionally lacks a Linux Edge runtime and the cached package discovers only Windows executables. These are fail-closed prerequisites, not grounds for guessing resource defaults.

This implements Task 1's permitted unavailable outcome from the approved Linux STDIO capability-profile design. Architecture remains: trusted tool-to-profile mapping → isolated profile process pool → Bubblewrap runtime → public-destination broker. Provisioning, package startup, and browser execution must all stay inside that boundary. This task contributes evidence only; it grants no runtime capability.

Observation date: 2026-12-01, approximately 15:55 UTC. Worktree: `/home/mameng/.codex/worktrees/4ae3/hostpilot`. The source checkout's unrelated changes were not used or modified. Existing untracked design/plan documents were left untouched.

## Host and runtime inventory

Read-only commands used: Python `platform`, `/proc/version`, selected `/proc` and cgroup files, executable discovery, tool `--version`, `bwrap --help`, and `node --help`. No environment values were printed. No Windows executable was run.

| Item | Observed evidence | Meaning |
| --- | --- | --- |
| OS/architecture | Linux x86_64, kernel `6.6.87.2-microsoft-standard-WSL2`; kernel build `#1 SMP PREEMPT_DYNAMIC Thu Jun 5 18:30:46 UTC 2025` | WSL2 Linux host; Windows interoperability is outside the intended sandbox |
| User | Effective UID 1000; `CapEff=0000000000000000`; `NoNewPrivs=1`; `Seccomp=2` | No effective host capabilities; existing execution restrictions remain in force |
| Bubblewrap | `/usr/bin/bwrap`, `0.6.1` | `--unshare-all` harmless launch succeeded |
| User namespaces | `/proc/sys/user/max_user_namespaces=2147483647`; `kernel/unprivileged_userns_clone` absent | Actual successful Bubblewrap probe is stronger evidence than the absent optional sysctl |
| Resource tool | `/usr/bin/prlimit`, util-linux `2.37.2` | Narrow per-process controls tested below |
| cgroup v2 | Controllers: `cpuset cpu io memory hugetlb pids rdma`; self cgroup `0::/` | Controller presence does not establish delegation |
| cgroup mount | `/sys/fs/cgroup`, `cgroup2 ro,nosuid,nodev,noexec,relatime,nsdelegate`; directory not writable | No usable delegated cgroup demonstrated in this execution environment |
| User service scope | `systemd-run --user --scope --quiet -p MemoryMax=67108864 -p TasksMax=16 -p CPUQuota=50% /usr/bin/true` exited 1: `Failed to connect to bus: No such file or directory` | No alternate user-scope resource enforcement path demonstrated |
| Other host tools | `unshare` util-linux `2.37.2`; iproute2 `5.15.0`; systemd `249` | Presence only, not a claim of privileged network setup |
| Node | `/home/mameng/.nvm/versions/node/v24.15.0/bin/node`, `v24.15.0` | Cached sample declares Node `>=18` |
| npm | Same Node installation, `12.2.1` | Version inventory only; npm installation scripts were not executed |
| Probe interpreter | System Python `3.10.12` | Harmless measurement helper; not HostPilot's product Python requirement |
| Linux browsers | No `microsoft-edge`, `microsoft-edge-stable`, `msedge`, Chromium, or Chrome on PATH; `/opt/microsoft/msedge/msedge` absent | No Linux browser artifact/version can be pinned by this baseline |
| Windows Edge | `/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe` exists; adjacent version directories `158.0.4370.33`, `158.0.4370.45` | Directory inventory only, not executable version validation; never mounted in the sandbox or launched |

Node binary SHA-256: `d1de76d8edf2fededf6f8b30d244e2c0529ac607923a018283b77e9c74bd932c`.

## Package provenance and provisioning inputs

The approved design identifies the configured sample as the unpinned command `npx -y @jiyae/web-screenshot-mcp`. This command was **not run**. The following evidence comes from read-only inspection of the existing npm cache, not from refreshing the live MCP connection or running discovery.

| Input | Pinned inventory |
| --- | --- |
| Cached package | `@jiyae/web-screenshot-mcp@1.0.0` |
| Package source | `https://registry.npmjs.org/@jiyae/web-screenshot-mcp/-/web-screenshot-mcp-1.0.0.tgz` |
| npm integrity | `sha512-/xyVB978Egj6RumcqtmiaVvMl0CJFkfsUCKGXkUGWfKpudLFzy+kVXE98k6YWPclTxuFW7ggKCb/suJ67VDM/g==` |
| Cached tarball | 5,160 bytes; integrity verified from npm `_cacache/content-v2` |
| Installed cache root | `/home/mameng/.npm/_npx/a5dc5f2724c587d5` |
| Lock | `package-lock.json`, lockfileVersion 3; 97 entries including root, 96 entries with integrity |
| Locked SDK | `@modelcontextprotocol/sdk@1.32.2`; package manifest permits `^1.0.0` |
| Offline inputs | All 96 integrity-bearing tarballs found and verified with their recorded digest; none missing |
| Lifecycle inventory | No lock entry marked `hasInstallScript`; sample manifest contains only `start: node server.js` |
| Entrypoint | `node_modules/@jiyae/web-screenshot-mcp/server.js`; package bin `web-screenshot-mcp` |

SHA-256 evidence:

| File relative to cache root | SHA-256 |
| --- | --- |
| `package-lock.json` | `6a29d02ea55e63e1c6b026eb3a55d331a55225bd4c75a296ed90d77c9a7f7a03` |
| `node_modules/@jiyae/web-screenshot-mcp/package.json` | `a1c646db9293811fd21e8d6ac6006a3281ada3b796f270849060d7903a46f2c1` |
| `node_modules/@jiyae/web-screenshot-mcp/server.js` | `3d5ba5c5f260b5c6e1d00a84b56d57c1d50c2d0e5ccbc96464277ae2268897a7` |

The tarball's `package/server.js` exactly matches the installed cached server file. Cache presence is a provisioning input, not an isolated installation or trust attestation. No claim is made that the entire installed dependency tree was compared to every tarball.

Reproducible provisioning should import a dedicated copy of this exact lock and the verified content-addressed tarballs into a disposable sandbox, run any npm preparation there with an empty explicit environment and no host npm configuration, then export a hash-verified immutable package artifact. Use `npm ci --offline --ignore-scripts` inside that boundary as the initial candidate; lifecycle execution, if later required, also stays isolated. Verify npm/runtime compatibility and the complete installed manifest before publishing the artifact. Do not mount the user's complete npm cache/configuration or use unpinned `npx -y` during product startup. No preparation command was executed in this task because required resource prerequisites remain unavailable.

The browser artifact, Linux version, checksum, dependency manifest, and provisioning source are **unset**. Windows Edge directories are not substitute provisioning inputs. A supported Linux browser artifact and an explicitly reviewed Linux-compatible sample/adapter are required before capture can be measured. Do not silently rename or bridge Windows `msedge.exe` into the sandbox.

## Static sample evidence and profile differences

Read-only inspection of cached `server.js` (8,086 bytes) establishes the following requirements, not measured behavior:

- `bingSearch()` uses Node global `fetch` against `https://cn.bing.com/search` with `AbortSignal.timeout(15000)`; search does not call the browser helper. The 15-second value is a source-level operation timeout, not an accepted profile timeout.
- `EDGE_CANDIDATES` contains only `C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe` and `C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe`. `findEdge()` checks them with `fs.existsSync`, then searches PATH for **`msedge.exe`**, and throws if absent. It does not discover a Linux `microsoft-edge` binary.
- `capture()` creates `screenshots` beside `server.js` before looking up Edge. Its screenshot output and optional saved file are written there. A future immutable package mount therefore needs a separate bounded writable screenshot directory; making the whole package tree writable is unnecessary.
- The browser command includes `--headless=new`, `--disable-gpu`, `--no-sandbox`, screenshot/window-size/virtual-time arguments, and the URL; its subprocess timeout is 60 seconds. There is no proxy flag in this source. Bubblewrap must remain the OS boundary; the source's `--no-sandbox` is not proof of browser isolation.
- Installed Node `--help` advertises `--use-env-proxy`. That suggests a possible search integration path via a sandbox-local proxy relay, but neither Node fetch proxy behavior nor browser subrequests/redirects were exercised here. A Unix socket broker alone is not a drop-in Node/browser proxy.

**Search recommendation:** keep `web-screenshot_search_web → web-screenshot-search` unavailable on this host. Search can eventually be measured without Edge once aggregate resource controls, isolated provisioning, and Node-to-broker integration pass their own tests. Useful independent measurements would then include cold/warm MCP initialization, fetch destination/redirect behavior, RSS/CPU/PID/storage peaks, sequential/concurrent calls, timeout, cancellation, and reaping. Browser absence alone does not prevent those future search-only measurements.

**Capture recommendation:** keep `web-screenshot_capture_screenshot → web-screenshot-capture` unavailable. It has every search prerequisite plus the missing Linux browser artifact, Windows-only lookup compatibility, writable screenshot mount, and browser proxy/subrequest isolation. Do not use Windows interoperability or a host browser profile to fill those gaps.

## Disposable boundary probe

Only trusted system Python and Bubblewrap were run. Temporary artifacts were created under `/tmp/hostpilot-stdio-profile-probe/`; no sample or browser launch code was added to the repository.

The launcher deliberately admitted only a harmless system-Python client. Because required controls/browser prerequisites failed, no package-install, server-start, or Edge branch was enabled. This is a partial feasibility probe, not a completed provisioning launcher.

The sandbox used `--die-with-parent --unshare-all --new-session --cap-drop ALL --clearenv`, read-only `/usr`, `/lib`, `/lib64` and `/etc/ssl/certs`, fresh `/proc` and `/dev`, tmpfs `/tmp`, a new `/home/probe`, one read-only client script, and one Unix socket. Its working directory was `/`; explicit runtime environment names were `HOME`, `PATH`, `LANG`, with Bubblewrap-generated `PWD` and Python-generated `LC_CTYPE`. No inherited credentials, user workspace, npm cache, host resolver configuration, Windows mounts, or browser profile were exposed. These broad system runtime mounts are acceptable for this harmless spike only; they do not establish a minimal product runtime allowlist.

The trusted host-side broker accepted bounded HTTP CONNECT headers over the Unix socket, allowed only TCP 443, resolved the target itself, rejected an answer set containing any nonpublic address, pinned connection establishment to the validated sockaddr, and rechecked the connected peer. Address checks included IPv4-mapped IPv6, multicast, reserved and unspecified ranges. The sandbox had a separate network namespace with no routed interfaces; its only successful external path was the broker socket. The helper issued a TLS-verified `HEAD` request and retained only the status line; no page body, screenshot, secret, or tool-result content was captured.

Final run: **33/33 checks passed**, sandbox exit 0, stderr empty, elapsed 1.336 seconds. This duration measures the harmless boundary suite, **not** MCP startup.

| Check | Observed result |
| --- | --- |
| Public HTTPS | `example.com:443` via broker; TLS 1.3; `HTTP/1.1 200 OK`; observed validated peer `2606:4700:10::6814:179a` |
| 18 proxy denials | Every target returned `HTTP/1.1 403 Forbidden` |
| 6 direct-connection denials | External/private IPv4 and public IPv6 failed `ENETUNREACH` (101); loopback IPv4/IPv6 target ports failed `ECONNREFUSED` (111) |
| 5 hidden host paths | Workspace, npm cache, `/mnt/c`, `/etc/passwd`, `/etc/resolv.conf` absent |
| Read-only runtime | Writing under `/usr` failed `EROFS` (30) |
| PID namespace | Namespace differed from host; client PID 2, parent PID 1, PID 1 was Bubblewrap's reaper |
| Environment | Only the five expected names present; `PWD` validated against sandbox root without printing values |

Denied proxy authorities were `127.0.0.1:443`, `localhost:443`, `10.0.0.1:443`, `172.16.0.1:443`, `192.168.0.1:443`, `169.254.1.1:443`, `169.254.169.254:443`, `224.0.0.1:443`, `0.0.0.0:443`, `100.64.0.1:443`, `198.18.0.1:443`, numeric loopback `2130706433:443`, `[::1]:443`, `[fc00::1]:443`, `[fe80::1]:443`, `[ff02::1]:443`, `[::ffff:127.0.0.1]:443`, and `[fd00:ec2::254]:443`.

Direct attempts were `1.1.1.1:443`, `127.0.0.1:443`, `10.0.0.1:443`, `169.254.169.254:80`, `[2606:4700:4700::1111]:443`, and `[::1]:443`. Sandbox-local sockets are not universally forbidden; loopback target refusal and the isolated namespace must not be described as a firewall denying every local socket.

The first run passed the network/mount checks but failed two helper assumptions: it expected PID 1 for the client and omitted Bubblewrap's generated `PWD` from the allowlist. A separate harmless reproduction showed client PID 2, parent/reaper PID 1, a different PID namespace, and controlled root `PWD`. The client assertions were corrected to check these actual isolation properties, and the complete suite then passed. Neither sample tool was invoked after either run.

Limitations: this CONNECT-only prototype did not test HTTP port 80, adversarial parser inputs, DNS rebinding/mixed-answer injection, redirected browser navigation, browser subresources, UDP/QUIC, Node proxy compatibility, or a local TCP-to-Unix relay. Private hostname resolution was tested with `localhost`; no controlled rebinding authority was provisioned. Each new connection is revalidated in the prototype, but that implementation observation is not end-to-end redirect/browser proof. Do not promote the prototype to production or mark either profile ready based on these checks.

For repeatability, rebuild a disposable helper with the launcher and broker policy above; run the explicit targets and verify 18 denials, 6 direct failures, namespace/mount/environment checks, and a public TLS-verified HEAD request before considering any package work. Temporary implementation fingerprints, recorded before deletion:

| Artifact | SHA-256 |
| --- | --- |
| `broker.py` | `e74f3ccab0a63e4454320ae99ad3239af4fdca0d0edcd2e431072aadb060d941` |
| `client.py` | `ae31b8351c8b4f983cb186e8de6ed28c6e3feca31142810d60a43a9f60a18559` |
| `run.py` | `a38db6530d90ada5ee1bf04b685b4c6c3078dea35351053cb764171af4202e8a` |

## Resource-control probes and accepted profile values

Separate harmless Python processes ran inside the same namespace/mount boundary through `/usr/bin/prlimit`. A five-second outer watchdog bounded each test.

| Probe | Observation | Accepted meaning |
| --- | --- | --- |
| `--as=104857600:104857600`; allocate 134,217,728 bytes | `MemoryError`, exit 0; 0.012 seconds | Per-process virtual-address-space ceiling only; not aggregate RSS/memory |
| `--nofile=32:32`; open `/dev/null` repeatedly | `EMFILE` (24) after 29 extra descriptors, exit 0; 0.012 seconds | Per-process file-descriptor ceiling |
| `--fsize=1024:1024`; write 2,048 bytes | `EFBIG` (27), resulting file 1,024 bytes, exit 0; 0.013 seconds | Single-file size only; not directory/storage quota |
| `--cpu=1:1`; CPU-only loop | Bubblewrap exit 137; 1.005 seconds elapsed | Hard per-process CPU-time exhaustion observed; not CPU percentage or process-tree quota |

These deliberately small test values are **probe inputs, not sample defaults, safe production ranges, or evidence that Node/Edge can start under them**. `RLIMIT_NPROC` was not accepted as a profile PID limit: it is user-scoped and no per-profile process-tree enforcement was demonstrated. Bubblewrap PID namespaces and a reaper isolate visibility/lifetime but do not impose a process-count ceiling. Bubblewrap `0.6.1` exposes tmpfs mounts without a verified size-setting path in this probe; per-file `RLIMIT_FSIZE` cannot substitute for a total temporary-storage limit.

| Requested profile dimension | Enforced profile mechanism on this host | Default/range for both profiles |
| --- | --- | --- |
| `cpu_quota_percent` | Unavailable: no writable/delegated cgroup or working user scope; RLIMIT_CPU has different semantics | Unset; reject enablement |
| `memory_limit_bytes` | Unavailable as aggregate process-tree memory; RLIMIT_AS is per-process virtual memory | Unset; reject enablement |
| `process_limit` | Unavailable as per-profile process count | Unset; reject enablement |
| Total temporary storage | No proven hard byte/inode quota | Omit field until proven; do not claim a hard limit |
| `startup_timeout_seconds` | HostPilot/profile watchdog and bounded cleanup not measured in this task | Unset; no sample-derived range |
| `tool_timeout_seconds` | Source-level timeout constants are insufficient evidence | Unset; no sample-derived range |
| `max_concurrent_calls` | MCP/sample concurrency not exercised | Unset; profile disabled |
| `pool_size` | Profile pool not implemented/measured by this spike | Unset; profile disabled |

There are no accepted bounded profile defaults from this baseline. Do not expose speculative CPU/memory/PID numbers as supported settings or silently replace an unavailable control with a weaker semantic equivalent.

## Tool-measurement coverage and next gate

| Required sample evidence | `search_web` | `capture_screenshot` |
| --- | --- | --- |
| Package provenance | Cached version/lock/tarball verified read-only | Same package evidence |
| Browser/runtime | Node inventory only; no browser required by static search path | Linux browser unavailable; cached lookup is Windows-only |
| Cold/warm startup, idle/peak RSS/CPU | Not measured: no package/server execution | Not measured |
| Descendant PIDs, filesystem access, temporary-storage usage | Not measured for sample; static source requirements only | Not measured; static screenshot-directory requirement only |
| Actual network destinations and redirects/subrequests | Static Bing origin only; sample not called | Not measured |
| Sequential/concurrent behavior | Not measured | Not measured |
| Timeout, cancellation, shutdown/reaping | Not measured for sample/pool | Not measured |
| Host isolation feasibility | Harmless 33-check suite passed, with limitations above | Same partial result; no browser proof |

The missing measurements are intentional coverage gaps caused by failed prerequisites, not zero resource use or passing sample tests. No unit/integration test suite was required or run because no product/test code changed; this report records actual system-level harmless probes. No screenshot or page content exists to preserve.

Next gate: provide delegated cgroup v2 CPU/memory/PID enforcement (or another independently proven process-tree mechanism), validate profile-specific isolated provisioning from the pinned inputs, and prove Node-to-broker behavior before measuring search. Capture additionally needs a pinned compatible Linux Edge runtime and browser-specific egress/redirect/subrequest/cleanup proof. Re-run this baseline on that host and derive independent resource ranges only from actual sample measurements. Until then, discovery/readiness and later Harness work must surface unavailable status and must never fall back to an unsandboxed child.

The disposable probe directory was removed after the evidence was recorded. Only this baseline report is intended for the Task 1 commit; the task handoff receives a matching report copy outside version control. Production code, dependency declarations, live settings, and package/browser caches were unchanged.
