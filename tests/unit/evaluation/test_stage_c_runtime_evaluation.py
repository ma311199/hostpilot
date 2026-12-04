from __future__ import annotations

import asyncio
import runpy
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from hostpilot.budget import RequestBudget
from hostpilot.contracts import BudgetContext, BudgetLimits, ContextSnapshot, ToolRetryClass
from hostpilot.runtime import RequestContext

_SCRIPT_PATH = Path(__file__).resolve().parents[3] / "scripts/evaluate_stage_c_runtime.py"
_SCRIPT = runpy.run_path(str(_SCRIPT_PATH))
respond_to_case = _SCRIPT["_respond_to_case"]
StubGovernedTools = _SCRIPT["StubGovernedTools"]
RecordingPlanner = _SCRIPT["RecordingPlanner"]
ToolDeniedError = _SCRIPT["ToolDeniedError"]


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
