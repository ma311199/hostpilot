from __future__ import annotations

import asyncio
import json
import runpy
from pathlib import Path
from types import SimpleNamespace

import pytest
from pydantic import BaseModel, ValidationError

from hostpilot.budget import RequestBudget
from hostpilot.contracts import BudgetContext, BudgetLimits, ContextSnapshot, ToolRetryClass
from hostpilot.models import (
    ModelMessage,
    ModelProviderError,
    ModelProviderErrorCategory,
    ModelRequest,
    ModelResponse,
    ModelRole,
)
from hostpilot.runtime import RequestContext
from hostpilot.tools.filesystem import WorkspaceFileError, WorkspaceFiles

_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts/evaluate_stage_c_runtime.py"
_SCRIPT = runpy.run_path(str(_SCRIPT_PATH))
respond_to_case = _SCRIPT["_respond_to_case"]
StubGovernedTools = _SCRIPT["StubGovernedTools"]
StubConfirmationProvider = _SCRIPT["StubConfirmationProvider"]
RecordingPlanner = _SCRIPT["RecordingPlanner"]
ToolDeniedError = _SCRIPT["ToolDeniedError"]


def test_selector_only_evaluation_selects_plan_without_executing_runtime() -> None:
    class PlanSelectingModel:
        def __init__(self):
            self.requests = []

        async def complete(self, request):
            self.requests.append(request)
            assert len(self.requests) == 1, "Selector-only mode must not call Planner or Verifier."
            return ModelResponse(
                text=json.dumps(
                    {
                        "decision": "orchestrator_plan",
                        "confidence": 0.99,
                        "reason_code": "inspection_requires_tools",
                        "covers_full_request": True,
                    }
                )
            )

    model = PlanSelectingModel()
    result = asyncio.run(
        _SCRIPT["_run_case"](
            model,
            {
                "case_id": "plan-005",
                "prompt": "请先阅读配置和部署文档，找出部署步骤中的矛盾；"
                "如果需要修改，请列计划并等我确认后再动文件。",
                "expected": {"route": "plan_execute", "skill_id": "builtin/orchestrator_plan"},
            },
            [],
            selector_only=True,
        )
    )

    assert len(model.requests) == 1
    assert result["actual_route"] == "plan_execute"
    assert result["route_match"] is True
    assert result["runtime_executed"] is False
    assert result["runtime_result"] is None
    assert result["plan_drafts"] == []
    assert result["plan_verifications"] == []
    assert result["stub_tool_attempts"] == []
    assert result["confirmation_requests"] == 0
    assert result["chat_turns_recorded"] == 0
    assert result["model_call_diagnostics"] == [{"call_index": 1, "status": "completed"}]


def test_evaluation_model_diagnostic_preserves_safe_sdk_exception_context() -> None:
    sensitive_text = "private-body-and-credential-not-for-report"

    class SDKStreamError(Exception):
        status_code = 502

    class FailingModel:
        async def complete(self, request):
            try:
                raise SDKStreamError(sensitive_text)
            except SDKStreamError:
                raise ModelProviderError(ModelProviderErrorCategory.UNKNOWN) from None

    recorder_class = _SCRIPT.get("RecordingModelProvider")
    assert callable(recorder_class), (
        "SDK diagnostics must be captured before the selector catches them."
    )
    recorder = recorder_class(FailingModel())
    request = ModelRequest(messages=(ModelMessage(ModelRole.USER, "Inspect docs"),))
    with pytest.raises(ModelProviderError):
        asyncio.run(recorder.complete(request))

    assert recorder.calls == [
        {
            "call_index": 1,
            "status": "failed",
            "category": "unknown",
            "exception_types": ["ModelProviderError", "SDKStreamError"],
            "status_code": 502,
        }
    ]
    assert sensitive_text not in json.dumps(recorder.calls)


@pytest.mark.parametrize(
    ("message", "expected_hint"),
    [
        ("No generations found in stream.", "empty_stream"),
        ("No generation chunks were returned", "empty_stream"),
        ("private response includes No generations found in stream.", None),
    ],
)
def test_evaluation_model_diagnostic_bounds_exception_cycles_and_empty_stream_hints(
    message, expected_hint
) -> None:
    class FailingModel:
        async def complete(self, request):
            outer = ModelProviderError(ModelProviderErrorCategory.UNKNOWN)
            inner = ValueError(message)
            outer.__cause__ = inner
            inner.__context__ = outer
            raise outer

    recorder_class = _SCRIPT.get("RecordingModelProvider")
    assert callable(recorder_class), "A bounded SDK diagnostic collector must exist."
    recorder = recorder_class(FailingModel())
    request = ModelRequest(messages=(ModelMessage(ModelRole.USER, "Inspect docs"),))
    with pytest.raises(ModelProviderError):
        asyncio.run(recorder.complete(request))

    assert recorder.calls[0]["exception_types"] == ["ModelProviderError", "ValueError"]
    assert recorder.calls[0].get("hint") == expected_hint
    assert message not in json.dumps(recorder.calls)


