# 2026-11-26：Stage C v4 `plan-002` DeepSeek Runtime 评测

## 环境与命令

- 数据集：`stage-c-model-evaluation` v4，单例 `plan-002`。
- 模型：`deepseek-v4.1-flash-1017`，streaming 开启；Token 预算 80,000；工具调用预算 20。
- 模式：隔离 Selector / Plan Runtime；读取与搜索来自合成 fixture，写入仅记录提案。
- 原始报告：`/tmp/hostpilot-stage-c-v4-plan-002-deepseek-2026-11-26-diagnostics.json`。

## 结果

- 选择器进入预期的 `plan_execute`，Skill 为 `builtin/orchestrator_plan`。最终 Plan Runtime 状态为 `completed`，所有两个任务均成功；Verifier 接受，理由为 `all_markdown_relative_links_verified_zero_broken_report_proposed`。
- 扫描 5 个 Markdown fixture，检查 3 个相对链接，未发现失效链接；提交 `markdown-link-fix-report.md` 写入提案。
- 共 21 次工具尝试，其中 20 次 handler 调用成功，1 次被拒绝。拒绝调用使用 `search_files` 的 glob `**/*.md`；参数字段齐全，但该工具只接受文件名 glob，不接受包含 `/` 的路径模式。模型随后使用合法 glob 继续完成任务。
- 写入提案 1 个、确认请求 1 次；提案由内存 stub 记录，没有落盘。真实工具副作用为 0。
- Token 用量为 **46,590**；没有 Planner/Replanner schema 校验错误，也没有任务异常。

## 判断

该模型在一次可恢复的非法 glob 调用后完成了 `plan-002`。提案级目标和 Verifier 均通过；本结果不验证真实文件写入或真实仓库链接。
