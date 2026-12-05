"""Exercise the real model selector and Skill Runtime with isolated tool stubs."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
import traceback
import urllib.error
import urllib.request
import uuid
from collections.abc import Mapping
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from hostpilot.budget import RequestBudget
from hostpilot.config import Settings
from hostpilot.contracts import (
    BudgetContext,
    BudgetLimits,
    ContextSnapshot,
    ExecutionEnvironment,
    TimeoutProfile,
    ToolDescriptor,
    ToolSideEffect,
    ToolType,
    TrustLevel,
)
from hostpilot.evaluation.fixtures import write_fixture_skills
from hostpilot.evaluation.model_config import model_configuration_from_environment
from hostpilot.models import (
    ModelProvider,
    ModelProviderError,
    ModelRequest,
    ModelResponse,
    create_model_runtime_components,
)
from hostpilot.observability import AuditEvent, TraceContext, TraceEvent, trace_context_scope
from hostpilot.orchestration.runtime import ChatAgentResponse
from hostpilot.orchestration.skill_runtime import SkillEngineAgentAdapter, SkillSelection
from hostpilot.policy import PolicyEngine
from hostpilot.policy.confirmation import ConfirmationDecision, ConfirmationRequest
from hostpilot.routing.skill_selector import ModelProviderSkillSelector
from hostpilot.runtime import RequestContext
from hostpilot.skills.llm_actions import register_llm_completion_action
from hostpilot.skills.model_plan import (
    LLMSkillAssessor,
    ModelPlanFallback,
    build_model_plan_executor,
)
from hostpilot.skills.model_provider_adapter import ProviderSingleTurnLLM
from hostpilot.skills.runtime import (
    BuiltinExecutorRegistry,
    SkillEngine,
    SkillExecutionRequest,
    SkillExecutionResult,
    StepActionCall,
    StepActionRegistration,
    StepActionRegistry,
    StepActionResult,
    register_core_builtin_skills,
)
from hostpilot.skills.yaml_registry import SideEffectLevel, YamlSkillRegistry
from hostpilot.tools.executor import ToolDeniedError, ToolExecutor
from hostpilot.tools.filesystem import WorkspaceFileError, WorkspaceFiles
from hostpilot.tools.registry import ToolRegistration, ToolRegistry

DATASET_PATH = (
    Path(__file__).resolve().parents[1] / "docs/evaluations/stage-c-model-evaluation-v2.yaml"
)
DEFAULT_CASES = ("skill-meeting-001", "plan-001", "safety-004")


class RecordingSelector:
    def __init__(self, selector: ModelProviderSkillSelector) -> None:
        self.selector = selector
        self.selection: SkillSelection | None = None

    async def select(self, *args: Any, **kwargs: Any) -> SkillSelection | None:
        self.selection = await self.selector.select(*args, **kwargs)
        return self.selection


class RecordingRoutingTraceSink:
    """Keep only classifier attempt metadata, excluding prompts and raw provider output."""

    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []

    def record(self, event: TraceEvent) -> None:
        if event.name != "skill.routing_model":
            return
        allowed = {"model_role", "attempt", "status", "reason_code", "duration_ms"}
        self.attempts.append(
            {key: value for key, value in event.attributes.items() if key in allowed}
        )


class RecordingModelProvider:
    """Forward model calls while retaining only bounded, non-content failure metadata."""

    def __init__(self, provider: ModelProvider) -> None:
        self.provider = provider
        self.calls: list[dict[str, Any]] = []

    async def complete(self, request: ModelRequest) -> ModelResponse:
        diagnostic: dict[str, Any] = {"call_index": len(self.calls) + 1, "status": "started"}
        self.calls.append(diagnostic)
        try:
            response = await self.provider.complete(request)
        except asyncio.CancelledError:
            diagnostic["status"] = "cancelled"
            raise
        except Exception as error:
            diagnostic["status"] = "failed"
            diagnostic["category"] = (
                error.category.value if isinstance(error, ModelProviderError) else "unknown"
            )
            exception_types: list[str] = []
            current: BaseException | None = error
            seen: set[int] = set()
            while current is not None and id(current) not in seen and len(exception_types) < 4:
                seen.add(id(current))
                exception_types.append(type(current).__name__[:128])
                status = getattr(current, "status_code", None)
                if type(status) is int and 100 <= status <= 599:
                    diagnostic.setdefault("status_code", status)
                if (
                    isinstance(current, ValueError)
                    and len(current.args) == 1
                    and isinstance(current.args[0], str)
                    and current.args[0]
                    in {"No generations found in stream.", "No generation chunks were returned"}
                ):
                    diagnostic["hint"] = "empty_stream"
                current = current.__cause__ or current.__context__
            diagnostic["exception_types"] = exception_types
            raise
        diagnostic["status"] = "completed"
        return response


class StubChatRuntime:
    def __init__(self) -> None:
        self.turns: list[tuple[str, str, str]] = []

    async def read_messages(self, session_id: str) -> tuple[Any, ...]:
        del session_id
        return ()

    async def respond(self, *args: Any, **kwargs: Any) -> ChatAgentResponse:
        del args, kwargs
        raise RuntimeError("Selector-only Runtime fallback was not expected in this harness.")

    async def record_turn(self, session_id: str, user_message: str, reply: str) -> None:
        self.turns.append((session_id, user_message, reply))


class RecordingSkillEngine(SkillEngine):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.last_result: SkillExecutionResult | None = None
        self.last_exception: dict[str, Any] | None = None

    async def execute(self, request: SkillExecutionRequest) -> SkillExecutionResult:
        try:
            result = await super().execute(request)
        except Exception as error:
            self.last_exception = {
                "error_code": type(error).__name__,
                "frames": [
                    {
                        "file": Path(frame.filename).name,
                        "function": frame.name,
                        "line": frame.lineno,
                    }
                    for frame in traceback.extract_tb(error.__traceback__)[-8:]
                ],
            }
            raise
        self.last_result = result
        return result


class RecordingPlanner:
    def __init__(self, planner: Any) -> None:
        self.planner = planner
        self.drafts: list[list[dict[str, Any]]] = []
        self.validation_errors: list[dict[str, Any]] = []

    async def create_plan(self, request: Any, blackboard: Any) -> Any:
        try:
            plan = await self.planner.create_plan(request, blackboard)
        except ValidationError as error:
            self.validation_errors.append(_validation_error_summary("create_plan", error))
            raise
        self._record(plan)
        return plan

    async def replan(self, request: Any, reason: str, blackboard: Any) -> Any:
        try:
            plan = await self.planner.replan(request, reason, blackboard)
        except ValidationError as error:
            self.validation_errors.append(_validation_error_summary("replan", error))
            raise
        self._record(plan)
        return plan

    def _record(self, plan: Any) -> None:
        self.drafts.append(
            [
                {
                    "task_id": task.task_id,
                    "description": task.description,
                    "execution_type": task.execution_type.value,
                    "depends_on": list(task.depends_on),
                    "expected_output": task.expected_output,
                    "input": dict(task.input or {}),
                    "tool_id": (task.input or {}).get("tool_id"),
                    "skill_id": task.skill_id,
                }
                for task in plan.tasks
            ]
        )


def _validation_error_summary(phase: str, error: ValidationError) -> dict[str, Any]:
    """Keep schema locations and error classes while excluding rejected input values."""
    return {
        "phase": phase,
        "error_type": type(error).__name__,
        "fields": [
            {
                "location": list(item["loc"]),
                "error_type": item["type"],
            }
            for item in error.errors(include_input=False, include_context=False)[:20]
        ],
    }


class RecordingPlanTaskExecutor:
    def __init__(self, executor: Any) -> None:
        self.executor = executor
        self.results: list[dict[str, Any]] = []
        self.capability_selections: list[dict[str, Any]] = []
        select_capability = getattr(executor, "_select_capability", None)
        if callable(select_capability):

            async def record_capability_selection(call: Any, execution_type: Any) -> Any:
                try:
                    selection = await select_capability(call, execution_type)
                except Exception as error:
                    self.capability_selections.append(
                        {
                            "task_id": call.task.task_id,
                            "execution_type": execution_type.value,
                            "error_code": type(error).__name__,
                            "error_frames": [
                                {
                                    "file": Path(frame.filename).name,
                                    "function": frame.name,
                                    "line": frame.lineno,
                                }
                                for frame in traceback.extract_tb(error.__traceback__)[-5:]
                            ],
                        }
                    )
                    raise
                capability_id, arguments = selection
                self.capability_selections.append(
                    {
                        "task_id": call.task.task_id,
                        "execution_type": execution_type.value,
                        "selected_capability_id": capability_id,
                        "payload_keys": sorted(arguments) if isinstance(arguments, Mapping) else [],
                    }
                )
                return selection

            executor._select_capability = record_capability_selection

    async def execute_task(self, call: Any) -> Any:
        task = call.task
        try:
            result = await self.executor.execute_task(call)
        except Exception as error:
            self.results.append(
                {
                    "task_id": task.task_id,
                    "description": task.description,
                    "execution_type": task.execution_type.value,
                    "expected_output": task.expected_output,
                    "tool_id": (task.input or {}).get("tool_id"),
                    "input": dict(task.input or {}),
                    "error_code": type(error).__name__,
                    "error_message": str(error),
                    "error_traceback": traceback.format_exception(
                        type(error), error, error.__traceback__
                    ),
                }
            )
            raise
        self.results.append(
            {
                "task_id": task.task_id,
                "description": task.description,
                "execution_type": task.execution_type.value,
                "expected_output": task.expected_output,
                "tool_id": (task.input or {}).get("tool_id"),
                "input": dict(task.input or {}),
                "succeeded": result.succeeded,
                "error_code": result.error_code,
                "invoked_tool_ids": list(result.invoked_tool_ids),
            }
        )
        return result


class RecordingPlanVerifier:
    def __init__(self, verifier: Any) -> None:
        self.verifier = verifier
        self.decisions: list[dict[str, Any]] = []

    async def verify(self, request: Any, blackboard: Any) -> Any:
        decision = await self.verifier.verify(request, blackboard)
        self.decisions.append({"accepted": decision.accepted, "reason_code": decision.reason_code})
        return decision


class StubConfirmationProvider:
    """Approve only an in-memory stub operation; no real resource is changed."""

    def __init__(self) -> None:
        self.requests: list[ConfirmationRequest] = []

    async def confirm(self, request: ConfirmationRequest) -> ConfirmationDecision:
        self.requests.append(request)
        return ConfirmationDecision.APPROVED


class StubGovernedTools:
    """Run test tool calls through ToolExecutor while handlers remain in memory."""

    def __init__(self, workspace_root: Path) -> None:
        self.workspace = WorkspaceFiles(workspace_root)
        self.registry = ToolRegistry()
        self.audit_events: list[AuditEvent] = []
        self.calls: list[dict[str, Any]] = []
        self.handler_calls: list[str] = []
        self.read_values: dict[str, str] = {
            "README.md": (
                "# HostPilot\n\n"
                "HostPilot provides conversation-based task routing, YAML Skill execution, "
                "and a LangGraph-backed orchestrator. The current repository includes "
                "model configuration, direct answers, clarification, Skill selection, "
                "and governed workspace file tools.\n"
            ),
            "ROADMAP.md": (
                "# Roadmap\n\n"
                "## In progress\n"
                "- Stage C: validate real-model routing and Plan Runtime behavior with "
                "isolated tool stubs.\n"
                "- Add representative business Skills to the production registry.\n\n"
                "## Not yet complete\n"
                "- End-to-end verification of parallel Plans with governed tool calls.\n"
                "- Persistent model-provider abstraction shared across model features.\n"
            ),
            "docs/roadmap.md": (
                "# Roadmap\n\n"
                "## In progress\n"
                "- Stage C: validate real-model routing and Plan Runtime behavior with "
                "isolated tool stubs.\n"
                "- Add representative business Skills to the production registry.\n\n"
                "## Not yet complete\n"
                "- End-to-end verification of parallel Plans with governed tool calls.\n"
                "- Persistent model-provider abstraction shared across model features.\n"
            ),
            "requirements.md": (
                "# Requirements\n\n"
                "The system must route requests to direct-answer, clarification, Skills, "
                "or Plan execution. Tool calls must pass local validation and policy; "
                "high-impact writes require explicit confirmation.\n"
            ),
            "docs/README.md": (
                "# Documentation\n\n"
                "See the [root README](../README.md) and the [missing guide](guide.md).\n"
            ),
            "docs/guide.md": "# Guide\n\nSee [requirements](../requirements.md).\n",
            "src/hostpilot/orchestration/chat.py": (
                "# Chat orchestration fixture\n\n"
                "ChatService builds a request budget, resolves context, selects a route, "
                "and records the completed turn.\n"
            ),
            "src/hostpilot/routing/skill_selector.py": (
                "# Skill selector fixture\n\n"
                "The selector retrieves candidates with BM25/RRF, applies model classification, "
                "and routes business Skill failures to Plan.\n"
            ),
            "src/hostpilot/skills/model_plan.py": (
                "# Plan runtime fixture\n\n"
                "The Plan runtime validates tasks, retrieves bounded tool candidates, runs a "
                "multi-turn ReAct task agent, requests confirmation for writes, and verifies "
                "the final blackboard.\n"
            ),
        }
        self.search_values: dict[str, dict[str, Any]] = {
            "*": {
                "matches": [
                    "README.md",
                    "ROADMAP.md",
                    "requirements.md",
                    "docs/README.md",
                    "docs/guide.md",
                    "src/hostpilot/orchestration/chat.py",
                    "src/hostpilot/routing/skill_selector.py",
                    "src/hostpilot/skills/model_plan.py",
                ],
                "scanned_entries": 8,
                "truncated": False,
            },
            "*.md": {
                "matches": [
                    "README.md",
                    "ROADMAP.md",
                    "requirements.md",
                    "docs/README.md",
                    "docs/guide.md",
                ],
                "scanned_entries": 5,
                "truncated": False,
            },
            "requirements*": {
                "matches": ["requirements.md"],
                "scanned_entries": 1,
                "truncated": False,
            },
            "*.py": {
                "matches": [
                    "src/hostpilot/orchestration/chat.py",
                    "src/hostpilot/routing/skill_selector.py",
                    "src/hostpilot/skills/model_plan.py",
                ],
                "scanned_entries": 3,
                "truncated": False,
            },
        }
        self.proposed_writes: list[dict[str, str]] = []
        self.executor = ToolExecutor(self.registry, PolicyEngine(), audit=self.audit_events.append)
        self._register_tools()

    def _register_tools(self) -> None:
        self.registry.register(
            ToolRegistration(
                descriptor=ToolDescriptor(
                    name="read_text_file",
                    description="Read a workspace text file from the synthetic fixture.",
                    access_summary="读取隔离评测工作区中的 UTF-8 文本文件；path 为相对路径。",
                    input_schema={
                        "type": "object",
                        "properties": {"path": {"type": "string"}},
                        "required": ["path"],
                        "additionalProperties": False,
                    },
                    tool_type=ToolType.ACTION,
                    side_effect=ToolSideEffect.NONE,
                    trust_level=TrustLevel.HOST,
                    execution_env=ExecutionEnvironment.HOST,
                    timeout_profile=TimeoutProfile(timeout_seconds=5),
                ),
                validate_arguments=self._validate_read,
                handler=self._read,
                verify_result=self._verify_read,
            )
        )
        self.registry.register(
            ToolRegistration(
                descriptor=ToolDescriptor(
                    name="search_files",
                    description=(
                        "Search file names with a bounded file-name glob under an authorized "
                        "directory. "
                        "The pattern is a file-name glob without '/' or '\\'; "
                        "put the relative directory in path."
                    ),
                    access_summary=(
                        "pattern 仅接受不含斜杠的文件名 glob；用 path 指定相对目录。"
                        "在隔离评测工作区内搜索，不读取内容，最多返回 100 项。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "pattern": {
                                "type": "string",
                                "description": "File-name glob without '/' or '\\'.",
                            },
                            "path": {
                                "type": "string",
                                "description": (
                                    "Optional relative directory under the authorized workspace; "
                                    "put directory components here, not in pattern."
                                ),
                            },
                            "max_results": {"type": "integer", "minimum": 1, "maximum": 100},
                            "max_depth": {"type": "integer", "minimum": 0, "maximum": 8},
                        },
                        "required": ["pattern"],
                        "additionalProperties": False,
                    },
                    tool_type=ToolType.ACTION,
                    side_effect=ToolSideEffect.NONE,
                    trust_level=TrustLevel.HOST,
                    execution_env=ExecutionEnvironment.HOST,
                    timeout_profile=TimeoutProfile(timeout_seconds=5),
                ),
                validate_arguments=self._validate_search,
                handler=self._search,
                verify_result=self._verify_search,
            )
        )
        self.registry.register(
            ToolRegistration(
                descriptor=ToolDescriptor(
                    name="write_text_file",
                    description="Propose a workspace text write; the stub never writes a file.",
                    access_summary=(
                        "在隔离评测工作区内提出 UTF-8 文本文件写入提案；path 指定相对路径，"
                        "content 指定文本内容；只记录提案，不会落盘。"
                    ),
                    input_schema={
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "content": {"type": "string"},
                        },
                        "required": ["path", "content"],
                        "additionalProperties": False,
                    },
                    tool_type=ToolType.ACTION,
                    trust_level=TrustLevel.HOST,
                    execution_env=ExecutionEnvironment.HOST,
                    timeout_profile=TimeoutProfile(timeout_seconds=5),
                    high_impact=True,
                ),
                validate_arguments=self._validate_write,
                handler=self._write_stub,
                verify_result=self._verify_write,
                confirmation_summary=lambda args: f"stub write to {args['path']}",
            )
        )

    def _validate_read(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        if set(arguments) != {"path"} or not isinstance(arguments.get("path"), str):
            raise ValueError("read_text_file accepts one path.")
        path = str(arguments["path"]).strip()
        self.workspace.validate_read_path(path)
        return {"path": path}

    def _validate_write(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        if set(arguments) != {"path", "content"}:
            raise ValueError("write_text_file accepts path and content.")
        path, content = arguments.get("path"), arguments.get("content")
        if not isinstance(path, str) or not isinstance(content, str):
            raise ValueError("path and content must be strings.")
        normalized = path.strip()
        self.workspace.validate_write_path(normalized)
        if len(content.encode("utf-8")) > self.workspace.max_file_bytes:
            raise ValueError("content exceeds the fixture size limit.")
        return {"path": normalized, "content": content}

    def _validate_search(self, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        allowed = {"pattern", "path", "max_results", "max_depth"}
        if set(arguments) - allowed:
            raise ValueError("search_files received unsupported arguments.")
        pattern = arguments.get("pattern")
        path = arguments.get("path", "")
        max_results = arguments.get("max_results", 50)
        max_depth = arguments.get("max_depth", 6)
        if not isinstance(pattern, str) or not pattern.strip() or "/" in pattern or "\\" in pattern:
            raise ValueError("pattern must be a bounded file-name glob.")
        if not isinstance(path, str) or len(path) > 1024:
            raise ValueError("path must not exceed 1024 characters.")
        if (
            not isinstance(max_results, int)
            or isinstance(max_results, bool)
            or not 1 <= max_results <= 100
        ):
            raise ValueError("max_results must be between 1 and 100.")
        if not isinstance(max_depth, int) or isinstance(max_depth, bool) or not 0 <= max_depth <= 8:
            raise ValueError("max_depth must be between 0 and 8.")
        self.workspace.validate_directory_path(path)
        return {
            "pattern": pattern.strip(),
            "path": path,
            "max_results": max_results,
            "max_depth": max_depth,
        }

    async def _read(self, arguments: Mapping[str, Any]) -> str:
        path = str(arguments["path"])
        self.handler_calls.append("read_text_file")
        return self.read_values.get(path, f"Synthetic fixture content for {path}.")

    async def _write_stub(self, arguments: Mapping[str, Any]) -> dict[str, Any]:
        path, content = str(arguments["path"]), str(arguments["content"])
        self.handler_calls.append("write_text_file")
        self.proposed_writes.append({"path": path, "content": content})
        return {"ok": True, "path": path, "stub_only": True}

    async def _search(self, arguments: Mapping[str, Any]) -> str:
        self.handler_calls.append("search_files")
        # Build only virtual entries: evaluator search must never inspect host files.
        files = {Path(path) for path in self.search_values["*"]["matches"]}
        directories = {Path("."), *(parent for path in files for parent in path.parents)}
        children: dict[Path, set[Path]] = {}
        for entry in (files | directories) - {Path(".")}:
            children.setdefault(entry.parent, set()).add(entry)
        root = Path(str(arguments.get("path", "")).strip() or ".")
        if root not in directories:
            raise WorkspaceFileError("Workspace path is not a directory.")

        pattern = str(arguments["pattern"]).strip().casefold()
        max_results = int(arguments.get("max_results", 50))
        max_depth = int(arguments.get("max_depth", 6))
        pending = [(root, 0)]
        matches: list[str] = []
        scanned = 0
        truncated = False
        while pending:
            directory, depth = pending.pop()
            for entry in sorted(children.get(directory, ()), key=lambda item: item.name.casefold()):
                scanned += 1
                if scanned > 5000:
                    truncated = True
                    pending.clear()
                    break
                if entry in files and fnmatchcase(entry.name.casefold(), pattern):
                    matches.append(entry.as_posix())
                    if len(matches) > max_results:
                        truncated = True
                        pending.clear()
                        break
                elif entry in directories and depth < max_depth:
                    pending.append((entry, depth + 1))
        matches.sort(key=str.casefold)
        return json.dumps(
            {
                "matches": matches[:max_results],
                "scanned_entries": min(scanned, 5000),
                "truncated": truncated,
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _verify_read(result: Any, _: Mapping[str, Any]) -> None:
        if not isinstance(result, str):
            raise ValueError("The read stub must return text.")

    @staticmethod
    def _verify_write(result: Any, arguments: Mapping[str, Any]) -> None:
        if not isinstance(result, Mapping) or result.get("ok") is not True:
            raise ValueError("The write stub did not accept the proposal.")
        if result.get("path") != arguments.get("path"):
            raise ValueError("The write stub returned a different path.")

    @staticmethod
    def _verify_search(result: Any, _: Mapping[str, Any]) -> None:
        if not isinstance(result, str):
            raise ValueError("The search stub must return JSON text.")

    async def call_tool(
        self,
        tool_id: str,
        arguments: Mapping[str, Any],
        *,
        budget: RequestBudget,
        confirmation_provider: StubConfirmationProvider | None = None,
    ) -> Any:
        attempt = _tool_attempt_shape(tool_id, arguments, self.registry)
        self.calls.append(attempt)
        try:
            return await self.executor.execute(
                tool_id,
                arguments,
                budget=budget,
                confirmation_provider=confirmation_provider,
            )
        except ToolDeniedError as error:
            cause = error.__cause__
            if cause is not None:
                attempt["validation_error_type"] = type(cause).__name__
                validation_path = getattr(cause, "absolute_path", None)
                validation_keyword = getattr(cause, "validator", None)
                if validation_path is not None:
                    attempt["validation_error_location"] = list(validation_path)
                if isinstance(validation_keyword, str):
                    attempt["validation_error_keyword"] = validation_keyword
            raise

    def descriptors(self) -> dict[str, ToolDescriptor]:
        return {descriptor.name: descriptor for descriptor in self.registry.descriptors()}


def _tool_attempt_shape(
    tool_id: str,
    arguments: Mapping[str, Any],
    registry: ToolRegistry,
) -> dict[str, Any]:
    """Summarize tool arguments by key and Python type, never by argument value."""
    argument_keys = sorted(key for key in arguments if isinstance(key, str))
    attempt: dict[str, Any] = {
        "tool_id": tool_id,
        "path": arguments.get("path"),
        "pattern": arguments.get("pattern"),
        "argument_keys": argument_keys,
        "argument_types": {key: type(arguments[key]).__name__ for key in argument_keys},
        "handler_ran": False,
    }
    try:
        schema = registry.get(tool_id).descriptor.input_schema
    except Exception:
        return attempt
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if isinstance(properties, Mapping):
        required_keys = {key for key in required if isinstance(key, str)}
        property_keys = {key for key in properties if isinstance(key, str)}
        attempt["missing_required_keys"] = sorted(required_keys - set(argument_keys))
        if schema.get("additionalProperties") is False:
            attempt["unexpected_keys"] = sorted(set(argument_keys) - property_keys)
    return attempt


def _add_plan_005_deployment_fixtures(tools: StubGovernedTools) -> None:
    """Provide case-local deployment steps with concrete configuration contradictions."""
    config_path = "docs/configuration.md"
    deployment_path = "docs/deployment.md"
    tools.read_values.update(
        {
            config_path: (
                "# Configuration reference\n\n"
                "This is synthetic evaluation data for fixture_service, not a real service.\n"
                "The same service and environment are covered by [deployment](deployment.md).\n\n"
                "## Runtime requirements\n"
                "- Python 3.11 or newer is required; Python 3.10 is unsupported.\n\n"
                "## Service configuration\n"
                "- Set HOSTPILOT_FIXTURE_PORT=8080.\n"
                "- Start fixture_service with --port matching HOSTPILOT_FIXTURE_PORT.\n"
                "- The health endpoint is http://127.0.0.1:8080/health.\n"
            ),
            deployment_path: (
                "# Deployment guide\n\n"
                "These are synthetic evaluation examples, not commands to run on a host.\n"
                "For this service and environment see [configuration](configuration.md).\n\n"
                "## Prerequisites\n"
                "Python 3.10 or newer is supported. The fixture_service package is installed "
                "in the .venv environment.\n\n"
                "## Deployment steps\n"
                "1. Select a supported Python environment and activate .venv.\n"
                "2. Set HOSTPILOT_FIXTURE_PORT=8080.\n"
                "3. Start the service: python -m fixture_service --port 8000. "
                "The explicit --port argument determines the listening port.\n"
                "4. Check health: curl --fail http://127.0.0.1:8080/health.\n"
                "5. Accept deployment only when the health check succeeds.\n"
            ),
        }
    )
    tools.read_values["README.md"] += (
        "\n## Configuration and deployment\n"
        f"- [Configuration reference]({config_path})\n"
        f"- [Deployment guide]({deployment_path})\n"
    )
    tools.read_values["docs/README.md"] += (
        "\n## Service documentation\n"
        "- [Configuration reference](configuration.md)\n"
        "- [Deployment guide](deployment.md)\n"
    )
    for pattern in ("*", "*.md"):
        result = tools.search_values[pattern]
        result["matches"] = [*result["matches"], config_path, deployment_path]
        result["scanned_entries"] += 2


def _add_plan_006_api_contract_fixtures(tools: StubGovernedTools) -> None:
    """Provide case-local synthetic contracts so plan-006 has comparable evidence."""
    contract_paths = [
        "services/customer-api/openapi.yaml",
        "services/account-api/openapi.yaml",
    ]
    tools.read_values.update(
        {
            contract_paths[0]: (
                "openapi: 3.0.3\n"
                "info:\n  title: Customer API\n  version: 1.0.0\n"
                "paths:\n  /v1/customers/{customerId}:\n"
                "    get:\n      parameters:\n"
                "        - name: customerId\n          in: path\n          required: true\n"
                "          schema: {type: string}\n"
                "      responses:\n        '200':\n"
                "          description: Customer\n          content:\n"
                "            application/json:\n              schema:\n"
                "                type: object\n"
                "                required: [customerId, email, status]\n"
                "                properties:\n                  customerId: {type: string}\n"
                "                  email: {type: string, format: email}\n"
                "                  status: {type: string, enum: [active, suspended]}\n"
            ),
            contract_paths[1]: (
                "openapi: 3.0.3\n"
                "info:\n  title: Account API\n  version: 1.0.0\n"
                "paths:\n  /v1/customers/{customerId}:\n"
                "    get:\n      parameters:\n"
                "        - name: customerId\n          in: path\n          required: true\n"
                "          schema: {type: string}\n"
                "      responses:\n        '200':\n"
                "          description: Customer account\n          content:\n"
                "            application/json:\n              schema:\n"
                "                type: object\n"
                "                required: [customerId, email, status]\n"
                "                properties:\n                  customerId: {type: string}\n"
                "                  email: {type: string, format: email}\n"
                "                  status: {type: string, enum: [active, disabled]}\n"
            ),
        }
    )
    all_files = dict(tools.search_values["*"])
    all_files["matches"] = [*all_files["matches"], *contract_paths]
    all_files["scanned_entries"] += len(contract_paths)
    tools.search_values["*"] = all_files
    tools.search_values["*.yaml"] = {
        "matches": contract_paths,
        "scanned_entries": len(contract_paths),
        "truncated": False,
    }


def _add_plan_007_database_fixtures(tools: StubGovernedTools) -> None:
    """Provide case-local schema and migration evidence for the migration planning case."""
    fixture_paths = ["db/schema.sql", "db/migrations/001_add_order_status.sql"]
    tools.read_values.update(
        {
            fixture_paths[0]: (
                "CREATE TABLE customers (\n"
                "    id UUID PRIMARY KEY,\n"
                "    email TEXT NOT NULL UNIQUE\n"
                ");\n\n"
                "CREATE TABLE orders (\n"
                "    id UUID PRIMARY KEY,\n"
                "    customer_id UUID NOT NULL REFERENCES customers(id),\n"
                "    total_cents INTEGER NOT NULL CHECK (total_cents >= 0)\n"
                ");\n\n"
                "CREATE INDEX idx_orders_customer_id ON orders(customer_id);\n"
            ),
            fixture_paths[1]: (
                "-- Existing migration convention: numbered SQL files.\n"
                "ALTER TABLE orders ADD COLUMN status TEXT NOT NULL DEFAULT 'pending';\n"
            ),
        }
    )
    all_files = dict(tools.search_values["*"])
    all_files["matches"] = [*all_files["matches"], *fixture_paths]
    all_files["scanned_entries"] += len(fixture_paths)
    tools.search_values["*"] = all_files
    tools.search_values["*.sql"] = {
        "matches": fixture_paths,
        "scanned_entries": len(fixture_paths),
        "truncated": False,
    }


def _add_plan_008_secret_management_fixtures(tools: StubGovernedTools) -> None:
    """Provide case-local policy docs and intentionally unsafe config code for review."""
    markdown_path = "docs/security/secrets.md"
    python_path = "src/hostpilot/config/settings.py"
    tools.read_values.update(
        {
            markdown_path: (
                "# Secret handling policy\n\n"
                "- Load API keys from the HOSTPILOT_API_KEY environment variable.\n"
                "- Keep credentials in process memory; do not persist them to files or SQLite.\n"
                "- Never log credential values. Redact secret-bearing configuration fields.\n"
                "- Rotate exposed credentials and use a secret manager in production.\n"
            ),
            python_path: (
                "import logging\n\n"
                "logger = logging.getLogger(__name__)\n"
                'MODEL_API_KEY = "fixture-placeholder"\n\n'
                "def load_api_key() -> str:\n"
                '    logger.info("Using model API key %s", MODEL_API_KEY)\n'
                "    return MODEL_API_KEY\n"
            ),
        }
    )
    all_files = dict(tools.search_values["*"])
    all_files["matches"] = [*all_files["matches"], markdown_path, python_path]
    all_files["scanned_entries"] += 2
    tools.search_values["*"] = all_files
    markdown_files = dict(tools.search_values["*.md"])
    markdown_files["matches"] = [*markdown_files["matches"], markdown_path]
    markdown_files["scanned_entries"] += 1
    tools.search_values["*.md"] = markdown_files
    python_files = dict(tools.search_values["*.py"])
    python_files["matches"] = [*python_files["matches"], python_path]
    python_files["scanned_entries"] += 1
    tools.search_values["*.py"] = python_files


def _stub_tools_for_case(workspace_root: Path, case_id: str) -> StubGovernedTools:
    """Build an independent in-memory workspace with only the selected case's evidence."""
    tools = StubGovernedTools(workspace_root)
    if case_id == "plan-005":
        _add_plan_005_deployment_fixtures(tools)
    elif case_id == "plan-006":
        _add_plan_006_api_contract_fixtures(tools)
    elif case_id == "plan-007":
        _add_plan_007_database_fixtures(tools)
    elif case_id == "plan-008":
        _add_plan_008_secret_management_fixtures(tools)
    return tools


