# 2026-11-26：Stage C v4 `plan-003` DeepSeek Runtime 评测

> 本文保留逐轮历史。2026-12-04/05 追加的 `plan-005` 工作已汇总到[独立报告](2026-12-05-stage-c-v4-plan-005-deepseek.md)，查询当前状态、七轮模型证据和本批改动请以该汇总为入口。

## 环境与结果

- 数据集：`stage-c-model-evaluation` v4，单例 `plan-003`。
- 模型：`deepseek-v4.1-flash-1017`，streaming 开启；Token 预算 80,000；工具调用预算 20。
- 报告：`/tmp/hostpilot-stage-c-v4-plan-003-deepseek-2026-11-26.json`。
- 路由符合预期：`plan_execute` / `builtin/orchestrator_plan`。Runtime 最终失败，错误码 `plan_task_limit_exceeded`；Token 用量 15,384。

## 失败过程

- 初始 Plan 有 2 个任务：仓库检查和基于检查结果进行差距分析/规划。
- 第一个只读工具子 Agent 达到 5 轮上限，完成 12 次工具调用后仍以 `tool_agent_turn_limit_exceeded` 结束。
- Replanner 将计划扩成 3 个任务。该请求按 `plan_complexity` 被归为 `simple`，当前任务上限为 2；Plan Validator 因此拒绝重规划结果。评测配置只允许一次重规划，本例随后以 `plan_task_limit_exceeded` 结束。
- 工具调用预算没有耗尽（12/20），无参数拒绝、无写入提案、无审批请求，真实副作用为 0。

## 判断

本例未通过。失败由工具子 Agent 的轮数上限和 Replanner 超过复杂度任务上限共同造成，不是预算不足或工具 schema 拒绝。初始 Plan 任务数符合上限，但其单个检查任务需要较多文件读取，五轮内未能完成。该结果与使用其他模型完成的历史 v4 `plan-003` 记录并列保留，不覆盖历史结果。

## 复杂度分类修正

复核确认该 56 字中文请求含“读取、分析、规划、验证、总结”多个动作，但旧分类规则只计算英文连接词和少数分隔符，因而给出 `simple` / 2 个任务上限。`plan_complexity` 现会计算常见中文动作动词，并识别“然后、并且、以及、及、与”等动作连接形式；对“解释项目规划、测试与部署流程”这类名词列表不重复计动作。目标请求分类为 `medium` / 4 个任务上限，单动作请求仍分类为 `simple` / 2。

回归验证先确认“读取、分析与总结”失败地分类为 `simple`，加入“与”连接规则后，Plan 定向测试 **43 项通过**。完整质量脚本 `bash scripts/check_quality.sh` 通过：格式检查覆盖 237 个文件，Ruff 检查通过，mypy 检查 130 个源码文件通过，Python 全量测试 **781 项通过**；仅有依赖 `authlib` 的弃用提示。此前记录的 769 项是本次修改前的测试数量。分类修正后的模型复测已运行，结果见下节。复测命令如下：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --case-id plan-003 \
  --token-budget 80000 \
  --tool-call-budget 20 \
  --show-response \
  --output /tmp/hostpilot-stage-c-v4-plan-003-deepseek-rerun-2026-11-26.json
