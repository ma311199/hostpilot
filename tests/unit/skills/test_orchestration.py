import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

import hostpilot.skills.orchestration as orchestration_module
from hostpilot.budget import RequestBudget
from hostpilot.contracts import BudgetContext, BudgetLimits, ContextSnapshot, ModelTokenUsage
from hostpilot.models import ModelMessage, ModelRequest, ModelResponse, ModelRole
from hostpilot.models.budget import complete_with_budget
from hostpilot.observability import TraceContext, TraceEvent, trace_context_scope
from hostpilot.persistence import CompletedPlanTaskResult, SQLiteTaskStore, SQLiteTurnStore
from hostpilot.policy.confirmation import ConfirmationDecision, ConfirmationRequest
from hostpilot.runtime import RequestContext, TaskLifecycleManager
from hostpilot.runtime.context import TaskCacheDecision
from hostpilot.skills.compensation import (
    CompensationRegistry,
    CompensationStatus,
    ExecutionCancelled,
)
from hostpilot.skills.orchestration import (
    ExecutionPlan,
    OrchestratorPlanExecutor,
    PlanExecutionType,
    PlanTask,
    PlanTaskResult,
    PlanValidation,
    PlanVerification,
    _plan_fingerprint,
    _task_fingerprint,
    plan_complexity,
)
from hostpilot.skills.runtime import (
    SkillExecutionRequest,
    SkillExecutionStatus,
    SkillSideEffect,
)
from hostpilot.skills.yaml_registry import SideEffectLevel
from hostpilot.task_results import PlanRunSnapshot, PlanTaskToolUsage
from hostpilot.tools.executor import RemoteToolOutcomeUnknownError


def plan_read_cache_class():
    cache_class = getattr(orchestration_module, "PlanReadResultCache", None)
    assert cache_class is not None, "PlanReadResultCache is not implemented"
    return cache_class


def test_plan_complexity_classifies_chinese_multistage_goal_as_medium() -> None:
    goal = (
        "读取工作区 requirements.md 和项目当前实现，分析功能差距，"
        "规划代码修改和对应验证，最后总结变更。"
    )

    assert plan_complexity(goal) == ("medium", 4)


def test_plan_complexity_keeps_a_single_chinese_action_simple() -> None:
    assert plan_complexity("总结这份需求") == ("simple", 2)


def test_plan_complexity_does_not_count_action_words_used_as_nouns() -> None:
    assert plan_complexity("解释项目规划、测试和部署流程") == ("simple", 2)


def test_plan_complexity_counts_actions_after_chinese_sequence_markers() -> None:
    assert plan_complexity("对比版本后汇报差异") == ("simple", 2)


def test_plan_complexity_keeps_two_coordinated_actions_within_simple_limit() -> None:
    assert plan_complexity("检查和修复问题") == ("simple", 2)


def test_plan_complexity_counts_enumerated_actions_before_bing() -> None:
    assert plan_complexity("检查、扫描并修复问题") == ("medium", 4)


def test_plan_complexity_counts_enumerated_actions_before_ranhou() -> None:
    assert plan_complexity("检查、扫描然后修复问题") == ("medium", 4)


def test_plan_complexity_counts_a_direct_action_enumeration() -> None:
    assert plan_complexity("读取、分析、修改") == ("medium", 4)


def test_plan_complexity_counts_actions_joined_with_yiji() -> None:
    assert plan_complexity("读取、分析以及总结") == ("medium", 4)


def test_plan_complexity_does_not_treat_yiji_noun_list_as_actions() -> None:
    assert plan_complexity("解释项目规划、测试以及部署流程") == ("simple", 2)


def test_plan_complexity_counts_actions_joined_with_ji() -> None:
    assert plan_complexity("读取、分析及总结") == ("medium", 4)


def test_plan_complexity_does_not_treat_ji_noun_list_as_actions() -> None:
    assert plan_complexity("解释项目规划、测试及部署流程") == ("simple", 2)


def test_plan_complexity_counts_actions_joined_with_yu() -> None:
    assert plan_complexity("读取、分析与总结") == ("medium", 4)


def test_plan_complexity_does_not_treat_yu_noun_list_as_actions() -> None:
    assert plan_complexity("解释项目规划、测试与部署流程") == ("simple", 2)


def test_read_cache_reuses_exact_result_and_keeps_distinct_keys_separate() -> None:
    async def scenario() -> None:
        cache = plan_read_cache_class()()
        calls: list[str] = []

        async def load(value: str) -> dict[str, str]:
            calls.append(value)
            return {"value": value}

        first = await cache.get_or_load(("read_text_file", '{"path":"a.md"}'), lambda: load("a"))
        repeated = await cache.get_or_load(
            ("read_text_file", '{"path":"a.md"}'), lambda: load("duplicate")
        )
        different = await cache.get_or_load(
            ("read_text_file", '{"path":"b.md"}'), lambda: load("b")
        )
        await cache.close()

        assert first == ({"value": "a"}, False)
        assert repeated == ({"value": "a"}, True)
        assert different == ({"value": "b"}, False)
        assert calls == ["a", "b"]

    asyncio.run(scenario())


def test_read_cache_coalesces_concurrent_exact_reads() -> None:
    async def scenario() -> None:
        cache = plan_read_cache_class()()
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def load() -> str:
            nonlocal calls
            calls += 1
            started.set()
            await release.wait()
            return "shared result"

        first_task = asyncio.create_task(cache.get_or_load(("read", "{}"), load))
        await started.wait()
        second_task = asyncio.create_task(cache.get_or_load(("read", "{}"), load))
        await asyncio.sleep(0)
        release.set()
        results = await asyncio.gather(first_task, second_task)
        await cache.close()

        assert calls == 1
        assert results == [("shared result", False), ("shared result", True)]

    asyncio.run(scenario())


def test_read_cache_does_not_store_failed_results() -> None:
    async def scenario() -> None:
        cache = plan_read_cache_class()()
        calls = 0

        async def fail() -> str:
            nonlocal calls
            calls += 1
            raise ValueError("read failed")

        async def succeed() -> str:
            nonlocal calls
            calls += 1
            return "fresh result"

        with pytest.raises(ValueError, match="read failed"):
            await cache.get_or_load(("read", "{}"), fail)
        result = await cache.get_or_load(("read", "{}"), succeed)
        await cache.close()

        assert result == ("fresh result", False)
        assert calls == 2

    asyncio.run(scenario())