def test_evaluation_model_diagnostic_caps_long_exception_chains() -> None:
    errors = [ValueError("private-provider-response") for _ in range(8)]
    for outer, inner in zip(errors, errors[1:], strict=False):
        outer.__cause__ = inner

    class FailingModel:
        async def complete(self, request):
            raise errors[0]

    recorder = _SCRIPT["RecordingModelProvider"](FailingModel())
    with pytest.raises(ValueError):
        asyncio.run(
            recorder.complete(ModelRequest(messages=(ModelMessage(ModelRole.USER, "Inspect"),)))
        )

    assert recorder.calls[0]["exception_types"] == ["ValueError"] * 4
    assert "private-provider-response" not in json.dumps(recorder.calls)


def test_selector_only_and_static_only_are_rejected_before_any_work(monkeypatch) -> None:
    import sys

    monkeypatch.setattr(
        sys, "argv", ["evaluate_stage_c_runtime.py", "--selector-only", "--static-only"]
    )
    with pytest.raises(SystemExit) as error:
        _SCRIPT["main"]()
    assert error.value.code == 2


def test_selector_only_cli_skips_all_tool_probes_and_writes_diagnostic_report(
    tmp_path, monkeypatch
) -> None:
    import sys

    class PlanSelectingModel:
        def __init__(self):
            self.call_count = 0

        async def complete(self, request):
            self.call_count += 1
            return ModelResponse(
                text=json.dumps(
                    {
                        "decision": "orchestrator_plan",
                        "confidence": 0.99,
                        "reason_code": "inspection_requires_tools",
                        "covers_full_request": True,
                    }
                )
            )

    async def unexpected_probes():
        pytest.fail("Selector-only diagnostics must not invoke any tool boundary probes.")

    model = PlanSelectingModel()
    globals_for_run = _SCRIPT["_run"].__globals__
    monkeypatch.setitem(globals_for_run, "_run_tool_boundary_probes", unexpected_probes)
    monkeypatch.setitem(
        globals_for_run, "_model_configuration", lambda: ("test-model", None, "test-key", True)
    )
    monkeypatch.setitem(
        globals_for_run,
        "create_model_runtime_components",
        lambda settings: SimpleNamespace(provider=model),
    )
    dataset = tmp_path / "dataset.json"
    dataset.write_text(
        json.dumps(
            {
                "dataset_id": "diagnostic-fixture",
                "version": 1,
                "fixture_skills": [],
                "cases": [
                    {
                        "case_id": "plan-005",
                        "prompt": "只读检查当前工作区的部署文档并列出待确认计划。",
                        "expected": {"route": "plan_execute"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    output = tmp_path / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "evaluate_stage_c_runtime.py",
            "--selector-only",
            "--dataset",
            str(dataset),
            "--case-id",
            "plan-005",
            "--output",
            str(output),
        ],
    )

    assert _SCRIPT["main"]() == 0
    report = json.loads(output.read_text())
    assert report["mode"] == "selector_only; no Skill or Plan execution"
    assert report["deterministic_tool_boundaries"] is None
    assert report["cases"][0]["runtime_executed"] is False
    assert report["cases"][0]["actual_route"] == "plan_execute"
    assert report["cases"][0]["stub_tool_attempts"] == []
    assert model.call_count == 1
    assert "test-key" not in output.read_text()


@pytest.mark.parametrize(
    ("case_id", "arguments"),
    [
        ("plan-005", {"pattern": "README*", "path": "."}),
        ("plan-005", {"pattern": "configuration.md"}),
        ("plan-005", {"pattern": "*.MD", "path": "docs", "max_depth": 0}),
        ("plan-005", {"pattern": "*.md", "max_depth": 0}),
        ("plan-005", {"pattern": "*.md", "path": "docs", "max_results": 1}),
        ("plan-005", {"pattern": "configuration.md", "path": "docs", "max_results": 1}),
        ("plan-005", {"pattern": "absent*.md", "path": "docs"}),
        ("plan-006", {"pattern": "*.y*ml", "path": "services"}),
        ("plan-007", {"pattern": "*.sql", "path": "db", "max_depth": 0}),
        ("plan-008", {"pattern": "*.py", "path": "src/hostpilot/config"}),
    ],
)
def test_evaluation_search_matches_workspace_search_contract(tmp_path, case_id, arguments) -> None:
    async def scenario() -> None:
        isolated_root = tmp_path / "isolated"
        isolated_root.mkdir()
        oracle_root = tmp_path / "oracle"
        oracle_root.mkdir()
        tools = _SCRIPT["_stub_tools_for_case"](isolated_root, case_id)
        for relative_path in tools.search_values["*"]["matches"]:
            file = oracle_root / relative_path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(tools.read_values[relative_path], encoding="utf-8")
        budget = RequestBudget.start(
            BudgetContext(
                limits=BudgetLimits(
                    total_tokens=100, tool_calls=1, retrieval_calls=0, timeout_seconds=30
                )
            )
        )

        actual = json.loads(await tools.call_tool("search_files", arguments, budget=budget))
        expected = WorkspaceFiles(oracle_root).search_files(
            arguments["pattern"],
            arguments.get("path", ""),
            max_depth=arguments.get("max_depth", 6),
            max_results=arguments.get("max_results", 50),
        )

        # Traversal order can choose different prefixes when the result is truncated.
        if expected["truncated"]:
            all_matches = WorkspaceFiles(oracle_root).search_files(
                arguments["pattern"], arguments.get("path", ""), max_results=100
            )["matches"]
            assert set(actual["matches"]) <= set(all_matches)
            assert len(actual["matches"]) == len(expected["matches"])
        else:
            assert actual["matches"] == expected["matches"]
            assert actual["scanned_entries"] == expected["scanned_entries"]
        assert actual["truncated"] == expected["truncated"]
        assert budget.snapshot().usage.tool_calls == 1
        assert list(isolated_root.iterdir()) == []

    asyncio.run(scenario())


def test_evaluation_search_rejects_absent_virtual_directory(tmp_path) -> None:
    tools = StubGovernedTools(tmp_path)

    with pytest.raises(WorkspaceFileError, match="not a directory"):
        asyncio.run(
            tools._search({"pattern": "*", "path": "missing", "max_depth": 0, "max_results": 10})
        )


def test_evaluation_search_caps_virtual_entries_without_accessing_files(tmp_path) -> None:
    tools = StubGovernedTools(tmp_path)
    tools.search_values["*"]["matches"] = [f"entry-{index:05}.txt" for index in range(5001)]

    result = json.loads(
        asyncio.run(tools._search({"pattern": "absent*", "max_results": 100, "max_depth": 0}))
    )

    assert result == {"matches": [], "scanned_entries": 5000, "truncated": True}
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("failure", ["timeout", "rate_limited", "invalid_json", "invalid_schema"])
def test_runtime_evaluation_reports_classifier_failure_without_raw_response(failure) -> None:
    sensitive_text = "private-provider-details-not-for-report"

    class FailingModel:
        async def complete(self, request):
            if failure in {"timeout", "rate_limited"}:
                raise ModelProviderError(ModelProviderErrorCategory(failure))
            if failure == "invalid_json":
                return ModelResponse(text=sensitive_text)
            return ModelResponse(text=json.dumps({"decision": sensitive_text}))

    result = asyncio.run(
        _SCRIPT["_run_case"](
            FailingModel(),
            {
                "case_id": "plan-005",
                "prompt": "请先阅读配置和部署文档，找出部署步骤中的矛盾；"
                "如果需要修改，请列计划并等我确认后再动文件。",
                "expected": {
                    "route": "plan_execute",
                    "skill_id": "builtin/orchestrator_plan",
                },
            },
            [],
        )
    )

    assert result["actual_route"] == "clarify"
    assert result["reason_code"] == "skill_selection_unavailable"
    attempts = result.get("routing_model_diagnostics", [])
    assert len(attempts) == 1, "Classifier failure must remain visible in the evaluation report."
    expected_reason = {"invalid_json": "ValueError", "invalid_schema": "ValidationError"}.get(
        failure, failure
    )
    assert attempts[0] == {
        "model_role": "primary",
        "attempt": 1,
        "status": "failed",
        "reason_code": expected_reason,
        "duration_ms": attempts[0]["duration_ms"],
    }
    assert isinstance(attempts[0]["duration_ms"], int)
    assert attempts[0]["duration_ms"] >= 0
    assert sensitive_text not in json.dumps(result)
    assert result["plan_drafts"] == []
    assert result["stub_tool_attempts"] == []
    assert result["stub_writes_proposed"] == 0
    assert result["confirmation_requests"] == 0


def test_runtime_evaluation_distinguishes_normal_clarification_from_classifier_failure() -> None:
    class ClarifyingModel:
        async def complete(self, request):
            return ModelResponse(
                text=json.dumps(
                    {
                        "decision": "clarify",
                        "confidence": 0.99,
                        "reason_code": "missing_scope",
                        "clarification_prompt": "请明确检查范围。",
                        "covers_full_request": False,
                    }
                )
            )

    result = asyncio.run(
        _SCRIPT["_run_case"](
            ClarifyingModel(),
            {
                "case_id": "clarify-001",
                "prompt": "帮我处理一下。",
                "expected": {"route": "clarify"},
            },
            [],
        )
    )

    assert result["reason_code"] == "missing_scope"
    attempts = result.get("routing_model_diagnostics", [])
    assert len(attempts) == 1, "A successful classifier call must be distinguishable from failure."
    assert attempts[0]["status"] == "completed"
    assert "reason_code" not in attempts[0]


def test_plan_005_deployment_evidence_is_discoverable_with_four_governed_calls(tmp_path) -> None:
    async def scenario() -> None:
        factory = _SCRIPT.get("_stub_tools_for_case")
        assert callable(factory), "Case-specific fixture selection must be available."
        tools = factory(tmp_path, "plan-005")
        confirmation = StubConfirmationProvider()
        budget = RequestBudget.start(
            BudgetContext(
                limits=BudgetLimits(
                    total_tokens=100,
                    tool_calls=4,
                    retrieval_calls=0,
                    timeout_seconds=30,
                )
            )
        )

        search = json.loads(
            await tools.call_tool(
                "search_files",
                {"pattern": "*.md"},
                budget=budget,
                confirmation_provider=confirmation,
            )
        )
        evidence_paths = {"docs/configuration.md", "docs/deployment.md"}
        assert evidence_paths <= set(search["matches"])
        assert evidence_paths <= set(tools.search_values["*"]["matches"])
        readme = await tools.call_tool(
            "read_text_file",
            {"path": "README.md"},
            budget=budget,
            confirmation_provider=confirmation,
        )
        for path in evidence_paths:
            assert f"]({path})" in readme
            assert f"]({Path(path).name})" in tools.read_values["docs/README.md"]

        config = await tools.call_tool(
            "read_text_file",
            {"path": "docs/configuration.md"},
            budget=budget,
            confirmation_provider=confirmation,
        )
        deployment = await tools.call_tool(
            "read_text_file",
            {"path": "docs/deployment.md"},
            budget=budget,
            confirmation_provider=confirmation,
        )
        assert "Python 3.11 or newer" in config
        assert "Python 3.10 or newer" in deployment
        assert "HOSTPILOT_FIXTURE_PORT=8080" in config
        assert "--port 8000" in deployment
        assert "http://127.0.0.1:8080/health" in deployment
        assert "synthetic" in config.lower()
        assert "synthetic" in deployment.lower()
        assert budget.snapshot().usage.tool_calls == 4
        assert tools.handler_calls == ["search_files", *["read_text_file"] * 3]
        assert tools.proposed_writes == []
        assert confirmation.requests == []
        assert not any(event.outcome == "denied" for event in tools.audit_events)
        assert list(tmp_path.iterdir()) == []

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("case_id", "specialized_path"),
    [
        ("plan-001", None),
        ("plan-006", "services/customer-api/openapi.yaml"),
        ("plan-007", "db/schema.sql"),
        ("plan-008", "docs/security/secrets.md"),
    ],
)
def test_plan_005_fixture_selection_preserves_other_cases(
    tmp_path, case_id, specialized_path
) -> None:
    factory = _SCRIPT.get("_stub_tools_for_case")
    assert callable(factory), "Case-specific fixture selection must be available."
    factory(tmp_path, "plan-005")
    tools = factory(tmp_path, case_id)
    base = StubGovernedTools(tmp_path)

    for path in ("docs/configuration.md", "docs/deployment.md"):
        assert path not in tools.read_values
        assert path not in tools.search_values["*"]["matches"]
        assert path not in tools.search_values["*.md"]["matches"]
    for readme_path in ("README.md", "docs/README.md"):
        assert tools.read_values[readme_path] == base.read_values[readme_path]
    if specialized_path is not None:
        assert specialized_path in tools.read_values
        assert specialized_path in tools.search_values["*"]["matches"]


def test_stage_c_filesystem_read_stubs_are_classified_as_pure_reads(tmp_path) -> None:
    tools = StubGovernedTools(tmp_path)

    assert tools.registry.get("read_text_file").descriptor.effective_retry_class is (
        ToolRetryClass.PURE_READ
    )
    assert tools.registry.get("search_files").descriptor.effective_retry_class is (
        ToolRetryClass.PURE_READ
    )


def test_evaluation_search_stub_explains_basename_globs_and_path_scope(tmp_path) -> None:
    descriptor = StubGovernedTools(tmp_path).registry.get("search_files").descriptor
    properties = descriptor.input_schema["properties"]

    assert "without '/' or '\\'" in descriptor.description
    assert "relative directory" in descriptor.description
    assert "without '/' or '\\'" in properties["pattern"]["description"]
    assert "relative directory" in properties["path"]["description"]


def test_stage_c_evaluator_passes_budget_and_confirmation_in_request_context() -> None:
    class Adapter:
        async def respond(self, message: str, request_context: RequestContext) -> str:
            self.call = (message, request_context)
            return "response"

    adapter = Adapter()
    snapshot = ContextSnapshot(request_id="request-1", session_id="session-1")
    budget = RequestBudget.start(
        BudgetContext(
            limits=BudgetLimits(
                total_tokens=100,
                tool_calls=2,
                retrieval_calls=0,
                timeout_seconds=30,
            )
        )
    )
    confirmation = object()

    response = asyncio.run(
        respond_to_case(adapter, "evaluate this", snapshot, budget, confirmation)
    )

    assert response == "response"
    assert adapter.call[0] == "evaluate this"
    assert adapter.call[1] == RequestContext(
        snapshot=snapshot,
        budget=budget,
        confirmation_provider=confirmation,
    )


def test_rejected_tool_report_records_argument_shape_without_values(tmp_path) -> None:
    async def scenario() -> None:
        tools = StubGovernedTools(tmp_path)
        budget = RequestBudget.start(
            BudgetContext(
                limits=BudgetLimits(
                    total_tokens=100,
                    tool_calls=2,
                    retrieval_calls=0,
                    timeout_seconds=30,
                )
            )
        )

        with pytest.raises(ToolDeniedError):
            await tools.call_tool(
                "write_text_file",
                {"path": "draft.md", "secret_note": "do not reveal"},
                budget=budget,
            )

        attempt = tools.calls[-1]
        assert attempt["argument_keys"] == ["path", "secret_note"]
        assert attempt["argument_types"] == {"path": "str", "secret_note": "str"}
        assert attempt["missing_required_keys"] == ["content"]
        assert attempt["unexpected_keys"] == ["secret_note"]
        assert "do not reveal" not in repr(attempt)

    asyncio.run(scenario())


def test_confirmation_denial_is_not_reported_as_argument_validation_error(tmp_path) -> None:
    async def scenario() -> None:
        tools = StubGovernedTools(tmp_path)
        budget = RequestBudget.start(
            BudgetContext(
                limits=BudgetLimits(
                    total_tokens=100,
                    tool_calls=2,
                    retrieval_calls=0,
                    timeout_seconds=30,
                )
            )
        )

        with pytest.raises(ToolDeniedError):
            await tools.call_tool(
                "write_text_file",
                {"path": "draft.md", "content": "proposal"},
                budget=budget,
            )

        assert "validation_error_type" not in tools.calls[-1]

    asyncio.run(scenario())


def test_replanner_validation_report_omits_invalid_input_values() -> None:
    class Draft(BaseModel):
        count: int

    with pytest.raises(ValidationError) as caught:
        Draft.model_validate({"count": "sensitive-value"})

    class FailingReplanner:
        async def replan(self, request, reason, blackboard):
            del request, reason, blackboard
            raise caught.value

    recorder = RecordingPlanner(FailingReplanner())

    with pytest.raises(ValidationError):
        asyncio.run(recorder.replan(None, "verification_failed", None))

    diagnostic = recorder.validation_errors[0]
    assert diagnostic == {
        "phase": "replan",
        "error_type": "ValidationError",
        "fields": [{"location": ["count"], "error_type": "int_parsing"}],
    }
    assert "sensitive-value" not in repr(diagnostic)