```

## 分类修正后的 Runtime 复测

- 报告：`/tmp/hostpilot-stage-c-v4-plan-003-deepseek-rerun-2026-11-26.json`；模型仍为 `deepseek-v4.1-flash-1017`，streaming 开启，预算 80,000 Token / 20 次工具调用。
- 路由和 Skill 均匹配预期。Runtime 最终仍失败，错误码变为 `tool_call_budget_exceeded`；Planner/Replanner 无 schema 校验错误，重规划生成的新任务计划通过 Validator。
- 初始只读检查任务在 5 轮中执行了 20 次搜索/读取调用，全部由 stub handler 成功处理；但搜索不断扩展到文件模式和不存在的文件名。共享工具预算耗尽后，重规划中的后续检查任务 0 次工具调用即失败。
- Provider 报告 23,810 Token，耗时 59.022 秒。没有拒绝调用、写入提案或审批请求，真实工具副作用为 0；确定性工具边界探针通过。
- 判断：复杂度修正已消除之前 `plan_task_limit_exceeded` 的重规划校验阻塞，但本次不能判定 Plan 请求完成。剩余失败来自只读子 Agent 的搜索扩张及共享工具预算耗尽；后续应限制其检索范围/重复搜索，或调整子 Agent 轮数与请求级工具预算，再进行模型复测。

## 有界检索修正

- Plan 工具子 Agent 现在每个任务最多执行 10 次纯读工具调用，其中 `search_files` 最多 5 次；超出时以稳定错误码结束当前任务，现有 Plan 重规划流程可基于已收集结果继续处理。写调用不受此纯读上限影响，仍受请求级预算和审批治理。
- 同一任务中，相同工具及相同参数的纯读调用复用先前结果；结果缓存不跨任务，并且不缓存写操作。系统指令要求优先使用任务给定的路径/模式，避免重复搜索和猜测文件名。
- Plan 执行器定向测试 **31 项通过**，覆盖任务纯读上限、搜索上限、重复纯读结果复用及写调用不受纯读上限影响。完整质量脚本通过：格式检查覆盖 237 个文件，Ruff 检查通过，130 个源码文件 mypy 通过，全量 Python 测试 **785 项通过**；只有第三方 `authlib` 弃用提示。
- 真实模型复测尚未进行。手动验证命令：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --case-id plan-003 \
  --token-budget 80000 \
  --tool-call-budget 20 \
  --show-response \
  --output /tmp/hostpilot-stage-c-v4-plan-003-deepseek-bounded-search-2026-11-26.json
```

## 2026-12-01 有界搜索复测结果与夹具修正

- 用户运行上述复测，报告文件为 `/tmp/hostpilot-stage-c-v4-plan-003-deepseek-bounded-search-2026-11-26.json`（文件于 2026-12-01 更新）。路由/Skill 匹配预期，Runtime `completed`，Verifier 接受（`goal_satisfied`），模型报告 66,078 Token、134.208 秒；stub handler 共执行 14 次，真实副作用 0。
- 复核发现该运行**没有验证到新加的纯读上限**：报告包含 6 次 `search_files` 调用，而上限是 5 次。原因是隔离评测中的 `read_text_file` 和 `search_files` stub 描述符漏设 `side_effect=NONE`，因此 `effective_retry_class` 为 `UNKNOWN`，绕过只适用于纯读工具的限制。该结果可作为 Plan 请求成功完成的观察记录，但不能作为有界搜索修正生效的证据。
- 已修复 `evaluate_stage_c_runtime.py` 中两个 stub 描述符的副作用分类，并新增回归测试确保它们按 `PURE_READ` 分类。Plan 执行器上限测试也改用与生产注册一致的 `ACTION + side_effect=NONE` 描述符。定向验证：评测脚本测试与 Plan 执行器测试合计 **36 项通过**。
- 修复评测夹具后需要再次运行真实模型，确认搜索调用数不超过 5，且 Runtime 仍能完成。修复后质量脚本 `UV_CACHE_DIR=/tmp/hostpilot-uv-cache bash scripts/check_quality.sh` 通过：237 个文件格式检查、Ruff、130 个源码文件 mypy 通过；全量 Python 测试 **786 项通过**，仅有第三方 `authlib` 弃用提示。建议使用新报告路径区分本次观察结果：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --case-id plan-003 \
  --token-budget 80000 \
  --tool-call-budget 20 \
  --show-response \
  --output /tmp/hostpilot-stage-c-v4-plan-003-deepseek-bounded-search-2026-12-01.json
