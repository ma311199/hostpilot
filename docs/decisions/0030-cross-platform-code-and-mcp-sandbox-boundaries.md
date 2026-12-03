# ADR-0030：Linux 工具能力沙箱与 MCP 子进程边界

- 状态：已采纳
- 日期：2026-11-10（2026-12-02 修订）
- 相关：[ADR-0016](0016-local-stdio-mcp-servers.md)、[Windows 代码与 STDIO MCP 沙箱评估](../evaluations/2026-11-09-windows-and-stdio-sandbox.md)

## 背景

Linux 代码执行工具依赖 bubblewrap、prlimit 和可用的 Linux 命名空间。当前产品阶段只开发适用于 Linux 的 Agent；Linux Agent 完成后，再独立开发 Windows Agent。STDIO MCP Server 以本地命令启动，不同工具可能需要不同的文件、网络和运行时权限，不能直接套用代码沙箱的零网络、零宿主工作区策略。

## 决定

- 当前 Agent 与 OS 沙箱后端仅支持 Linux。工具目录必须确认 bubblewrap、prlimit、对应运行时和 Linux 命名空间隔离探针成功；不满足条件时拒绝执行，不回退到宿主运行时。
- 不为一个逻辑 STDIO MCP Server 设定覆盖所有工具的单一沙箱 profile。MCP Client 根据 HostPilot 为目标工具配置的能力 profile，从该 Server 的隔离进程池选择或启动受对应 Linux 沙箱约束的实例；不同 profile 的实例不得共享进程。并行调用可由各自符合 profile 的实例承载。
- 进程池使用标准 MCP STDIO 协议，不要求第三方 Server 实现 HostPilot 专用 Supervisor、Gateway 或 Worker 协议。受信任宿主集成须先提供所需的独立、不可变、校验过的 Node/包/浏览器制品及可落实的资源控制，再由 Bubblewrap 为不同 profile 启动独立实例。示例运行路径不执行未固定版本的 `npx -y`，不在宿主安装包。
- 工具能力由 HostPilot 的受信任配置确定，不直接采信 Server 自报信息或工具描述。Tool Registry / Policy Engine 在调用前授权稳定 tool ID，并据能力 profile 选择文件挂载、网络、凭证和资源限制；Server 进程的 OS 权限是其 profile 中工具能力的上限。
- Profile 是操作系统进程边界。同一 profile 下的多个工具共享该 profile 的 OS 权限上限；Tool Registry 仍限制实例可被调用的工具 ID。Profile 应按最小权限分组，避免把能力差异显著的工具放入同一组。
- profile 必须显式声明可读/写路径及工作区挂载方式、网络策略、凭证注入、CPU 配额、内存/Swap 上限、PID 上限、磁盘/临时存储上限、并发/池大小、启动与调用时限，以及取消、回收和故障清理策略。磁盘限制要说明是受限挂载、限额文件系统还是临时文件系统容量；未有操作系统机制支撑时不能声称有硬磁盘配额。不得把同一进程复用于权限不同的 profile；profile 无法落实或沙箱探针失败时 fail closed。
- profile 的资源数值不在本 ADR 中预设统一值。实现前按第三方 Server 的启动/峰值资源基线分级，验证 Linux cgroup/prlimit/namespace/文件系统能力，并记录各 profile 的 CPU、内存、PID、存储和并发预算；不能可靠施加的维度必须标为未支持并拒绝依赖该限制的 profile。
- STDIO Server 执行的是进程级 OS 权限。工具级能力路由只能在调用前限制 HostPilot 允许调用的工具；实际 OS 限制由承载调用的 Server 实例 profile 提供。因此，同一实例暴露的工具都处于该 profile 的 OS 能力上限内，不能声称获得独立于进程的内核隔离。
- Windows Agent 与原生 Windows 沙箱不属于当前阶段；Linux Agent 完成后再独立立项，届时重新评估平台后端，不将 Linux 的隔离保证外推到 Windows。

## 影响

- 当前支持范围为 Linux；其他平台不得展示可用的 Linux 沙箱执行能力，执行路径保持 fail closed。
- STDIO 配置和工具目录展示实际选中的能力 profile、沙箱状态及其边界；profile 未启用或不可用时不得暗中退回未隔离执行。
- MCP 进程池与沙箱实现必须提供系统级测试，覆盖 profile 分流、并发实例、文件、网络、进程树、资源上限、凭证隔离、超时取消、进程回收和失败关闭行为。

## 当前实现与证据（2026-12-02）

- 已实现 Unix socket 出口 broker：只允许端口 80/443，每次解析拒绝含非公网地址的完整结果集，按已校验数字地址连接并复核 peer。Bubblewrap 内的 Node relay 与受限浏览器启动包装器接入该 broker；确定性 TLS/重定向测试及无害 Node 协议夹具已验证相关路径。浏览器包装器测试未启动真实 Edge，不能替代浏览器子请求验证。
- 已实现独立 profile 进程池、独占租约、generation 切换、超时/取消清理及未确认回收的容量隔离。固定映射为 `web-screenshot_search_web → web-screenshot-search`、`web-screenshot_capture_screenshot → web-screenshot-capture`。Provider 完成两个 profile 的发现后才原子注册；任一不可用则整个示例连接不可用。其他 STDIO Server 保持 ADR-0016 的通用非沙箱路径。
- Harness 已提供两个固定 profile 的资源配置契约、持久化和运行时 generation 更新；API 仅从宿主受信任测量提供可编辑范围。用户不能上传能力、挂载、网络、凭证、制品或支持状态来启用 profile。可用性仍由工厂/控制器实时前提决定。
- **当前 WSL2 主机两个示例 profile 均 unavailable，资源值均 unset。** 未提供聚合 CPU/内存/PID 控制或总临时存储硬限额的实现与证明；`prlimit` 单进程 CPU 时间/地址空间/文件大小限制不能替代这些控制。没有已隔离安装并验证的示例包，没有 Linux Edge，缓存包只发现 Windows Edge，公共 broker TLS 路径不稳定。生产工厂没有默认聚合控制器，配置页面不提供猜测的资源默认值或启用开关。
- 本轮没有安装、启动或调用真实示例，没有启动浏览器。系统报告区分确定性 broker/进程/池/Provider/Harness 验证、真实 Bubblewrap 无害夹具与未执行的真实示例验收，并记录拒绝两个稳定工具 ID 且零子进程启动的集成断言。详见[基线](../test-results/2026-12-01-stdio-mcp-profile-baseline.md)和[最终系统证据](../test-results/2026-12-01-linux-stdio-mcp-profile-pool.md)。

## 复核条件

Linux 工具能力 profile（含 CPU、内存、PID、文件存储和网络等限制）、进程池生命周期及 MCP Server 状态兼容行为经实现和系统级验收后复核。数值预算须在第三方 Server 基准测试后确定。Linux Agent 完成后，单独立项并评估 Windows Agent 和原生 Windows 沙箱。