def test_read_cache_disable_prevents_late_read_from_repopulating_cache() -> None:
    async def scenario() -> None:
        cache = plan_read_cache_class()()
        started = asyncio.Event()
        release = asyncio.Event()
        calls = 0

        async def load() -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                await release.wait()
            return f"result-{calls}"

        pending = asyncio.create_task(cache.get_or_load(("read", "{}"), load))
        await started.wait()
        await cache.disable()
        release.set()
        first = await pending
        second = await cache.get_or_load(("read", "{}"), load)
        await cache.close()

        assert first == ("result-1", False)
        assert second == ("result-2", False)
        assert calls == 2

    asyncio.run(scenario())


def test_read_cache_close_cancels_pending_loaders() -> None:
    async def scenario() -> None:
        cache = plan_read_cache_class()()
        started = asyncio.Event()

        async def load() -> str:
            started.set()
            await asyncio.Event().wait()
            return "unreachable"

        pending = asyncio.create_task(cache.get_or_load(("read", "{}"), load))
        await started.wait()
        await cache.close()

        with pytest.raises(asyncio.CancelledError):
            await pending

    asyncio.run(scenario())


def request(
    *,
    total_tokens: int = 100,
    task_lifecycle: TaskLifecycleManager | None = None,
    request_id: str = "orchestration-test",
    session_id: str = "conversation-1",
    task_cache_approval_provider=None,
) -> SkillExecutionRequest:
    return SkillExecutionRequest(
        "builtin/orchestrator_plan",
        {"task_description": "Prepare the requested report"},
        RequestContext(
            ContextSnapshot(request_id=request_id, session_id=session_id),
            RequestBudget.start(
                BudgetContext(
                    limits=BudgetLimits(
                        total_tokens=total_tokens,
                        tool_calls=5,
                        retrieval_calls=2,
                        timeout_seconds=30,
                    )
                )
            ),
            task_cache_approval_provider=task_cache_approval_provider,
            task_lifecycle=task_lifecycle,
        ),
    )


def task(
    task_id: str,
    *,
    depends_on: tuple[str, ...] = (),
    description: str | None = None,
    input: dict[str, Any] | None = None,
) -> PlanTask:
    return PlanTask(
        task_id,
        description or f"Run {task_id}",
        PlanExecutionType.TOOL_TASK,
        depends_on=depends_on,
        input=input,
    )


def test_task_fingerprint_preserves_dependency_output_associations() -> None:
    downstream = task("combine", depends_on=("left", "right"))
    original = _task_fingerprint(downstream, {"left": "A", "right": "B"})
    swapped = _task_fingerprint(downstream, {"left": "B", "right": "A"})

    assert original != swapped


def test_orchestrator_persists_validated_plan_and_task_progress() -> None:
    class SnapshotStore:
        def __init__(self) -> None:
            self.events = []
            self.plan_run = None

        async def create_plan_run(self, **values):
            self.events.append(("created", values))
            self.plan_run = PlanRunSnapshot(
                plan_run_id=values["plan_run_id"],
                turn_id=values["turn_id"],
                session_id=values["session_id"],
                runtime_host_id="host-1",
                goal=values["goal"],
                state="running",
                snapshot=values["snapshot"],
                created_at=values["started_at"],
                updated_at=values["started_at"],
            )

        async def get_plan_run(self, plan_run_id):
            if self.plan_run and self.plan_run.plan_run_id == plan_run_id:
                return self.plan_run
            return None

        async def update_plan_run(self, plan_run_id, **values):
            self.events.append((values["state"], plan_run_id, values["snapshot"]))
            self.plan_run = replace(
                self.plan_run,
                state=values["state"],
                snapshot=values["snapshot"],
                updated_at=values["updated_at"],
            )

        async def create_task_run(self, **values):
            pass

        async def finish_task_run(self, *args, **values):
            pass

        async def list_recent_task_failures(self, **values):
            return ()

        async def list_completed_task_results(self, **values):
            return ()

        async def find_completed_task_result(self, **values):
            return None

    async def scenario():
        store = SnapshotStore()
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        plan = ExecutionPlan((task("inspect"),))
        executor = OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            FakeTaskExecutor(),
            FakeVerifier(),
            FakeReplanner(plan),
        )
        result = await executor.execute(request(task_lifecycle=lifecycle))
        return result, store.events

    result, events = asyncio.run(scenario())

    assert result.status is SkillExecutionStatus.COMPLETED
    assert events[0][0] == "created"
    snapshot = events[0][1]["snapshot"]
    assert snapshot["version"] == 1
    assert snapshot["goal"] == "Prepare the requested report"
    assert snapshot["plan"]["tasks"][0]["task_id"] == "inspect"
    assert any(
        event[0] == "completed"
        and event[2]["states"][0]["task_id"] == "inspect"
        and event[2]["states"][0]["status"] == "completed"
        for event in events[1:]
    )


def test_orchestrator_restores_completed_tasks_without_replanning_or_rerunning() -> None:
    plan_snapshot = {
        "version": 1,
        "goal": "Prepare the requested report",
        "plan_fingerprint": _plan_fingerprint(
            ExecutionPlan(
                (
                    task("inspect"),
                    task("summarize", depends_on=("inspect",)),
                )
            )
        ),
        "next_wave_index": 1,
        "plan": {
            "tasks": [
                {
                    "task_id": "inspect",
                    "description": "Run inspect",
                    "execution_type": "tool_task",
                    "depends_on": [],
                    "skill_id": None,
                    "input": {},
                    "expected_output": None,
                },
                {
                    "task_id": "summarize",
                    "description": "Run summarize",
                    "execution_type": "tool_task",
                    "depends_on": ["inspect"],
                    "skill_id": None,
                    "input": {},
                    "expected_output": None,
                },
            ]
        },
        "states": [
            {
                "task_id": "inspect",
                "status": "completed",
                "output": {"finding": "saved"},
                "error_code": None,
                "side_effects": [],
                "idempotency_key": "key-inspect",
                "invoked_tool_ids": ["read_text_file"],
            }
        ],
        "blackboard_results": {"inspect": {"finding": "saved"}},
    }

    class RecoveryStore:
        def __init__(self) -> None:
            self.snapshot = PlanRunSnapshot(
                plan_run_id="plan-1",
                turn_id="old-turn",
                session_id="conversation-1",
                runtime_host_id="host-1",
                goal="Prepare the requested report",
                state="interrupted",
                snapshot=plan_snapshot,
                created_at=datetime.now(UTC),
                updated_at=datetime.now(UTC),
            )
            self.updates = []

        async def get_plan_run(self, plan_run_id):
            return self.snapshot if plan_run_id == "plan-1" else None

        async def update_plan_run(self, plan_run_id, **values):
            self.updates.append((plan_run_id, values))

        async def create_plan_run(self, **values):
            raise AssertionError("Recovery must keep the original PlanRun.")

        async def list_recent_task_failures(self, **values):
            return ()

        async def list_completed_task_results(self, **values):
            return ()

        async def find_completed_task_result(self, **values):
            return None

        async def create_task_run(self, **values):
            pass

        async def finish_task_run(self, *args, **values):
            pass

    async def scenario():
        store = RecoveryStore()
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        planner = FakePlanner()
        executor = FakeTaskExecutor()
        requested = request(task_lifecycle=lifecycle)
        requested = replace(
            requested,
            request_context=replace(requested.request_context, plan_run_id="plan-1"),
        )
        orchestrator = OrchestratorPlanExecutor(
            planner,
            FakeValidator(),
            executor,
            FakeVerifier(),
            FakeReplanner(),
        )
        result = await orchestrator.execute(requested)
        return result, planner, executor, store

    result, planner, executor, store = asyncio.run(scenario())

    assert result.status is SkillExecutionStatus.COMPLETED
    assert planner.calls == 0
    assert [call.task.task_id for call in executor.calls] == ["summarize"]
    assert executor.calls[0].dependencies == {"inspect": {"finding": "saved"}}
    assert store.updates[-1][1]["state"] == "completed"