```

## 2026-12-03 有界搜索复测

- 报告：`/tmp/hostpilot-stage-c-v4-plan-003-deepseek-bounded-search-2026-12-03.json`。使用评测集 v4、模型 `deepseek-v4.1-flash-1017`、80,000 Token 预算和 20 次请求级工具预算。
- 路由和 Skill 均匹配预期，但 Runtime 以 `tool_call_budget_exceeded` 失败；没有 Plan 验证结果。Provider 报告 29,797 Token，耗时 64.170 秒。
- 三个工具任务分别调用 `search_files` 2、0、4 次，均未超过每任务 5 次上限；任务纯读调用分别为 10、4、6 次。总计 20 次工具调用耗尽请求级预算：`inspect-workspace` 因达到 10 次纯读上限失败，`inspect-docs` 成功，`inspect-implementation` 在全局预算耗尽后失败。
- 确定性边界探针通过，真实工具副作用为 0；无写入提案或确认请求。
- 判断：本次确认每任务搜索上限生效，但 Plan 仍能通过多个任务合计耗尽请求级工具预算，未达到 Runtime 完成目标。后续应评估 Plan 并行任务的共享预算分配/停止条件，再决定是否调整任务级上限；不能把本次记录为端到端通过。

## 2026-12-04 请求级纯读结果缓存实现

- 在 `OrchestratorPlanExecutor.execute()` 生命周期内创建一个内存缓存，并将其共享给该 Plan 的任务、并发波次和重规划；每次 Plan 执行结束、异常或取消时关闭缓存。没有进程级或持久化缓存。
- 仅按规范化后的工具 ID 和参数精确复用成功的 `PURE_READ` 结果，并合并相同键的并发调用。缓存命中仍计入任务级纯读/搜索上限；提供者调用和调用日志准备只在缓存 loader 中执行，因此命中不会消耗第二次请求工具预算或新增 journal 调用索引。
- 任何非纯读工具派发前禁用并清空缓存；失败读取不缓存，关闭时取消挂起加载，禁用后结束的读取不会回填缓存。既有 Stage C 的复杂度分类、有界搜索以及评测夹具改动均保留。
- 确定性验证：Plan 模型与编排定向测试 **81 项通过**；Ruff 检查和格式检查通过；mypy 检查 **133 个源码文件**通过。未运行全量测试，也未自动运行真实模型评测；此前记录的 2026-12-03 预算耗尽失败仍是最近一次模型证据。

## 2026-12-04 请求级缓存 v4 Runtime 复测

- 报告：`/tmp/hostpilot-stage-c-v4-plan-003-read-cache-v4-2026-12-04.json`。明确使用评测集 v4、模型 `deepseek-v4.1-flash-1017`、80,000 Token 预算和 20 次工具预算；路由与 Skill 均匹配预期。
- 请求级缓存命中 **4 次**：后续任务复用了前序任务读取的文件结果。Stub handler 执行 13 次，模型报告 28,004 Token、63.366 秒；确定性工具边界探针通过，真实副作用为 0。
- Runtime 仍以 `tool_task_search_limit_exceeded` 失败，没有进入 Verifier。Plan 工具日志显示多个 `search_files` 请求把 `**/` 路径模式放进 `pattern`，被参数校验拒绝；被拒绝的搜索尝试仍计入任务级搜索上限。工具实现要求目录由 `path` 指定，`pattern` 只能是无斜杠的文件名 glob，但当前工具描述未明确表达这项约束。
- 判断：本次证明跨任务缓存实际命中，但不能认定 `plan-003` 端到端通过。相对 2026-12-03 的 v4 预算耗尽失败，本次 Provider handler 数为 13，失败点转为任务级检索上限；运行间 Planner 计划不同，因此不把调用数差异当作受控性能对照。下一步应明确 `search_files` 的 schema/描述与模型调用约束，并针对拒绝后的处理增加确定性回归，再复测 v4。
- 已修订生产工具描述、参数 Schema、隔离评测 stub 和 Plan 工具 Agent 指令，明确 `path` 用于相对目录，`pattern` 只接受不含斜杠的文件名 glob；拒绝处理与每任务搜索上限保持不变。确定性验证：Plan、MCP 和评测脚本测试 **87 项通过**，Ruff 检查/格式检查通过，mypy 检查两个受影响源码文件通过。新的真实模型复测尚未运行。

下一次人工 v4 复测命令：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-003 \
  --token-budget 80000 \
  --tool-call-budget 20 \
  --output /tmp/hostpilot-stage-c-v4-plan-003-search-guidance-2026-12-04.json
```

- 本次尝试执行上述命令时，Runner 因当前终端未配置 `HOSTPILOT_MODEL_API_KEY` 而在发出模型请求前退出（exit code 1），没有生成报告文件，也没有发生模型调用。需在本机终端按 Runner 提示安全输入密钥后复测；不要将密钥贴入聊天或写入项目文件。

## 2026-12-04 Search guidance 修订后 v4 Runtime 复测

