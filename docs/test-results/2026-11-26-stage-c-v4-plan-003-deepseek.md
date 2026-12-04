# 2026-11-26：Stage C v4 `plan-003` DeepSeek Runtime 评测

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