def test_parallel_task_result_is_checkpointed_before_sibling_finishes() -> None:
    class SnapshotStore:
        def __init__(self) -> None:
            self.plan_run = None
            self.fast_saved = asyncio.Event()
            self.snapshots = []

        async def create_plan_run(self, **values):
            self.plan_run = PlanRunSnapshot(
                plan_run_id=values["plan_run_id"],
                turn_id=values["turn_id"],
                session_id=values["session_id"],
                runtime_host_id="host-1",
                goal=values["goal"],
                state="running",
                snapshot=values["snapshot"],
                created_at=values["started_at"],
                updated_at=values["started_at"],
            )

        async def get_plan_run(self, plan_run_id):
            return self.plan_run

        async def update_plan_run(self, plan_run_id, **values):
            self.plan_run = replace(
                self.plan_run,
                state=values["state"],
                snapshot=values["snapshot"],
                updated_at=values["updated_at"],
            )

        async def list_recent_task_failures(self, **values):
            return ()

        async def list_completed_task_results(self, **values):
            return ()

        async def find_completed_task_result(self, **values):
            return None

        async def create_task_run(self, **values):
            pass

        async def finish_task_run(self, *args, **values):
            snapshot = values.get("plan_snapshot")
            if snapshot is not None:
                self.snapshots.append(snapshot)
                if any(
                    state["task_id"] == "fast" and state["status"] == "completed"
                    for state in snapshot["states"]
                ):
                    self.fast_saved.set()

    class ParallelExecutor:
        def __init__(self) -> None:
            self.slow_started = asyncio.Event()
            self.release_slow = asyncio.Event()

        async def execute_task(self, call):
            if call.task.task_id == "slow":
                self.slow_started.set()
                await self.release_slow.wait()
            return PlanTaskResult(True, output={"task": call.task.task_id})

    async def scenario():
        store = SnapshotStore()
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        task_executor = ParallelExecutor()
        plan = ExecutionPlan((task("fast"), task("slow")))
        orchestrator = OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_parallel_tasks=2,
        )
        running = asyncio.create_task(orchestrator.execute(request(task_lifecycle=lifecycle)))
        await task_executor.slow_started.wait()
        await asyncio.wait_for(store.fast_saved.wait(), timeout=1)
        intermediate = store.snapshots[-1]
        task_executor.release_slow.set()
        result = await running
        return result, intermediate

    result, intermediate = asyncio.run(scenario())

    assert result.status is SkillExecutionStatus.COMPLETED
    assert [state["task_id"] for state in intermediate["states"]] == ["fast"]


class FakePlanner:
    def __init__(self, *plans: ExecutionPlan) -> None:
        self.plans = list(plans)
        self.calls = 0
        self.blackboards = []

    async def create_plan(self, request, blackboard):
        self.calls += 1
        self.blackboards.append(blackboard)
        return self.plans.pop(0)


class FakeValidator:
    async def validate(self, request, plan, blackboard):
        return PlanValidation(True, "accepted")


class FakeTaskExecutor:
    def __init__(self, *, fail_first: bool = False) -> None:
        self.calls = []
        self.fail_first = fail_first

    async def execute_task(self, call):
        self.calls.append(call)
        if self.fail_first and len(self.calls) == 1:
            effect = SkillSideEffect(
                "write",
                SideEffectLevel.IDEMPOTENT,
                call.idempotency_key,
            )
            return PlanTaskResult(
                False,
                output={"partial": True},
                error_code="temporary_failure",
                side_effects=(effect,),
                idempotency_key=call.idempotency_key,
            )
        return PlanTaskResult(
            True,
            output={"task": call.task.task_id},
            idempotency_key=call.idempotency_key,
        )


class FakeTaskCacheApprovalProvider:
    def __init__(self, decision: TaskCacheDecision) -> None:
        self.decision = decision
        self.requests = []

    async def decide(self, request):
        self.requests.append(request)
        return self.decision


class FakeVerifier:
    def __init__(self, *results: PlanVerification) -> None:
        self.results = list(results) or [PlanVerification(True, "verified")]
        self.calls = 0

    async def verify(self, request, blackboard):
        self.calls += 1
        return self.results.pop(0)


class FakeReplanner:
    def __init__(self, *plans: ExecutionPlan) -> None:
        self.plans = list(plans)
        self.calls = []

    async def replan(self, request, failure_reason, blackboard):
        self.calls.append((failure_reason, blackboard))
        return self.plans.pop(0)


class TraceRecorder:
    def __init__(self) -> None:
        self.events: list[TraceEvent] = []

    def record(self, event: TraceEvent) -> None:
        self.events.append(event)


def execute(executor: OrchestratorPlanExecutor):
    return asyncio.run(executor.execute(request()))