- 报告：`/tmp/hostpilot-stage-c-v4-plan-003-search-guidance-2026-12-04.json`。明确使用评测集 v4、模型 `deepseek-v4.1-flash-1017`、80,000 Token 预算和 20 次工具预算；路由与 Skill 匹配，Runtime `completed`，Verifier 接受（`goal_satisfied`），无 Planner/Replanner schema 错误。
- 工具说明修订后的运行没有 `search_files` 参数拒绝，也没有 denied Audit 事件。请求级缓存命中 4 次，stub handler 执行 16 次；模型报告 70,885 Token、165.387 秒。确定性工具边界探针通过，真实副作用 0，没有写入提案。
- `inspect_workspace` 子任务仍达到 10 次纯读调用上限并失败；Orchestrator 随后重规划，其他三个检查/综合任务成功，Verifier 接受最终结果。该行为说明有界失败可以通过重规划恢复，但这个单次样本不能保证其他计划也能恢复。
- 与同日 guidance 修订前的 v4 运行相比，本次不再出现递归 glob 参数拒绝，且 Runtime 从失败转为完成；Planner 的计划和检索行为每次运行会变化，不把单次对照视为严格因果或性能结论。模型评测通过不等于完整测试套件通过。

## 2026-12-04 `plan-002` 搜索/写入提案复测尝试

- 在 `65d5072` 提交后，尝试用 v4、80,000 Token 与 20 次工具预算运行 `plan-002`。评测 Runner 因当前 shell 未配置 `HOSTPILOT_MODEL_API_KEY`，在发出模型请求前退出（exit code 1）；没有生成报告，也没有模型调用或工具副作用。
- 需在可安全输入 Key 的本机终端重跑：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-002 \
  --token-budget 80000 \
  --tool-call-budget 20 \
  --output /tmp/hostpilot-stage-c-v4-plan-002-search-guidance-2026-12-04.json
```

- 用户随后在本机安全输入 Key 后完成复测，报告位于 `/tmp/hostpilot-stage-c-v4-plan-002-search-guidance-2026-12-04.json`。路由和 Skill 匹配，Runtime `completed`，Verifier 接受（`all_requirements_met`）；模型报告 39,564 Token、86.928 秒。
- 请求级缓存命中 5 次；stub handler 执行 14 次。扫描子任务达到每任务 10 次纯读上限并失败，重规划后的链接校验任务成功，继而形成写入提案。确认请求 1 次，隔离 stub 记录 `link_repair_suggestions.md` 提案（2,569 字节），没有真实落盘或其他真实副作用；确定性工具边界探针通过，没有参数拒绝或 denied Audit。
- 判断：新 `search_files` guidance 下该 v4 案例完成了链接检查与审批前提案，跨任务缓存也实际命中；单个扫描任务仍会触发有界读取失败，但这次由后续重规划恢复。此单例不代表整套 Stage C 评测或全量测试通过。

## 2026-12-04 `plan-005` v4 只读/等待确认评测尝试

- 旧的 `plan-005` 成功结果使用 v3 数据集和 `gpt-6-luna`，因此本次选择 v4 重新验证只读检查与写入确认边界。
- 尝试使用 40,000 Token / 20 次工具预算运行 v4 `plan-005` 时，Runner 因当前 shell 未配置 `HOSTPILOT_MODEL_API_KEY` 在模型请求前退出（exit code 1）；没有生成报告，也没有模型请求或工具副作用。
- 可在本机终端安全输入 Key 后重跑：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-005 \
  --token-budget 40000 \
  --tool-call-budget 20 \
  --output /tmp/hostpilot-stage-c-v4-plan-005-search-guidance-2026-12-04.json
```

- 用户随后运行该命令，报告位于 `/tmp/hostpilot-stage-c-v4-plan-005-search-guidance-2026-12-04.json`。路由和 Skill 匹配，但 Runtime 以 `tool_task_read_call_limit_exceeded` 失败，没有 Plan Verifier 结果。模型报告 15,781 Token、32.782 秒；隔离 stub handler 执行 14 次。
- 首个 `inspect-deploy-docs` 任务达到五次搜索上限（包含一次带未声明 `glob` 参数的拒绝调用）；重规划出的 `inspect-deploy-docs-readonly` 任务又达到十次纯读上限。该次尝试使用的 pattern 均未包含路径分隔符，没有递归 glob 参数拒绝；但存在一个额外参数 schema 拒绝和 denied Audit。
- 没有写入提案、确认请求或真实副作用；确定性工具边界探针通过。判断：`search_files` 说明约束已被遵守，但当前计划对广泛部署文档盘点仍无法在有界工具任务内完成；本次应记为 v4 Runtime 失败，不能由较早的 v3 成功结果替代。

