import asyncio
import json
import sqlite3

import pytest
from pydantic import ValidationError

from hostpilot.persistence.harness_configuration import (
    HarnessConfiguration,
    SQLiteHarnessConfigurationStore,
)


def test_harness_configuration_store_persists_validated_settings(tmp_path) -> None:
    store = SQLiteHarnessConfigurationStore(tmp_path / "data" / "hostpilot.sqlite3")
    configuration = HarnessConfiguration(
        max_context_messages=25,
        request_token_budget=12_000,
        request_timeout_seconds=45,
        plan_max_tasks=10,
        plan_tool_agent_max_turns=5,
        plan_tool_candidate_limit=4,
        routing_minimum_business_confidence=0.82,
        routing_minimum_business_margin=0.25,
        routing_minimum_plan_candidate_confidence=0.5,
        routing_max_plan_candidates=5,
        routing_max_business_candidates=24,
    )

    async def save_and_reload() -> HarnessConfiguration | None:
        await store.initialize()
        assert await store.get() is None
        await store.save(configuration)
        second_store = SQLiteHarnessConfigurationStore(store.database_path)
        return await second_store.get()

    assert asyncio.run(save_and_reload()) == configuration


def test_harness_configuration_rejects_out_of_range_budgets() -> None:
    with pytest.raises(ValidationError):
        HarnessConfiguration(request_tool_call_budget=101)
    with pytest.raises(ValidationError):
        HarnessConfiguration(routing_minimum_business_confidence=0.49)
    with pytest.raises(ValidationError):
        HarnessConfiguration(routing_minimum_plan_candidate_confidence=0.49)


def test_harness_configuration_defaults_and_validates_plan_result_history_limits() -> None:
    configuration = HarnessConfiguration()

    assert configuration.plan_result_history_limit == 32
    assert configuration.plan_result_history_max_chars == 65_536
    assert HarnessConfiguration(plan_result_history_limit=1).plan_result_history_limit == 1
    assert HarnessConfiguration(plan_result_history_limit=128).plan_result_history_limit == 128
    assert HarnessConfiguration(plan_result_history_max_chars=1).plan_result_history_max_chars == 1
    assert (
        HarnessConfiguration(plan_result_history_max_chars=262_144).plan_result_history_max_chars
        == 262_144
    )
    with pytest.raises(ValidationError):
        HarnessConfiguration(plan_result_history_limit=0)
    with pytest.raises(ValidationError):
        HarnessConfiguration(plan_result_history_limit=129)
    with pytest.raises(ValidationError):
        HarnessConfiguration(plan_result_history_max_chars=0)
    with pytest.raises(ValidationError):
        HarnessConfiguration(plan_result_history_max_chars=262_145)


def test_harness_configuration_loads_defaults_for_pre_history_limit_records(tmp_path) -> None:
    store = SQLiteHarnessConfigurationStore(tmp_path / "data" / "hostpilot.sqlite3")
    legacy_payload = HarnessConfiguration().model_dump(
        exclude={"plan_result_history_limit", "plan_result_history_max_chars"}
    )

    async def save_legacy_configuration() -> HarnessConfiguration | None:
        await store.initialize()
        with sqlite3.connect(store.database_path) as connection:
            connection.execute(
                "INSERT INTO harness_configuration (singleton_id, configuration_json) "
                "VALUES (1, ?)",
                (json.dumps(legacy_payload),),
            )
        return await store.get()

    restored = asyncio.run(save_legacy_configuration())

    assert restored is not None
    assert restored.plan_result_history_limit == 32
    assert restored.plan_result_history_max_chars == 65_536


def test_harness_configuration_store_rejects_database_symlink(tmp_path) -> None:
    target = tmp_path / "target.sqlite3"
    target.touch()
    database_path = tmp_path / "linked.sqlite3"
    database_path.symlink_to(target)
    store = SQLiteHarnessConfigurationStore(database_path)

    with pytest.raises(ValueError, match="database cannot be a symbolic link"):
        asyncio.run(store.initialize())


def test_harness_configuration_store_rejects_directory_symlink(tmp_path) -> None:
    target_directory = tmp_path / "target"
    target_directory.mkdir()
    linked_directory = tmp_path / "linked"
    linked_directory.symlink_to(target_directory, target_is_directory=True)
    store = SQLiteHarnessConfigurationStore(linked_directory / "hostpilot.sqlite3")

    with pytest.raises(ValueError, match="directory cannot be a symbolic link"):
        asyncio.run(store.initialize())