def test_orchestrator_executes_dag_in_dependency_order_and_is_builtin_compatible() -> None:
    plan = ExecutionPlan((task("second", depends_on=("first",)), task("first")))
    task_executor = FakeTaskExecutor()
    executor = OrchestratorPlanExecutor(
        FakePlanner(plan), FakeValidator(), task_executor, FakeVerifier(), FakeReplanner()
    )

    result = execute(executor)

    assert result.status is SkillExecutionStatus.COMPLETED
    assert [call.task.task_id for call in task_executor.calls] == ["first", "second"]
    assert task_executor.calls[1].dependencies == {"first": {"task": "first"}}


def test_plan_clarification_stops_before_validation_or_task_execution() -> None:
    prompt = "请补充会议的具体日期和参会人邮箱。"
    task_executor = FakeTaskExecutor()
    verifier = FakeVerifier()
    executor = OrchestratorPlanExecutor(
        FakePlanner(ExecutionPlan((), clarification_prompt=prompt)),
        FakeValidator(),
        task_executor,
        verifier,
        FakeReplanner(),
    )

    result = execute(executor)

    assert result.status is SkillExecutionStatus.CLARIFICATION
    assert result.clarification_prompt == prompt
    assert task_executor.calls == []
    assert verifier.calls == 0


def test_replanner_can_turn_blocked_tool_task_into_user_clarification() -> None:
    prompt = "请补充三位参会人的邮箱和日历事件的具体日期。"
    initial = ExecutionPlan((task("schedule"),))

    class BlockedTaskExecutor:
        async def execute_task(self, call):
            return PlanTaskResult(False, error_code="tool_not_invoked")

    task_executor = BlockedTaskExecutor()
    verifier = FakeVerifier()
    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(initial),
            FakeValidator(),
            task_executor,
            verifier,
            FakeReplanner(ExecutionPlan((), clarification_prompt=prompt)),
            max_replans=1,
        )
    )

    assert result.status is SkillExecutionStatus.CLARIFICATION
    assert result.clarification_prompt == prompt
    assert verifier.calls == 0


def test_plan_task_trace_records_safe_lifecycle_metadata() -> None:
    plan = ExecutionPlan((task("first", description="private plan description"),))
    trace = TraceRecorder()
    parent = TraceContext()

    class PrivateOutputExecutor:
        async def execute_task(self, call):
            return PlanTaskResult(
                True,
                output={"private": "task output"},
                invoked_tool_ids=("read_text_file",),
                idempotency_key=call.idempotency_key,
            )

    executor = OrchestratorPlanExecutor(
        FakePlanner(plan),
        FakeValidator(),
        PrivateOutputExecutor(),
        FakeVerifier(),
        FakeReplanner(),
        trace_sink=trace,
    )

    with trace_context_scope(parent):
        result = execute(executor)

    assert result.status is SkillExecutionStatus.COMPLETED
    assert [event.name for event in trace.events] == ["plan.task", "plan.task"]
    started, completed = trace.events
    assert started.attributes == {
        "task_id": "first",
        "execution_type": "tool_task",
        "status": "started",
    }
    assert completed.attributes["status"] == "completed"
    assert completed.attributes["invoked_tool_count"] == 1
    assert '"side_effect_level":"unknown"' in completed.attributes["tool_usage"]
    assert "duration_ms" in completed.attributes
    assert started.context.trace_id == parent.trace_id
    assert started.context.parent_span_id == parent.span_id
    assert completed.context.span_id == started.context.span_id
    assert "private plan description" not in str(trace.events)
    assert "task output" not in str(trace.events)


def test_successful_task_persists_tool_usage_and_confirmation_decisions(tmp_path) -> None:
    class ConfirmingProvider:
        def __init__(self) -> None:
            self.requests: list[ConfirmationRequest] = []

        async def confirm(self, request: ConfirmationRequest) -> ConfirmationDecision:
            self.requests.append(request)
            return ConfirmationDecision.APPROVED

    class ConfirmingExecutor:
        async def execute_task(self, call):
            decision = await call.request.request_context.confirmation_provider.confirm(
                ConfirmationRequest("confirm-1", "write_text_file", "private path and content")
            )
            assert decision is ConfirmationDecision.APPROVED
            return PlanTaskResult(
                True,
                output={"written": True},
                invoked_tool_ids=("write_text_file",),
                tool_usage=(PlanTaskToolUsage("write_text_file", 1, "irreversible"),),
                idempotency_key=call.idempotency_key,
            )

    async def scenario():
        database_path = tmp_path / "runtime.sqlite3"
        turns = SQLiteTurnStore(database_path)
        await turns.initialize()
        now = datetime.now(UTC)
        await turns.register_host("host-1", now=now, lease_expires_at=now + timedelta(minutes=1))
        store = SQLiteTaskStore(database_path)
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        confirmation = ConfirmingProvider()
        trace = TraceRecorder()
        current_request = request(task_lifecycle=lifecycle)
        current_request = replace(
            current_request,
            request_context=replace(
                current_request.request_context,
                confirmation_provider=confirmation,
            ),
        )
        executor = OrchestratorPlanExecutor(
            FakePlanner(ExecutionPlan((task("write_report"),))),
            FakeValidator(),
            ConfirmingExecutor(),
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
            trace_sink=trace,
        )
        result = await executor.execute(current_request)
        stored = await store.list_completed_task_results(
            session_id="conversation-1", exclude_turn_id="next-turn", limit=32
        )
        events = [event for event in trace.events if event.name == "plan.task"]
        return result, confirmation, stored, events

    result, confirmation, stored, events = asyncio.run(scenario())
    assert result.status is SkillExecutionStatus.COMPLETED
    assert len(confirmation.requests) == 1
    assert len(stored) == 1
    assert stored[0].execution_summary is not None
    assert stored[0].execution_summary.tools == (
        PlanTaskToolUsage("write_text_file", 1, "irreversible"),
    )
    assert stored[0].execution_summary.confirmation_decisions == ("approved",)
    completed = next(event for event in events if event.attributes["status"] == "completed")
    assert '"side_effect_level":"irreversible"' in completed.attributes["tool_usage"]
    assert '"approved"' in completed.attributes["confirmation_decisions"]
    assert "private path and content" not in str(events)