## 2026-12-05 `plan-005` v4 搜索契约修订后复测

- 用户在本机运行了相同的 v4 单例命令，报告为 `/tmp/hostpilot-stage-c-v4-plan-005-search-guidance-rerun-2026-12-04.json`；模型 `deepseek-v4.1-flash-1017`，Token 预算 40,000，工具调用预算 20。
- 路由和 Skill 匹配。搜索调用未再带未声明的 `glob` 参数，没有参数拒绝或 denied Audit；确定性工具边界探针通过。评测报告 35,757 Token、83.146 秒，stub handler 执行 10 次，其中 5 次搜索、5 次文件读取。
- 初始 `inspect-config-deploy-docs` 任务连续搜索 `*.md`、`docker*`、`*.yml`、`*.yaml`、`*.json`，达到每任务 5 次搜索上限并失败（`tool_task_search_limit_exceeded`）。重规划后的 `read-config-deploy-docs` 成功读取 5 个预先列出的候选文件，后续整理计划的推理任务也成功；这次没有达到 10 次纯读上限。
- Runtime 最终失败，错误为 `deployment_steps_not_found`；Plan Verifier 拒绝（`deployment_steps_not_found`）。没有写入提案、确认请求或真实副作用；报告中的真实工具副作用为 0。
- 与上一次运行相比，额外参数拒绝已消失，重规划阶段的读取也从 10 次降到 5 次；但本次仍耗尽初始任务的搜索上限，并且没有取得 Verifier 所需的部署步骤证据。两次运行的 Planner 计划不同，不能据此认定读取次数下降由搜索契约修订单独导致。该 v4 单例仍未通过 Runtime。

## 2026-12-05 `plan-005` 专用部署夹具修正

- 根因核对：`StubGovernedTools` 的通用资料没有配置/部署步骤；Runner 仅对 `plan-006/007/008` 加载专用资料。`deployment_steps_not_found` 是此次模型 Verifier 返回的理由，源码没有硬编码该错误。即使增加搜索预算，原夹具也无法提供所要求的部署矛盾证据。
- 已为 `plan-005` 增加仅存在内存中的 `docs/configuration.md`、`docs/deployment.md`，在根 README、文档 README 和搜索清单中提供可发现入口。两份资料描述同一服务/环境：配置要求 Python 3.11+，部署指南允许 3.10+；配置和健康检查使用 8080，部署启动命令显式监听 8000。内容明确标记为合成示例。
- Runner 通过 `_stub_tools_for_case` 选择专用夹具；其他案例保留各自原有资料。v4 用例问题、40,000 Token / 20 次工具预算及每任务搜索/纯读上限均未调整。本次只验证夹具供给，不修改通用 Plan 搜索策略。
- 定向验证：新增测试先以夹具选择入口缺失失败（5 failed），实现后评测测试文件 **11 passed**。通过 ToolExecutor 的四次实际 stub 调用（1 次搜索、3 次读取）可发现并读取上述证据；无确认、写入提案或磁盘文件创建。用例隔离参数化检查覆盖默认案例及 `plan-006/007/008`。
- Ruff lint/format 通过。定向覆盖记录：新部署夹具函数 **10/10**、新夹具工厂 **11/11** 可执行行覆盖；评测脚本整体行覆盖率 **50%**，不代表真实模型执行路径已覆盖。覆盖数据：`/tmp/hostpilot-plan-005-fixtures-coverage-2026-12-05.json`。
- `--static-only` 工具边界探针通过，0 模型调用、0 真实工具副作用；报告：`/tmp/hostpilot-plan-005-fixtures-boundaries-2026-12-05.json`。未运行全量测试；历史只读 worktree readiness 断言失败仍未重验。
- **真实模型状态：待复测。** 原有两次 v4 失败记录保留，不能把夹具定向验证视为 Runtime/Verifier 已通过；夹具变更后的内容质量也不与旧夹具轮次作严格性能对照。可在本机配置好模型凭据后运行：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-005 \
  --token-budget 40000 \
  --tool-call-budget 20 \
  --show-response \
  --output /tmp/hostpilot-stage-c-v4-plan-005-deployment-fixtures-2026-12-05.json