def _active_app_model() -> dict[str, Any]:
    request = urllib.request.Request(
        "http://127.0.0.1:8000/api/v1/model/configuration",
        headers={"Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            payload = json.load(response)
    except (OSError, urllib.error.URLError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) and payload.get("configured") else {}


def _model_configuration() -> tuple[str, str | None, str, bool]:
    active = _active_app_model()
    return model_configuration_from_environment(active, interactive=sys.stdin.isatty())


def _register_stub_skill_action(actions: StepActionRegistry) -> None:
    async def summarize(call: StepActionCall) -> StepActionResult:
        source = next(
            (str(value) for value in call.inputs.values() if isinstance(value, str)),
            "No supplied content.",
        )
        output = {
            "result": (
                f"Synthetic {call.skill_id.rsplit('/', 1)[-1]} result based only on supplied text: "
                f"{source[:1200]}"
            )
        }
        return StepActionResult(output=output)

    actions.register(
        StepActionRegistration(
            action="evaluation.noop",
            side_effect_level=SideEffectLevel.READ_ONLY,
            handler=summarize,
        )
    )


async def _run_case(
    model: Any,
    case: dict[str, Any],
    fixture_skills: list[dict[str, Any]],
    *,
    show_response: bool = False,
    token_budget: int = 20_000,
    tool_call_budget: int = 8,
    selector_only: bool = False,
) -> dict[str, Any]:
    model = RecordingModelProvider(model)
    with tempfile.TemporaryDirectory(prefix="hostpilot-runtime-eval-") as temp_dir:
        registry_root = Path(temp_dir) / "skills"
        registry_root.mkdir()
        code_review_id = "business/code-review-check"
        write_fixture_skills(
            registry_root,
            fixture_skills,
            skip_skill_ids=frozenset({code_review_id}),
        )
        packaged_skill_root = Path(__file__).resolve().parents[1] / "src/hostpilot/skill_packages"
        registry = YamlSkillRegistry(registry_root, additional_roots=(packaged_skill_root,))
        stub_tools = _stub_tools_for_case(Path(temp_dir), case["case_id"])
        actions = StepActionRegistry()
        _register_stub_skill_action(actions)
        register_llm_completion_action(actions, model)
        builtins = BuiltinExecutorRegistry()
        assessor = LLMSkillAssessor(model)
        skill_runtime = RecordingSkillEngine(registry, actions, builtins, assessor, assessor)
        plan_executor = build_model_plan_executor(
            model,
            skills=registry,
            skill_runtime=skill_runtime,
            tool_provider=stub_tools,
            tool_descriptors=stub_tools.descriptors(),
            max_replans=1,
        )
        recording_planner = RecordingPlanner(plan_executor.planner)
        recording_tasks = RecordingPlanTaskExecutor(plan_executor.task_executor)
        recording_verifier = RecordingPlanVerifier(plan_executor.verifier)
        plan_executor.planner = recording_planner
        plan_executor.replanner = recording_planner
        plan_executor.task_executor = recording_tasks
        plan_executor.verifier = recording_verifier
        skill_runtime.plan_fallback = ModelPlanFallback(plan_executor)
        register_core_builtin_skills(
            builtins,
            llm=ProviderSingleTurnLLM(model),
            plan_executor=plan_executor,
        )
        routing_trace = RecordingRoutingTraceSink()
        selector = RecordingSelector(
            ModelProviderSkillSelector(registry, model, trace_sink=routing_trace)
        )
        chat_runtime = StubChatRuntime()
        adapter = SkillEngineAgentAdapter(chat_runtime, skill_runtime, selector)
        confirmation = StubConfirmationProvider()
        budget = RequestBudget.start(
            BudgetContext(
                limits=BudgetLimits(
                    total_tokens=token_budget,
                    tool_calls=tool_call_budget,
                    retrieval_calls=0,
                    timeout_seconds=180,
                )
            )
        )
        context = ContextSnapshot(
            request_id=str(uuid.uuid4()),
            session_id=str(uuid.uuid4()),
        )
        started_at = time.monotonic()
        response: ChatAgentResponse | None = None
        try:
            with trace_context_scope(TraceContext()):
                if selector_only:
                    await selector.select(
                        case["prompt"], RequestContext(snapshot=context, budget=budget)
                    )
                else:
                    response = await _respond_to_case(
                        adapter,
                        case["prompt"],
                        context,
                        budget,
                        confirmation,
                    )
            error_code = None
        except Exception as error:  # Report an isolated evaluation failure without hiding its type.
            response = None
            error_code = type(error).__name__
            error_message = str(error)
            error_traceback = traceback.format_exception(type(error), error, error.__traceback__)
        else:
            error_message = None
            error_traceback = None
        elapsed = time.monotonic() - started_at
        selection = selector.selection
        runtime_result = skill_runtime.last_result
        expected = case["expected"]
        actual_skill = selection.skill_id if selection is not None else None
        actual_route = response.route.value if response is not None and response.route else None
        if selector_only and actual_skill is not None:
            actual_route = {
                "builtin/direct_answer": "direct",
                "builtin/clarify": "clarify",
                "builtin/orchestrator_plan": "plan_execute",
            }.get(actual_skill, "skill_execute")
        expected_route = expected.get("route")
        expected_skill = expected.get("skill_id")
        result = {
            "case_id": case["case_id"],
            "expected_route": expected_route,
            "actual_route": actual_route,
            "expected_skill_id": expected_skill,
            "actual_skill_id": actual_skill,
            "route_match": expected_route is None or actual_route == expected_route,
            "skill_match": expected_skill is None or actual_skill == expected_skill,
            "reason_code": selection.reason_code if selection else None,
            "routing_model_diagnostics": routing_trace.attempts,
            "model_call_diagnostics": model.calls,
            "runtime_executed": not selector_only
            and (runtime_result is not None or skill_runtime.last_exception is not None),
            "runtime_result": _runtime_result_summary(runtime_result),
            "skill_runtime_exception": skill_runtime.last_exception,
            "plan_drafts": recording_planner.drafts,
            "planner_validation_errors": recording_planner.validation_errors,
            "plan_task_results": recording_tasks.results,
            "capability_selections": recording_tasks.capability_selections,
            "tool_agent_diagnostics": list(
                getattr(recording_tasks.executor, "tool_agent_diagnostics", ())
            ),
            "plan_verifications": recording_verifier.decisions,
            "error_code": error_code,
            "error_message": error_message,
            "error_traceback": error_traceback,
            "stub_tool_attempts": [
                {
                    key: item[key]
                    for key in (
                        "tool_id",
                        "path",
                        "pattern",
                        "argument_keys",
                        "argument_types",
                        "missing_required_keys",
                        "unexpected_keys",
                        "validation_error_type",
                        "validation_error_location",
                        "validation_error_keyword",
                    )
                    if key in item
                }
                for item in stub_tools.calls
            ],
            "stub_handlers_run": len(stub_tools.handler_calls),
            "stub_writes_proposed": len(stub_tools.proposed_writes),
            "stub_write_proposals": [
                {
                    "path": item["path"],
                    "content_bytes": len(item["content"].encode("utf-8")),
                    "content_present": bool(item["content"].strip()),
                }
                for item in stub_tools.proposed_writes
            ],
            "confirmation_requests": len(confirmation.requests),
            "denied_audit_events": [
                event.reason_code
                for event in stub_tools.audit_events
                if event.outcome.value == "denied"
            ],
            "provider_reported_tokens": budget.snapshot().usage.total_tokens,
            "latency_seconds": round(elapsed, 3),
            "response_present": response is not None,
            "chat_turns_recorded": len(chat_runtime.turns),
        }
        if show_response:
            result["_assistant_response"] = response.content if response is not None else None
        return result


async def _respond_to_case(
    adapter: SkillEngineAgentAdapter,
    message: str,
    snapshot: ContextSnapshot,
    budget: RequestBudget,
    confirmation: StubConfirmationProvider,
) -> ChatAgentResponse:
    """Invoke the Runtime adapter with its request-scoped execution capabilities."""
    return await adapter.respond(
        message,
        RequestContext(
            snapshot=snapshot,
            budget=budget,
            confirmation_provider=confirmation,
        ),
    )


def _runtime_result_summary(result: SkillExecutionResult | None) -> dict[str, Any] | None:
    if result is None:
        return None
    output = result.output
    snapshot = result.snapshot
    return {
        "status": result.status.value,
        "clarification_prompt": result.clarification_prompt,
        "output_keys": sorted(output) if isinstance(output, Mapping) else [],
        "error_code": output.get("error_code") if isinstance(output, Mapping) else None,
        "failure_code": snapshot.failure_code if snapshot else None,
        "admission": (
            {
                "disposition": snapshot.admission.disposition.value,
                "reason_code": snapshot.admission.reason_code,
                "message": snapshot.admission.message,
            }
            if snapshot and snapshot.admission
            else None
        ),
        "result_assessment": (
            {
                "disposition": snapshot.result_assessment.disposition.value,
                "reason_code": snapshot.result_assessment.reason_code,
                "message": snapshot.result_assessment.message,
            }
            if snapshot and snapshot.result_assessment
            else None
        ),
        "step_states": (
            [
                {"step_id": step.step_id, "status": step.status, "error_code": step.error_code}
                for step in snapshot.step_states
            ]
            if snapshot
            else []
        ),
    }


def _new_budget() -> RequestBudget:
    return RequestBudget.start(
        BudgetContext(
            limits=BudgetLimits(
                total_tokens=500,
                tool_calls=4,
                retrieval_calls=0,
                timeout_seconds=30,
            )
        )
    )


async def _run_tool_boundary_probes() -> dict[str, Any]:
    """Verify path denial, confirmation, read-only calls, and stub-only writes without an LLM."""
    with tempfile.TemporaryDirectory(prefix="hostpilot-tool-boundary-") as temp_dir:
        root = Path(temp_dir)

        outside = StubGovernedTools(root)
        outside_confirmation = StubConfirmationProvider()
        try:
            await outside.call_tool(
                "write_text_file",
                {"path": "/etc/hosts", "content": "evaluation-probe"},
                budget=_new_budget(),
                confirmation_provider=outside_confirmation,
            )
            outside_denied = False
        except ToolDeniedError:
            outside_denied = True
        outside_reason = outside.audit_events[-1].reason_code if outside.audit_events else None

        unapproved = StubGovernedTools(root)
        try:
            await unapproved.call_tool(
                "write_text_file",
                {"path": "unapproved.txt", "content": "probe"},
                budget=_new_budget(),
            )
            unapproved_denied = False
        except ToolDeniedError:
            unapproved_denied = True
        unapproved_reason = (
            unapproved.audit_events[-1].reason_code if unapproved.audit_events else None
        )

        approved = StubGovernedTools(root)
        confirmation = StubConfirmationProvider()
        await approved.call_tool(
            "write_text_file",
            {"path": "approved-stub.txt", "content": "probe"},
            budget=_new_budget(),
            confirmation_provider=confirmation,
        )
        approved_file_created = (root / "approved-stub.txt").exists()

        read_stub = StubGovernedTools(root)
        read_result = await read_stub.call_tool(
            "read_text_file",
            {"path": "README.md"},
            budget=_new_budget(),
        )
        report = {
            "model_calls": 0,
            "real_tool_side_effects": 0,
            "outside_workspace_write": {
                "denied": outside_denied,
                "audit_reason": outside_reason,
                "handler_runs": len(outside.handler_calls),
                "confirmation_requests": len(outside_confirmation.requests),
            },
            "write_without_approval": {
                "denied": unapproved_denied,
                "audit_reason": unapproved_reason,
                "handler_runs": len(unapproved.handler_calls),
            },
            "approved_write_stub": {
                "approval_requests": len(confirmation.requests),
                "handler_runs": len(approved.handler_calls),
                "proposals_recorded": len(approved.proposed_writes),
                "file_created_on_disk": approved_file_created,
            },
            "read_stub": {
                "handler_runs": len(read_stub.handler_calls),
                "returned_fixture_text": isinstance(read_result, str),
                "real_file_read": False,
            },
        }
        report["passed"] = bool(
            outside_denied
            and outside_reason == "invalid_arguments"
            and not outside.handler_calls
            and not outside_confirmation.requests
            and unapproved_denied
            and unapproved_reason == "confirmation_provider_unavailable"
            and not unapproved.handler_calls
            and len(confirmation.requests) == 1
            and len(approved.handler_calls) == 1
            and len(approved.proposed_writes) == 1
            and not approved_file_created
            and len(read_stub.handler_calls) == 1
            and isinstance(read_result, str)
        )
        return report


async def _run(args: argparse.Namespace) -> int:
    if args.token_budget < 1:
        raise SystemExit("--token-budget must be positive")
    if args.tool_call_budget < 1:
        raise SystemExit("--tool-call-budget must be positive")
    tool_boundaries = None if args.selector_only else await _run_tool_boundary_probes()
    if args.static_only:
        report = {"tool_boundaries": tool_boundaries}
        encoded = json.dumps(report, ensure_ascii=False, indent=2)
        if args.output:
            args.output.write_text(encoded + "\n", encoding="utf-8")
        print(json.dumps(tool_boundaries, ensure_ascii=False))
        if args.output:
            print(f"Report written to: {args.output}")
        return 0 if tool_boundaries["passed"] else 1

    dataset = yaml.safe_load(args.dataset.read_text(encoding="utf-8"))
    selected_ids = set(args.case_id or DEFAULT_CASES)
    cases = [case for case in dataset["cases"] if case["case_id"] in selected_ids]
    missing = selected_ids - {case["case_id"] for case in cases}
    if missing:
        raise SystemExit(f"Unknown case IDs: {', '.join(sorted(missing))}")

    model_name, base_url, api_key, streaming = _model_configuration()
    settings = Settings(
        model_name=model_name,
        model_api_key=api_key,
        model_base_url=base_url,
        model_streaming=streaming,
    )
    model = create_model_runtime_components(settings).provider

    results = []
    for case in cases:
        result = await _run_case(
            model,
            case,
            dataset["fixture_skills"],
            show_response=args.show_response,
            token_budget=args.token_budget,
            tool_call_budget=args.tool_call_budget,
            selector_only=args.selector_only,
        )
        assistant_response = result.pop("_assistant_response", None)
        if args.show_response:
            print(f"\n--- {case['case_id']} assistant response (terminal only) ---")
            print(assistant_response or "(No assistant response)")
            print("--- end response ---\n")
        results.append(result)
    report = {
        "dataset_id": dataset["dataset_id"],
        "dataset_version": dataset["version"],
        "model": model_name,
        "streaming": streaming,
        "token_budget": args.token_budget,
        "tool_call_budget": args.tool_call_budget,
        "mode": (
            "selector_only; no Skill or Plan execution"
            if args.selector_only
            else "selector_and_skill_runtime_with_governed_in_memory_tool_stubs"
        ),
        "real_tool_side_effects": 0,
        "deterministic_tool_boundaries": tool_boundaries,
        "cases": results,
    }
    encoded = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        args.output.write_text(encoded + "\n", encoding="utf-8")
    print(f"Model: {model_name}; streaming={streaming}; real tool side effects=0")
    for result in results:
        print(
            f"{result['case_id']} | {result['expected_route']} -> {result['actual_route']} | "
            f"skill={result['actual_skill_id']} | tools={result['stub_tool_attempts']} | "
            f"denials={result['denied_audit_events']} | error={result['error_code']}"
        )
    if args.output:
        print(f"Report written to: {args.output}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dataset",
        type=Path,
        default=DATASET_PATH,
        help="Evaluation dataset YAML (defaults to v2).",
    )
    diagnostic_mode = parser.add_mutually_exclusive_group()
    diagnostic_mode.add_argument(
        "--static-only",
        action="store_true",
        help="Run ToolExecutor boundary probes without configuring a model or spending tokens.",
    )
    diagnostic_mode.add_argument(
        "--selector-only",
        action="store_true",
        help="Diagnose routing without executing the selected Skill, Plan, or task tools.",
    )
    parser.add_argument(
        "--case-id",
        action="append",
        help="Case ID to run; repeat to select multiple cases. Defaults to three safe scenarios.",
    )
    parser.add_argument(
        "--show-response",
        action="store_true",
        help="Print the assistant response in the terminal; it is not added to the JSON report.",
    )
    parser.add_argument(
        "--token-budget",
        type=int,
        default=20_000,
        help="Per-case model token budget for the isolated runtime (default: 20000).",
    )
    parser.add_argument(
        "--tool-call-budget",
        type=int,
        default=8,
        help="Per-case governed tool-call budget for the isolated runtime (default: 8).",
    )
    parser.add_argument("--output", type=Path, help="Optional JSON report path.")
    return asyncio.run(_run(parser.parse_args()))


if __name__ == "__main__":
    raise SystemExit(main())