def test_independent_plan_tasks_run_concurrently_and_join_after_dependencies() -> None:
    plan = ExecutionPlan(
        (
            task("join", depends_on=("alpha", "beta")),
            task("alpha"),
            task("beta"),
        )
    )

    class ConcurrentExecutor:
        def __init__(self) -> None:
            self.active = 0
            self.maximum_active = 0
            self.started_roots: set[str] = set()
            self.roots_started_together = asyncio.Event()
            self.calls = []

        async def execute_task(self, call):
            self.calls.append(call)
            if call.task.task_id in {"alpha", "beta"}:
                self.active += 1
                self.maximum_active = max(self.maximum_active, self.active)
                self.started_roots.add(call.task.task_id)
                if self.started_roots == {"alpha", "beta"}:
                    self.roots_started_together.set()
                await asyncio.wait_for(self.roots_started_together.wait(), timeout=1)
                self.active -= 1
            else:
                assert call.dependencies == {
                    "alpha": {"task": "alpha"},
                    "beta": {"task": "beta"},
                }
            return PlanTaskResult(
                True,
                output={"task": call.task.task_id},
                idempotency_key=call.idempotency_key,
            )

    task_executor = ConcurrentExecutor()
    executor = OrchestratorPlanExecutor(
        FakePlanner(plan),
        FakeValidator(),
        task_executor,
        FakeVerifier(),
        FakeReplanner(),
    )

    result = execute(executor)

    assert result.status is SkillExecutionStatus.COMPLETED
    assert task_executor.maximum_active == 2
    assert [call.task.task_id for call in task_executor.calls] == ["alpha", "beta", "join"]


def test_plan_reasoning_overage_blocks_queued_model_and_dependent_tool_tasks() -> None:
    plan = ExecutionPlan(
        (
            PlanTask("reason-a", "Reason A", PlanExecutionType.REASONING_TASK),
            PlanTask("reason-b", "Reason B", PlanExecutionType.REASONING_TASK),
            task("follow-up", depends_on=("reason-a", "reason-b")),
        )
    )

    class OverreportingModel:
        def __init__(self) -> None:
            self.requests: list[ModelRequest] = []

        async def complete(self, model_request: ModelRequest) -> ModelResponse:
            self.requests.append(model_request)
            return ModelResponse(
                text="reasoned",
                token_usage=ModelTokenUsage(input_tokens=4, output_tokens=2, total_tokens=6),
            )

    class BudgetedTaskExecutor:
        def __init__(self, model: OverreportingModel) -> None:
            self.model = model
            self.tool_calls: list[str] = []

        async def execute_task(self, call):
            if call.task.execution_type is PlanExecutionType.REASONING_TASK:
                await complete_with_budget(
                    self.model,
                    ModelRequest(messages=(ModelMessage(ModelRole.USER, call.task.description),)),
                    call.request.request_context.budget,
                )
            else:
                self.tool_calls.append(call.task.task_id)
            return PlanTaskResult(True, output={"task": call.task.task_id})

    model = OverreportingModel()
    task_executor = BudgetedTaskExecutor(model)
    executor = OrchestratorPlanExecutor(
        FakePlanner(plan), FakeValidator(), task_executor, FakeVerifier(), FakeReplanner()
    )

    result = asyncio.run(executor.execute(request(total_tokens=10)))

    assert result.status is SkillExecutionStatus.FAILED
    assert len(model.requests) == 2
    assert [item.max_output_tokens for item in model.requests] == [10, 4]
    assert task_executor.tool_calls == []


def test_plan_parallelism_respects_configured_concurrency_limit() -> None:
    plan = ExecutionPlan(tuple(task(f"task-{index}") for index in range(5)))

    class BoundedExecutor:
        def __init__(self) -> None:
            self.active = 0
            self.maximum_active = 0

        async def execute_task(self, call):
            self.active += 1
            self.maximum_active = max(self.maximum_active, self.active)
            await asyncio.sleep(0.01)
            self.active -= 1
            return PlanTaskResult(
                True, output=call.task.task_id, idempotency_key=call.idempotency_key
            )

    task_executor = BoundedExecutor()
    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_parallel_tasks=2,
        )
    )

    assert result.status is SkillExecutionStatus.COMPLETED
    assert task_executor.maximum_active == 2


def test_parallel_wave_finishes_independent_tasks_and_preserves_failure_state() -> None:
    plan = ExecutionPlan((task("alpha"), task("beta")))

    class PartiallyFailingExecutor:
        def __init__(self) -> None:
            self.completed: set[str] = set()

        async def execute_task(self, call):
            await asyncio.sleep(0)
            if call.task.task_id == "alpha":
                self.completed.add("alpha")
                return PlanTaskResult(False, error_code="alpha_failed")
            self.completed.add("beta")
            return PlanTaskResult(
                True,
                output={"task": "beta"},
                idempotency_key=call.idempotency_key,
            )

    task_executor = PartiallyFailingExecutor()
    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
    )

    assert result.status is SkillExecutionStatus.FAILED
    assert task_executor.completed == {"alpha", "beta"}
    assert result.output["task_results"] == {"beta": {"task": "beta"}}
    assert [state["status"] for state in result.output["task_states"]] == ["failed", "completed"]


def test_cancelling_plan_cleans_up_concurrent_sibling_tasks() -> None:
    plan = ExecutionPlan((task("alpha"), task("beta")))
    trace = TraceRecorder()

    class BlockingExecutor:
        def __init__(self) -> None:
            self.started: set[str] = set()
            self.both_started = asyncio.Event()
            self.cancelled: set[str] = set()

        async def execute_task(self, call):
            task_id = call.task.task_id
            self.started.add(task_id)
            if self.started == {"alpha", "beta"}:
                self.both_started.set()
            try:
                await self.both_started.wait()
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                self.cancelled.add(task_id)
                raise

    async def scenario() -> None:
        task_executor = BlockingExecutor()
        executor = OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            trace_sink=trace,
        )
        running = asyncio.create_task(executor.execute(request()))
        await asyncio.wait_for(task_executor.both_started.wait(), timeout=1)
        running.cancel()
        try:
            await running
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("Plan cancellation should propagate to its caller.")
        assert task_executor.cancelled == {"alpha", "beta"}
        interrupted = [
            event for event in trace.events if event.attributes.get("status") == "interrupted"
        ]
        assert {event.attributes["task_id"] for event in interrupted} == {"alpha", "beta"}
        assert all(event.attributes["outcome_uncertain"] for event in interrupted)

    asyncio.run(scenario())