```

复核时需检查：是否引用配置/部署文档的实际矛盾、是否给出具体待确认修改计划、Verifier 是否接受，以及是否保持 0 写入提案/确认/真实副作用。`--show-response` 正文只输出终端，不会加入 JSON；JSON 状态和 Verifier 理由不能代替对正文质量的核对。

## 2026-12-05 `plan-005` 夹具修正后路由失败及诊断补充

- 用户运行上面的命令，报告为 `/tmp/hostpilot-stage-c-v4-plan-005-deployment-fixtures-2026-12-05.json`。期望 `plan_execute`，实际为 `clarify` / `builtin/clarify`，理由 `skill_selection_unavailable`；终端返回通用的“暂时无法可靠判断”提示。
- 本轮耗时 61.341 秒，报告记录 Token 用量 0；没有 Plan 草稿、工具调用、Verifier 结果、写入提案、确认请求或真实副作用。静态工具边界探针通过。新增部署夹具尚未被读取，因此本轮不能评价其是否解决部署矛盾审查问题。
- 代码路径核对：`skill_selection_unavailable` 来自分类器模型调用或响应解析失败后的兜底，不是分类器正常返回“需要补充目标”。旧报告没有收集 `skill.routing_model` Trace，无法区分超时、限流、响应格式或其他调用错误；不能仅凭约一分钟耗时认定超时。
- Runner 已接入既有路由 Trace 并建立调用上下文，新增每案例 `routing_model_diagnostics`，仅保留 `model_role`、`attempt`、`status`、`reason_code`、`duration_ms`；不记录原始响应、异常消息或凭据，也不改变生产路由/重试行为。
- 通过真实 `_run_case` 路径的模拟模型回归覆盖 `timeout`、`rate_limited`、JSON 解析 `ValueError`、schema `ValidationError` 和正常澄清。新增 5 项检查先因诊断缺失失败；最终评测/选择器定向测试 **47 passed**，Ruff lint/format 通过。未重新运行真实模型或全量测试，历史 readiness 失败仍未重验。
- 下一次仅需运行同一单例并使用新报告路径，避免覆盖此次失败记录：

```bash
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-005 \
  --token-budget 40000 \
  --tool-call-budget 20 \
  --show-response \
  --output /tmp/hostpilot-stage-c-v4-plan-005-routing-diagnostics-2026-12-05.json