def test_stdio_profiles_default_unset_and_legacy_load(tmp_path) -> None:
    configuration = HarnessConfiguration()
    assert configuration.model_dump()["stdio_mcp_profiles"] == {
        "web-screenshot-search": None,
        "web-screenshot-capture": None,
    }
    store = SQLiteHarnessConfigurationStore(tmp_path / "data" / "hostpilot.sqlite3")

    async def legacy_reload():
        await store.initialize()
        with sqlite3.connect(store.database_path) as connection:
            connection.execute(
                "INSERT INTO harness_configuration VALUES (1, ?)",
                (json.dumps({"request_token_budget": 1234}),),
            )
        return await store.get()

    restored = asyncio.run(legacy_reload())
    assert restored is not None
    assert restored.stdio_mcp_profiles == configuration.stdio_mcp_profiles


@pytest.mark.parametrize(
    "profiles",
    [
        {"unknown": None},
        {"web-screenshot-search": {"cpu_quota_percent": 50}},
        {"web-screenshot-search": {"mounts": ["/home"]}},
        {"web-screenshot-search": {"temporary_storage_bytes": 1024}},
    ],
)
def test_stdio_profiles_reject_unverified_values_and_permissions(profiles) -> None:
    with pytest.raises(ValidationError):
        HarnessConfiguration(stdio_mcp_profiles=profiles)


def measured_profiles(monkeypatch):
    """Synthetic trusted evidence only; these are not sample or host measurements."""
    from dataclasses import replace

    from hostpilot.persistence import harness_configuration as module
    from hostpilot.sandbox.stdio_profiles import (
        SAMPLE_STDIO_PROFILES,
        StdioProfileResources,
        StdioProfileVerification,
    )

    low = StdioProfileResources(10, 1024, 2, 4096, 1, 2, 3, 4, 5, 1, 1)
    high = StdioProfileResources(20, 2048, 4, 8192, 2, 4, 6, 8, 10, 2, 2)
    profiles = dict(SAMPLE_STDIO_PROFILES)
    profiles["web-screenshot-search"] = replace(
        profiles["web-screenshot-search"],
        resources=low,
        verification=StdioProfileVerification("synthetic-test", "test-controller", low, high),
    )
    monkeypatch.setattr(module, "SAMPLE_STDIO_PROFILES", profiles)
    return profiles


def test_stdio_profiles_validate_measured_bounds_and_atomic_reload(tmp_path, monkeypatch) -> None:
    measured_profiles(monkeypatch)
    values = {
        "cpu_quota_percent": 20,
        "memory_limit_bytes": 2048,
        "process_limit": 4,
        "startup_timeout_seconds": 2,
        "tool_timeout_seconds": 4,
        "max_concurrent_calls": 2,
        "pool_size": 2,
    }
    configuration = HarnessConfiguration(stdio_mcp_profiles={"web-screenshot-search": values})
    store = SQLiteHarnessConfigurationStore(tmp_path / "data" / "hostpilot.sqlite3")

    async def save_reload():
        await store.initialize()
        await store.save(configuration)
        return await SQLiteHarnessConfigurationStore(store.database_path).get()

    assert asyncio.run(save_reload()) == configuration
    for field, invalid in [
        ("cpu_quota_percent", 21),
        ("memory_limit_bytes", 1023),
        ("process_limit", True),
        ("pool_size", 1.5),
        ("tool_timeout_seconds", float("nan")),
        ("max_concurrent_calls", 3),
        ("temporary_bytes", 8192),
    ]:
        with pytest.raises(ValidationError):
            HarnessConfiguration(
                stdio_mcp_profiles={
                    "web-screenshot-search": {**values, field: invalid},
                }
            )


def test_stdio_measured_null_restores_trusted_defaults(monkeypatch) -> None:
    """Null cannot disable a measured profile while retaining available controls."""
    measured_profiles(monkeypatch)
    configuration = HarnessConfiguration(
        stdio_mcp_profiles={
            "web-screenshot-search": None,
            "web-screenshot-capture": None,
        }
    )
    resources = configuration.stdio_mcp_profiles["web-screenshot-search"]
    assert resources is not None
    assert resources.cpu_quota_percent == 10
    assert resources.memory_limit_bytes == 1024
    assert configuration.stdio_mcp_profiles["web-screenshot-capture"] is None