def test_cancelling_plan_compensates_completed_effects_and_reports_inflight_task() -> None:
    plan = ExecutionPlan((task("alpha"), task("beta")))
    both_started = asyncio.Event()
    alpha_completed = asyncio.Event()
    compensated: list[str] = []

    class PartiallyCompletedExecutor:
        def __init__(self) -> None:
            self.started: set[str] = set()

        async def execute_task(self, call):
            task_id = call.task.task_id
            self.started.add(task_id)
            if self.started == {"alpha", "beta"}:
                both_started.set()
            await both_started.wait()
            if task_id == "alpha":
                effect = SkillSideEffect(
                    "write",
                    SideEffectLevel.REVERSIBLE,
                    call.idempotency_key,
                    compensation_handle="undo-alpha",
                )
                alpha_completed.set()
                return PlanTaskResult(
                    True,
                    output={"changed": True},
                    side_effects=(effect,),
                    idempotency_key=call.idempotency_key,
                )
            await asyncio.Event().wait()

    async def compensate(call):
        compensated.append(call.compensation_handle)

    async def scenario() -> ExecutionCancelled:
        task_executor = PartiallyCompletedExecutor()
        compensations = CompensationRegistry()
        compensations.register("write", compensate)
        executor = OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            compensation_registry=compensations,
        )
        running = asyncio.create_task(executor.execute(request()))
        await asyncio.wait_for(alpha_completed.wait(), timeout=1)
        await asyncio.sleep(0)
        running.cancel()
        try:
            await running
        except ExecutionCancelled as error:
            return error
        raise AssertionError("Cancellation should carry a compensation snapshot.")

    cancellation = asyncio.run(scenario())

    assert compensated == ["undo-alpha"]
    assert cancellation.snapshot.scope == "builtin/orchestrator_plan"
    assert cancellation.snapshot.uncertain_operations == ("beta",)
    assert cancellation.snapshot.compensation_records[0].status is CompensationStatus.COMPLETED


def test_orchestrator_rejects_missing_dependencies_and_cycles() -> None:
    missing = ExecutionPlan((task("first", depends_on=("absent",)),))
    cycle = ExecutionPlan(
        (task("first", depends_on=("second",)), task("second", depends_on=("first",)))
    )

    for plan in (missing, cycle):
        task_executor = FakeTaskExecutor()
        executor = OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
        result = execute(executor)
        assert result.status is SkillExecutionStatus.FAILED
        assert result.output["error_code"] == "invalid_plan"
        assert task_executor.calls == []


def test_orchestrator_preserves_completed_results_and_effects_on_failure() -> None:
    plan = ExecutionPlan((task("first"), task("second", depends_on=("first",))))
    task_executor = FakeTaskExecutor(fail_first=False)

    class FailSecond(FakeTaskExecutor):
        async def execute_task(self, call):
            self.calls.append(call)
            if call.task.task_id == "second":
                effect = SkillSideEffect("write", SideEffectLevel.IDEMPOTENT, call.idempotency_key)
                return PlanTaskResult(
                    False,
                    error_code="failed_after_write",
                    side_effects=(effect,),
                    invoked_tool_ids=("local::write",),
                )
            return PlanTaskResult(True, output={"ok": 1}, idempotency_key=call.idempotency_key)

    task_executor = FailSecond()
    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
    )

    assert result.status is SkillExecutionStatus.FAILED
    assert result.output["task_results"] == {"first": {"ok": 1}}
    assert result.output["task_states"][1]["error_code"] == "failed_after_write"
    assert result.output["side_effects"][0]["level"] == "idempotent"
    assert result.output["task_states"][1]["invoked_tool_ids"] == ["local::write"]


def test_replan_does_not_repeat_completed_equivalent_task_and_limits_attempts() -> None:
    initial = ExecutionPlan((task("first", description="collect data"),))
    replanned = ExecutionPlan(
        (task("renamed", description="Collect   data"), task("final", depends_on=("renamed",)))
    )
    task_executor = FakeTaskExecutor()
    verifier = FakeVerifier(
        PlanVerification(False, "needs_revision"), PlanVerification(True, "verified")
    )
    replanner = FakeReplanner(replanned)
    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(initial), FakeValidator(), task_executor, verifier, replanner, max_replans=1
        )
    )

    assert result.status is SkillExecutionStatus.COMPLETED
    assert [call.task.task_id for call in task_executor.calls] == ["first", "final"]
    reused_state = next(
        state for state in task_executor.calls[1].blackboard.states if state.task_id == "renamed"
    )
    assert task_executor.calls[0].idempotency_key == reused_state.idempotency_key
    assert len(replanner.calls) == 1


def test_orchestrator_reuses_one_read_cache_across_replans_and_new_one_per_run() -> None:
    class RecordingExecutor:
        def __init__(self) -> None:
            self.calls = []

        async def execute_task(self, call):
            self.calls.append(call)
            if len(self.calls) == 1:
                return PlanTaskResult(
                    False,
                    error_code="temporary_failure",
                    idempotency_key=call.idempotency_key,
                )
            return PlanTaskResult(
                True,
                output={"task": call.task.task_id},
                idempotency_key=call.idempotency_key,
            )

    planner = FakePlanner(ExecutionPlan((task("initial"),)))
    replanner = FakeReplanner(ExecutionPlan((task("replanned"),)))
    task_executor = RecordingExecutor()
    executor = OrchestratorPlanExecutor(
        planner,
        FakeValidator(),
        task_executor,
        FakeVerifier(PlanVerification(True, "verified"), PlanVerification(True, "verified")),
        replanner,
        max_replans=1,
    )

    first = asyncio.run(executor.execute(request(request_id="first-plan")))
    planner.plans.append(ExecutionPlan((task("next-request"),)))
    second = asyncio.run(executor.execute(request(request_id="second-plan")))

    assert first.status is SkillExecutionStatus.COMPLETED
    assert second.status is SkillExecutionStatus.COMPLETED
    caches = [getattr(call, "read_result_cache", None) for call in task_executor.calls]
    assert caches[0] is not None
    assert caches[0] is caches[1]
    assert caches[2] is not caches[0]


def test_same_failed_task_is_not_retried_after_replan() -> None:
    plan = ExecutionPlan((task("write", input={"destination": "report.txt"}),))
    replanner = FakeReplanner(plan)
    task_executor = FakeTaskExecutor(fail_first=True)
    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            replanner,
            max_replans=1,
        )
    )

    assert result.status is SkillExecutionStatus.FAILED
    assert len(task_executor.calls) == 1
    assert result.output["error_code"] == "repeated_failed_task_without_new_information"
    assert result.output["side_effects"]