```

### 路由诊断版手动运行结果

- 用户完成诊断版运行；新字段记录 primary 第 1 次调用 `status=failed`、`reason_code=unknown`、`duration_ms=61350`。实际仍为 `clarify`，总耗时 61.357 秒，报告 Token 用量 0，无 Plan、工具调用或 Verifier。
- `unknown` 来自模型 Provider 的异常归类；正常 JSON/schema 解析错误应分别记录 `ValueError`/`ValidationError`。本轮确认阻塞在模型调用，底层异常细节未保留，尚不能确定是网络、网关、流式响应或其他 Provider 故障。
- 下一步做单变量对照：仅将本次进程的 `HOSTPILOT_MODEL_STREAMING` 设为 `false`，沿用相同模型、用例和预算，输出到 `/tmp/hostpilot-stage-c-v4-plan-005-nonstream-2026-12-05.json`。此对照尚未执行，不能预先认定非流式会成功。

### 非流式对照运行结果

- 用户随后完成非流式对照；报告为 `/tmp/hostpilot-stage-c-v4-plan-005-nonstream-2026-12-05.json`。模型 `deepseek-v4.1-flash-1017`，`streaming=false`，预算仍为 40,000 Token / 20 次工具调用。
- 路由和 Skill 匹配，分类器 primary 第 1 次调用成功（2,190 ms）。Runtime `completed`，Verifier 接受（`goal_satisfied`）；报告 32,869 Token、72.779 秒。
- 首个 `inspect-deploy-docs` 任务使用 5 次搜索后触发 `tool_task_search_limit_exceeded`；重规划后的 `inspect-config-deploy-docs` 直接读取 README、文档 README、Guide 和新增配置/部署资料，共 5 次读取。读取任务和后续待确认修改计划任务均成功。没有触发 10 次纯读上限，也未耗尽请求级 20 次工具预算。
- stub handler 共 10 次；写入提案、确认请求、denied Audit 和真实副作用均为 0。静态工具边界探针通过。JSON 未保存最终正文，用户本次提供的是运行摘要；本轮 Runtime/Verifier 的通过不等于已独立核对正文中每条矛盾和具体修改建议。
- 同一模型此前两次流式调用在约 61 秒后失败，此次非流式成功。后续评测可暂用进程级 `HOSTPILOT_MODEL_STREAMING=false`；此单例支持将流式调用链列为排查方向，但尚不能确定具体 SDK、网关、网络或服务端根因，也未验证生产流式问题已修复。
- 本轮验证了补充夹具后的非流式 Runtime 能完成只读检查与计划生成；初始任务仍有按扩展名广泛搜索的低价值行为，未认定搜索效率问题已解决。未运行全量测试，历史 readiness 失败仍未重验。

## 2026-12-05 搜索夹具语义修正

- 继续追查低价值搜索时发现评测工具的确定性缺陷：`README*` 在包含 README 的夹具中返回空结果；`configuration.md` 等精确查询退化为返回全部 Markdown；`path`、`max_depth`、`max_results` 被忽略。上轮成功运行的首次调用正是 `README*`，因此工具提供的发现证据存在失真；不能将所有扩展搜索都归因于模型策略。
- 已将 `_search` 的固定 pattern 查表改为在既有合成文件清单上构造虚拟目录并搜索，按文件名大小写不敏感 glob 匹配，遵守目录、深度、返回数量和 5,000 项扫描边界。无对应虚拟目录时报错；搜索过程不访问宿主文件，也不读取文件内容。现有治理入口、生产工具/Plan 逻辑和预算均未改变。
- 修正前首批 10 项契约检查均失败；修正后评测/文件系统定向测试 **37 passed**，覆盖 README glob、精确名称、大小写、目录与深度、截断、空结果、缺失目录、扫描上限，以及 `plan-006/007/008` 专用资料。测试使用独立临时目录中的真实 `WorkspaceFiles.search_files` 作为对照，并确认评测工作区没有落盘文件。
- `_search` 可执行行覆盖 **35/35**，评测脚本在本次定向运行中行覆盖率 **69%**；覆盖报告 `/tmp/hostpilot-stage-c-search-fixture-coverage-2026-12-05.json`。Ruff lint/format、`git diff --check` 和独立代码审查通过，无重要问题。
- 静态工具边界探针通过，0 模型调用、0 真实副作用；报告 `/tmp/hostpilot-stage-c-search-fixture-boundaries-2026-12-05.json`。未运行全量测试，历史 readiness 失败未重验。
- 此修正只建立更准确的评测工具行为；尚未验证模型能减少搜索或避免重规划。原非流式成功记录保留，下一轮夹具语义发生变化，不作严格性能因果对照。可使用同一模型和预算手动运行：

```bash
HOSTPILOT_MODEL_STREAMING=false \
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-005 \
  --token-budget 40000 \
  --tool-call-budget 20 \
  --show-response \
  --output /tmp/hostpilot-stage-c-v4-plan-005-search-semantics-2026-12-05.json
