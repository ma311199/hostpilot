# 2026-12-05：Stage C v4 plan-005 整理记录

## 当前结论

`plan-005` 在补齐部署资料、修正搜索 stub 后，最近一次**非流式完整 Runtime 完成，Verifier 接受**。2 次搜索、7 次读取，无上限错误或重规划，写入提案、确认请求和真实副作用均为 0。

流式选择器随后单请求成功；此前两次约 61 秒的失败未复现，根因仍未知。该单请求没有进入 Plan，不能作为完整流式 Runtime 通过的证据。最终回复正文没有写入 JSON，尚未独立核对每条矛盾和修改建议。

逐轮过程、失败记录和原始命令完整保留在[历史流水](2026-11-26-stage-c-v4-plan-003-deepseek.md#2026-12-04-plan-005-v4-只读等待确认评测尝试)；此前未提交的 `plan-002/003` 记录保留。

## 本批改动

- **部署证据**：仅为 `plan-005` 增加内存中的配置与部署文档，给出 Python 版本和端口矛盾，并通过 README/搜索提供发现入口。各用例通过 `_stub_tools_for_case` 独立加载资料。
- **搜索语义**：替换固定模式查表，在虚拟目录上按文件名 glob 搜索，遵守目录、深度、数量与 5,000 项扫描上限。修复 `README*` 返回空、精确名称返回全部 Markdown，以及查询范围失真。
- **诊断入口**：收集路由 Trace 与有界模型异常类型/状态元数据；`--selector-only` 只做选择，不运行 Skill、Plan、工具或静态边界探针，与 `--static-only` 互斥。

实现集中在 `scripts/evaluate_stage_c_runtime.py`，回归在 `tests/unit/evaluation/test_stage_c_runtime_evaluation.py`。未修改生产 Runtime、预算、用例问题、依赖或 STDIO profile；两个不可用 STDIO 样本未启用、未运行。

## 真实模型证据

模型均为 `deepseek-v4.1-flash-1017`，数据集 v4、单例 `plan-005`，40,000 Token / 20 次工具预算。Token 为 Provider 报告用量；0 表示未记录用量，不据此推断供应商计费。

| 报告 | 模式 | 结果 | handler 次数 | Token | 秒 |
| --- | --- | --- | ---: | ---: | ---: |
| [R1](/tmp/hostpilot-stage-c-v4-plan-005-search-guidance-2026-12-04.json) | 流式 Runtime | 纯读上限失败，未进入 Verifier | 14 | 15,781 | 32.782 |
| [R2](/tmp/hostpilot-stage-c-v4-plan-005-search-guidance-rerun-2026-12-04.json) | 流式 Runtime | Verifier 拒绝：缺少部署步骤证据 | 10 | 35,757 | 83.146 |
| [R3](/tmp/hostpilot-stage-c-v4-plan-005-deployment-fixtures-2026-12-05.json) | 补齐资料，流式 Runtime | 选择器调用失败，兜底澄清 | 0 | 0 | 61.341 |
| [R4](/tmp/hostpilot-stage-c-v4-plan-005-routing-diagnostics-2026-12-05.json) | 路由诊断版，流式 Runtime | 选择器调用失败，类别 unknown | 0 | 0 | 61.357 |
| [R5](/tmp/hostpilot-stage-c-v4-plan-005-nonstream-2026-12-05.json) | 非流式 Runtime | 完成、Verifier 接受；搜索上限后重规划 | 10 | 32,869 | 72.779 |
| [R6](/tmp/hostpilot-stage-c-v4-plan-005-search-semantics-2026-12-05.json) | 修正搜索，非流式 Runtime | 完成、Verifier 接受；无上限错误/重规划 | 9 | 33,628 | 76.954 |
| [R7](/tmp/hostpilot-stage-c-v4-plan-005-stream-selector-2026-12-05.json) | 流式 selector-only | 1 次模型调用成功，正确选择 Plan；未执行 Runtime | 0 | 1,789 | 2.534 |

R6 的 Verifier 理由为 `contradictions_identified_plan_awaits_confirmation_no_writes`。与 R5 相比，搜索从 5 次降到 2 次，读取从 5 次增到 7 次，Token 和耗时略增。夹具语义和生成计划不同，不能认定整体性能提升。所有轮次真实副作用均为 0；确定性边界探针的独立写入提案不计入案例 handler 次数。

`/tmp` JSON 是本机原始证据，未纳入 Git；持久结论与限制记录在本报告及历史流水中。

## 确定性验证

新增回归分别先复现资料缺失、搜索语义失真、路由错误诊断缺失。整理收尾重新执行评测/模型/选择器/文件系统测试，合计 **86 项通过**；Ruff lint/format、文档文件链接和 `git diff --check` 通过。此前的 77 项与 37 项记录使用了重叠集合，不相加为通过总数。静态治理边界探针通过；三轮独立审查与后续诊断审查未发现重要问题。

此前 77 项定向运行的评测脚本行覆盖率为 **78%**（不是项目整体覆盖率）；86 项收尾运行未重新采集覆盖率。覆盖原始数据：`/tmp/hostpilot-selector-streaming-diagnostics-coverage-2026-12-05.json`。

收尾命令：

```bash
.venv/bin/pytest -q \
  tests/unit/evaluation/test_stage_c_runtime_evaluation.py \
  tests/unit/models \
  tests/unit/routing/test_skill_selector.py \
  tests/unit/tools/test_filesystem.py --tb=short
.venv/bin/ruff check scripts/evaluate_stage_c_runtime.py tests/unit/evaluation/test_stage_c_runtime_evaluation.py
.venv/bin/ruff format --check scripts/evaluate_stage_c_runtime.py tests/unit/evaluation/test_stage_c_runtime_evaluation.py
git diff --check
```

本批未运行全量测试，历史只读 worktree readiness 断言失败仍未重验，不声明全量通过。文档整理阶段未发起新的模型调用。

## 保留事项与下一步

1. 流式故障保留为“当前未复现、根因未知”；需要时使用 `--selector-only` 和 `model_call_diagnostics`，不再重复完整 Plan 定位路由错误。
2. 最终正文待独立复核；已有 Verifier 通过不能替代人工内容核查。
3. 后续 `plan-006/007/008` 的旧模型结果早于搜索语义修正。需要评估新工具行为下的模型质量时单独复测，不追溯修改旧结论。
4. 本批整理为一个评测修复提交即可，建议消息：`fix(evaluation): align Stage C fixtures and isolate routing diagnostics`。保留原有 Stage C 记录，后续按路线推进更广的 Runtime 评测。