def test_validator_and_verifier_exceptions_fail_closed_with_state() -> None:
    plan = ExecutionPlan((task("first"),))

    class BrokenValidator:
        async def validate(self, request, plan, blackboard):
            raise RuntimeError("validator unavailable")

    invalid = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            BrokenValidator(),
            FakeTaskExecutor(),
            FakeVerifier(),
            FakeReplanner(),
        )
    )
    assert invalid.status is SkillExecutionStatus.FAILED
    assert invalid.output["error_code"] == "validator_RuntimeError"
    assert invalid.output["task_states"] == []

    class BrokenVerifier:
        async def verify(self, request, blackboard):
            raise RuntimeError("verifier unavailable")

    verified = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            FakeTaskExecutor(),
            BrokenVerifier(),
            FakeReplanner(),
        )
    )
    assert verified.status is SkillExecutionStatus.FAILED
    assert verified.output["error_code"] == "verifier_RuntimeError"
    assert verified.output["task_results"] == {"first": {"task": "first"}}


def test_orchestrator_returns_failure_snapshot_when_planner_fails() -> None:
    class BrokenPlanner:
        async def create_plan(self, request, blackboard):
            raise RuntimeError("planner unavailable")

    result = execute(
        OrchestratorPlanExecutor(
            BrokenPlanner(), FakeValidator(), FakeTaskExecutor(), FakeVerifier(), FakeReplanner()
        )
    )

    assert result.status is SkillExecutionStatus.FAILED
    assert result.output["error_code"] == "planner_RuntimeError"
    assert result.output["task_states"] == []


def test_replan_failure_preserves_failure_state() -> None:
    plan = ExecutionPlan((task("first"),))

    class BrokenReplanner:
        async def replan(self, request, failure_reason, blackboard):
            raise RuntimeError("cannot replan")

    result = execute(
        OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            FakeTaskExecutor(),
            FakeVerifier(PlanVerification(False, "verification_failed")),
            BrokenReplanner(),
        )
    )

    assert result.status is SkillExecutionStatus.FAILED
    assert result.output["error_code"] == "replanner_RuntimeError"
    assert result.output["task_results"] == {"first": {"task": "first"}}


def test_plan_task_attempts_persist_status_without_reusing_run_ids(tmp_path) -> None:
    async def scenario():
        database_path = tmp_path / "runtime.sqlite3"
        turns = SQLiteTurnStore(database_path)
        await turns.initialize()
        now = datetime.now(UTC)
        await turns.register_host(
            "host-1",
            now=now,
            lease_expires_at=now + timedelta(seconds=30),
        )
        store = SQLiteTaskStore(database_path)
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        plan = ExecutionPlan((task("summarize"),))

        failed_executor = FakeTaskExecutor(fail_first=True)
        failed = await OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            failed_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        ).execute(request(task_lifecycle=lifecycle))
        completed = await OrchestratorPlanExecutor(
            FakePlanner(plan),
            FakeValidator(),
            FakeTaskExecutor(),
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        ).execute(request(task_lifecycle=lifecycle))
        return failed, completed, await store.list_task_runs()

    failed, completed, records = asyncio.run(scenario())

    assert failed.status is SkillExecutionStatus.FAILED
    assert completed.status is SkillExecutionStatus.COMPLETED
    assert [record.state for record in records] == ["failed", "completed"]
    assert records[0].task_id == records[1].task_id == "summarize"
    assert records[0].task_run_id != records[1].task_run_id