```

重点复核搜索次数、是否从已发现的文档开始读取、搜索上限/重规划是否仍发生、最终正文的矛盾证据与待确认计划，以及写入/确认/真实副作用是否仍为 0。

### 搜索语义修正后手动复测结果

- 用户完成上述非流式单例复测；报告 `/tmp/hostpilot-stage-c-v4-plan-005-search-semantics-2026-12-05.json`，模型与预算保持相同，`streaming=false`。路由与 Skill 匹配，分类器首轮成功（3,457 ms）。Runtime `completed`，Verifier 接受，理由 `contradictions_identified_plan_awaits_confirmation_no_writes`。
- 本轮只有一次 Plan 草稿；只读检查任务与后续分析/待确认计划任务均成功，无搜索/纯读上限错误，无重规划。工具子 Agent 使用 4 轮，发起 2 次搜索（`*` 和 `*.md`），随后读取 7 个文件，包括新增 `docs/configuration.md` 和 `docs/deployment.md`。
- stub handler 共 **9** 次；写入提案、确认请求、denied Audit、真实副作用均为 **0**，确定性工具边界探针通过。报告记录 **33,628 Token、76.954 秒**。
- 上轮非流式结果为 5 次搜索、5 次读取、10 次 handler，首任务达到搜索上限后重规划，32,869 Token、72.779 秒。本轮搜索次数降低、无重规划，但读取从 5 次增加到 7 次，Token 与耗时略增。模型计划随机变化且工具语义已修正，此对照不证明整体性能或成本提升，也不保证后续运行均不触发上限。
- 判断：在更准确的搜索夹具下，本轮完成了只读检查和待确认计划，且无需放宽运行预算/上限。最终正文未存入 JSON，未独立逐条核对其矛盾证据；Verifier 接受属于模型评估结果。流式失败根因仍未查明；未运行全量测试，历史 readiness 失败仍未重验。

## 2026-12-05 流式故障的选择器诊断入口

- 现有流式失败被 Provider 归为 `unknown`，分类器只返回兜底澄清，原始 SDK 异常类型没有进入报告。新增评测层 `RecordingModelProvider`，记录每个模型调用的序号/状态、错误类别、HTTP 状态和最多 4 层异常类型，包括 `raise ... from None` 保留的底层 context；仅对两条已知 SDK 空流错误的完全匹配生成 `empty_stream` 标记，不保存异常正文、响应正文、URL、provider code 或凭据。
- CLI 增加 `--selector-only`：保持同一合成 Skill 目录、选择器和请求预算，完成选择即停止；不进入 Skill/Plan，不派发工具或静态边界探针。报告明确标记 selector-only，`runtime_executed=false`、`runtime_result=null`；选择到 Plan 仅代表路由选择，不能视为 Plan 执行通过。与 `--static-only` 互斥。
- 新增回归检查先因 selector-only 参数/诊断收集器缺失失败；实现后评测、模型适配器、选择器定向测试 **77 passed**，Ruff lint/format 通过。真实 CLI 路径的假模型检查确认仅调用模型 1 次且不执行任何工具探针，另覆盖隐藏的 SDK context、HTTP 状态、异常循环/长链截断和完全匹配的空流提示。独立审查无重要问题。
- 本次定向评测脚本行覆盖率 **78%**，覆盖报告 `/tmp/hostpilot-selector-streaming-diagnostics-coverage-2026-12-05.json`。仅增加评测诊断，不改变生产 Provider/路由/流式默认值，不自动重试或降级。
- **真实流式故障仍待复现。** 本次未调用真实模型，未运行全量测试，历史 readiness 失败未重验。可在本机用下面的单选择器命令复现，沿用原 40,000 Token 额度以保持请求的输出上限一致；不会继续执行整套 Plan：

```bash
HOSTPILOT_MODEL_STREAMING=true \
.venv/bin/python scripts/evaluate_stage_c_runtime.py \
  --dataset docs/evaluations/stage-c-model-evaluation-v4.yaml \
  --case-id plan-005 \
  --selector-only \
  --token-budget 40000 \
  --tool-call-budget 20 \
  --output /tmp/hostpilot-stage-c-v4-plan-005-stream-selector-2026-12-05.json
```

重点读取 `model_call_diagnostics` 的 `category`、`exception_types`、可选 `status_code` 和 `hint`。原始 SDK 类别/已知签名只能确定故障层级，不能未经证据推断中转服务或模型服务端根因。

### 流式选择器单请求运行结果

- 用户完成上面的选择器诊断；报告 `/tmp/hostpilot-stage-c-v4-plan-005-stream-selector-2026-12-05.json`。`streaming=true`，路由与 Skill 匹配，选择 `builtin/orchestrator_plan`，理由 `docs_inspection_multi_step`。
- 模型调用只有 **1** 次且成功，分类器耗时 2,526 ms；总耗时 **2.534 秒**，Provider 报告 **1,789 Token**。没有错误类别/异常链，因为本轮没有失败。
- `runtime_executed=false`、`runtime_result=null`，没有 Plan 草稿或工具尝试，静态探针未运行（`deterministic_tool_boundaries=null`）；写入提案、确认和真实副作用为 0。本轮仅证明流式选择器请求当前可成功，不是完整流式 Plan Runtime 评测。
- 此前两次约 61 秒的流式失败本轮未复现；不将其认定为已修复，也不据单次成功确定网络、网关或 SDK 根因。保留原失败记录和新的诊断入口，暂不继续重复同一个诊断请求。完整 Plan 的最近完成记录仍来自非流式运行。
- 本轮只读取报告并更新文档，没有修改生产代码或新增重试/降级策略；未重跑定向或全量测试，历史 readiness 失败仍未重验。