def test_new_turn_without_cache_approval_provider_stops_without_reuse_or_execution(
    tmp_path,
) -> None:
    async def scenario():
        database_path = tmp_path / "runtime.sqlite3"
        turns = SQLiteTurnStore(database_path)
        await turns.initialize()
        now = datetime.now(UTC)
        await turns.register_host(
            "host-1",
            now=now,
            lease_expires_at=now + timedelta(seconds=30),
        )
        store = SQLiteTaskStore(database_path)
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")

        first = OrchestratorPlanExecutor(
            FakePlanner(ExecutionPlan((task("inspect"),))),
            FakeValidator(),
            FakeTaskExecutor(),
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
        await first.execute(
            request(task_lifecycle=lifecycle, request_id="turn-1", session_id="session-1")
        )

        second_planner = FakePlanner(ExecutionPlan((task("inspect"),)))
        second_executor = FakeTaskExecutor()
        second = OrchestratorPlanExecutor(
            second_planner,
            FakeValidator(),
            second_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
        result = await second.execute(
            request(task_lifecycle=lifecycle, request_id="turn-2", session_id="session-1")
        )
        return result, second_planner.blackboards[0], second_executor, await store.list_task_runs()

    result, board, task_executor, task_runs = asyncio.run(scenario())

    assert board.states == ()
    assert board.prior_failed_tasks == ()
    assert task_executor.calls == []
    assert result.status is SkillExecutionStatus.CLARIFICATION
    assert len(task_runs) == 1


def test_new_plan_gets_only_prior_session_results_and_does_not_complete_tasks_from_them(
    tmp_path,
) -> None:
    async def scenario():
        database_path = tmp_path / "runtime.sqlite3"
        turns = SQLiteTurnStore(database_path)
        await turns.initialize()
        now = datetime.now(UTC)
        await turns.register_host(
            "host-1",
            now=now,
            lease_expires_at=now + timedelta(minutes=1),
        )
        store = SQLiteTaskStore(database_path)
        for index, task_id, turn_id, session_id in (
            (1, "prior-task", "turn-prior", "session-1"),
            (2, "same-turn-task", "turn-current", "session-1"),
            (3, "other-session-task", "turn-other", "session-2"),
        ):
            run_id = f"run-{index}"
            started_at = now + timedelta(seconds=index)
            await store.create_task_run(
                task_run_id=run_id,
                task_id=task_id,
                turn_id=turn_id,
                session_id=session_id,
                runtime_host_id="host-1",
                started_at=started_at,
            )
            await store.finish_task_run(
                run_id,
                runtime_host_id="host-1",
                state="completed",
                finished_at=started_at + timedelta(seconds=1),
                completed_result=CompletedPlanTaskResult(
                    task_fingerprint=f"v1:{index:064x}",
                    description=f"Result for {task_id}",
                    input={},
                    depends_on=(),
                    output={"task": task_id},
                ),
            )
        lifecycle = TaskLifecycleManager(
            store=store,
            runtime_host_id="host-1",
            result_history_limit=8,
            result_history_max_chars=4096,
        )
        planner = FakePlanner(ExecutionPlan((task("new-task"),)))
        task_executor = FakeTaskExecutor()
        result = await OrchestratorPlanExecutor(
            planner,
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        ).execute(
            request(task_lifecycle=lifecycle, request_id="turn-current", session_id="session-1")
        )
        return result, planner, task_executor

    result, planner, task_executor = asyncio.run(scenario())

    assert result.status is SkillExecutionStatus.COMPLETED
    planner_board = planner.blackboards[0]
    assert [result.task_id for result in planner_board.prior_results] == ["prior-task"]
    assert planner_board.results == {}
    assert len(task_executor.calls) == 1
    assert task_executor.calls[0].blackboard.prior_results == ()
    assert task_executor.calls[0].blackboard.results == {}


@pytest.mark.parametrize(
    ("decision", "expected_task_calls", "expected_task_runs"),
    [
        (TaskCacheDecision.REUSE, 1, 2),
        (TaskCacheDecision.EXECUTE, 2, 3),
    ],
)
def test_matching_successful_task_obeys_explicit_user_decision(
    tmp_path, decision, expected_task_calls, expected_task_runs
) -> None:
    async def scenario():
        database_path = tmp_path / "runtime.sqlite3"
        turns = SQLiteTurnStore(database_path)
        await turns.initialize()
        now = datetime.now(UTC)
        await turns.register_host("host-1", now=now, lease_expires_at=now + timedelta(minutes=2))
        store = SQLiteTaskStore(database_path)
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        first = OrchestratorPlanExecutor(
            FakePlanner(ExecutionPlan((task("inspect"),))),
            FakeValidator(),
            FakeTaskExecutor(),
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
        await first.execute(
            request(task_lifecycle=lifecycle, request_id="turn-1", session_id="session-1")
        )

        approval = FakeTaskCacheApprovalProvider(decision)
        trace = TraceRecorder()
        task_executor = FakeTaskExecutor()
        second = OrchestratorPlanExecutor(
            FakePlanner(
                ExecutionPlan((task("inspect"), task("summarize", depends_on=("inspect",))))
            ),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
            trace_sink=trace,
        )
        result = await second.execute(
            request(
                task_lifecycle=lifecycle,
                request_id="turn-2",
                session_id="session-1",
                task_cache_approval_provider=approval,
            )
        )
        return result, approval, task_executor, await store.list_task_runs(), trace

    result, approval, task_executor, task_runs, trace = asyncio.run(scenario())
    assert result.status is SkillExecutionStatus.COMPLETED
    assert result.output["task_results"] == {
        "inspect": {"task": "inspect"},
        "summarize": {"task": "summarize"},
    }
    assert len(approval.requests) == 1
    assert approval.requests[0].output == {"task": "inspect"}
    assert len(task_executor.calls) == expected_task_calls
    assert len(task_runs) == expected_task_runs
    summarize_call = next(call for call in task_executor.calls if call.task.task_id == "summarize")
    assert summarize_call.dependencies == {"inspect": {"task": "inspect"}}
    events = [event for event in trace.events if event.name == "plan.task"]
    assert any(event.attributes["status"] == "cache_candidate" for event in events)
    if decision is TaskCacheDecision.REUSE:
        chosen = next(event for event in events if event.attributes["status"] == "cache_reused")
        assert chosen.attributes["cache_decision"] == "reuse"
        assert "source_task_run_id" in chosen.attributes
    else:
        chosen = next(event for event in events if event.attributes["status"] == "cache_ignored")
        assert chosen.attributes["cache_decision"] == "execute"
    assert "output" not in chosen.attributes


def test_uncertain_remote_outcome_is_not_a_planner_failure_reference(tmp_path) -> None:
    class UnknownOutcomeExecutor:
        async def execute_task(self, call):
            del call
            raise RemoteToolOutcomeUnknownError("remote result is uncertain")

    async def scenario():
        database_path = tmp_path / "runtime.sqlite3"
        turns = SQLiteTurnStore(database_path)
        await turns.initialize()
        now = datetime.now(UTC)
        await turns.register_host("host-1", now=now, lease_expires_at=now + timedelta(minutes=2))
        store = SQLiteTaskStore(database_path)
        lifecycle = TaskLifecycleManager(store=store, runtime_host_id="host-1")
        verifier = FakeVerifier()
        replanner = FakeReplanner()
        executor = OrchestratorPlanExecutor(
            FakePlanner(ExecutionPlan((task("remote_call"),))),
            FakeValidator(),
            UnknownOutcomeExecutor(),
            verifier,
            replanner,
            max_replans=2,
        )
        result = await executor.execute(
            request(task_lifecycle=lifecycle, request_id="turn-uncertain", session_id="session-1")
        )
        failures = await store.list_recent_task_failures(
            session_id="session-1", exclude_turn_id="turn-next", limit=16
        )
        return result, failures, verifier, replanner

    result, failures, verifier, replanner = asyncio.run(scenario())
    assert result.status is SkillExecutionStatus.FAILED
    assert result.output["error_code"] == "remote_tool_outcome_unknown"
    assert failures == ()
    assert verifier.calls == 0
    assert replanner.calls == []


def test_plan_does_not_call_task_executor_when_task_start_write_fails() -> None:
    class FailingTaskStore:
        async def create_plan_run(self, **kwargs):
            del kwargs

        async def get_plan_run(self, plan_run_id):
            del plan_run_id
            return None

        async def update_plan_run(self, plan_run_id, **kwargs):
            del plan_run_id, kwargs

        async def find_completed_task_result(self, **kwargs):
            del kwargs
            return None

        async def list_recent_task_failures(self, **kwargs):
            del kwargs
            return ()

        async def list_completed_task_results(self, **kwargs):
            del kwargs
            return ()

        async def create_task_run(self, **kwargs) -> None:
            del kwargs
            raise OSError("task store unavailable")

    async def scenario():
        task_executor = FakeTaskExecutor()
        lifecycle = TaskLifecycleManager(store=FailingTaskStore(), runtime_host_id="host-1")
        executor = OrchestratorPlanExecutor(
            FakePlanner(ExecutionPlan((task("read_source"),))),
            FakeValidator(),
            task_executor,
            FakeVerifier(),
            FakeReplanner(),
            max_replans=0,
        )
        with pytest.raises(OSError, match="task store unavailable"):
            await executor.execute(request(task_lifecycle=lifecycle))
        return task_executor

    task_executor = asyncio.run(scenario())
    assert task_executor.calls == []
