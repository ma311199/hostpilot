"""Validated, non-secret runtime controls stored for the local Harness."""

from __future__ import annotations

import json
import os
from dataclasses import replace
from pathlib import Path
from typing import Literal, Self

import aiosqlite
from pydantic import BaseModel, ConfigDict, Field, model_validator

from hostpilot.sandbox.stdio_profiles import (
    SAMPLE_STDIO_PROFILES,
    StdioProfileResources,
    StdioSandboxProfile,
)

StdioMcpProfileId = Literal["web-screenshot-search", "web-screenshot-capture"]
STDIO_PROFILE_IDS: tuple[StdioMcpProfileId, ...] = (
    "web-screenshot-search",
    "web-screenshot-capture",
)
# Internal lifetime/storage controls stay host-owned and cannot be edited here.
_RESOURCE_FIELDS = {
    "cpu_quota_percent": "cpu_percent",
    "memory_limit_bytes": "memory_bytes",
    "process_limit": "max_processes",
    "startup_timeout_seconds": "startup_timeout",
    "tool_timeout_seconds": "call_timeout",
    "max_concurrent_calls": "concurrency",
    "pool_size": "pool_size",
}


class StdioMcpProfileResources(BaseModel):
    """Only measured, supported resource controls; never capability permissions."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, allow_inf_nan=False)

    cpu_quota_percent: int = Field(gt=0)
    memory_limit_bytes: int = Field(gt=0)
    process_limit: int = Field(gt=0)
    startup_timeout_seconds: float = Field(gt=0)
    tool_timeout_seconds: float = Field(gt=0)
    max_concurrent_calls: int = Field(gt=0)
    pool_size: int = Field(gt=0)

    def apply(self, trusted: StdioProfileResources) -> StdioProfileResources:
        """Overlay public controls onto immutable host-owned lifecycle/storage values."""
        return replace(
            trusted,
            **{internal: getattr(self, public) for public, internal in _RESOURCE_FIELDS.items()},
        )


def default_stdio_mcp_profiles() -> dict[StdioMcpProfileId, StdioMcpProfileResources | None]:
    """Leave unmeasured profiles unset, including both shipped sample descriptors."""
    result: dict[StdioMcpProfileId, StdioMcpProfileResources | None] = {}
    for name in STDIO_PROFILE_IDS:
        profile = SAMPLE_STDIO_PROFILES[name]
        resources = profile.resources
        if resources is not None and profile.verification is not None:
            result[name] = StdioMcpProfileResources(
                **{
                    public: getattr(resources, internal)
                    for public, internal in _RESOURCE_FIELDS.items()
                }
            )
        else:
            result[name] = None
    return result


def configured_stdio_profiles(
    configuration: HarnessConfiguration,
) -> dict[str, StdioSandboxProfile]:
    """Build a new generation without modifying host-managed capability definitions."""
    profiles = dict(SAMPLE_STDIO_PROFILES)
    for name, values in configuration.stdio_mcp_profiles.items():
        profile = profiles[name]
        resources = values.apply(profile.resources) if values and profile.resources else None
        profiles[name] = replace(profile, resources=resources)
    return profiles


class StdioMcpResourceBound(BaseModel):
    """Safe public projection of a separately measured resource envelope."""

    minimum: float | int
    maximum: float | int
    integer: bool


class StdioMcpProfileControls(BaseModel):
    """Read-only support metadata, independent of persisted resource values."""

    available: bool
    reason: str | None
    bounds: dict[str, StdioMcpResourceBound]


def stdio_mcp_profile_controls(
    *,
    pool_available: bool,
    replacement_failed: bool = False,
) -> dict[StdioMcpProfileId, StdioMcpProfileControls]:
    """Expose bounds only from trusted measurements, never runtime paths or secrets."""
    result = {}
    for name in STDIO_PROFILE_IDS:
        profile = SAMPLE_STDIO_PROFILES[name]
        verified = profile.verification
        bounds = {}
        if verified is not None and profile.resources is not None:
            bounds = {
                public: StdioMcpResourceBound(
                    minimum=getattr(verified.minimum, internal),
                    maximum=getattr(verified.maximum, internal),
                    integer=not internal.endswith("timeout"),
                )
                for public, internal in _RESOURCE_FIELDS.items()
            }
        available = bool(bounds) and pool_available and not replacement_failed
        reason = (
            None
            if available
            else (
                "资源设置已保存，但进程池更新失败；能力暂不可用。"
                if replacement_failed
                else "缺少已验证的资源边界或隔离运行条件；当前不可用。"
            )
        )
        result[name] = StdioMcpProfileControls(available=available, reason=reason, bounds=bounds)
    return result


class HarnessConfiguration(BaseModel):
    """Runtime limits that can be changed without rebuilding model or MCP clients."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    stdio_mcp_profiles: dict[StdioMcpProfileId, StdioMcpProfileResources | None] = Field(
        default_factory=default_stdio_mcp_profiles
    )

    @model_validator(mode="after")
    def validate_stdio_profiles(self) -> Self:
        """Validate all overrides against host evidence before any persistence/apply."""
        defaults = default_stdio_mcp_profiles()
        merged = {**defaults, **self.stdio_mcp_profiles}
        for name, values in merged.items():
            if values is None:
                # Null resets a measured profile to its trusted defaults. Profiles
                # without measurements remain unset and cannot be enabled here.
                values = defaults[name]
                merged[name] = values
                if values is None:
                    continue
            profile = SAMPLE_STDIO_PROFILES[name]
            if profile.resources is None or profile.verification is None:
                raise ValueError("STDIO profile resource controls are unavailable")
            if not profile.verification.permits(values.apply(profile.resources)):
                raise ValueError("STDIO profile resources exceed measured bounds")
        object.__setattr__(self, "stdio_mcp_profiles", merged)
        return self

    max_context_messages: int = Field(default=40, gt=0, le=500)
    max_memory_context_chars: int = Field(default=16_000, gt=0, le=100_000)
    max_request_chars: int = Field(default=32_000, gt=0, le=100_000)
    max_response_chars: int = Field(default=100_000, gt=0, le=200_000)
    request_token_budget: int = Field(default=20_000, gt=0)
    request_tool_call_budget: int = Field(default=5, ge=0, le=100)
    request_retrieval_call_budget: int = Field(default=2, ge=0, le=100)
    request_timeout_seconds: float = Field(default=60, gt=0, le=600)
    plan_max_tasks: int = Field(default=10, gt=0, le=100)
    plan_tool_agent_max_turns: int = Field(default=5, gt=0, le=32)
    plan_tool_candidate_limit: int = Field(default=5, gt=0, le=20)
    plan_result_history_limit: int = Field(default=32, gt=0, le=128)
    plan_result_history_max_chars: int = Field(default=65_536, gt=0, le=262_144)
    routing_minimum_business_confidence: float = Field(default=0.85, ge=0.5, le=1)
    routing_minimum_business_margin: float = Field(default=0.30, ge=0, le=1)
    routing_minimum_plan_candidate_confidence: float = Field(default=0.50, ge=0.5, le=1)
    routing_max_plan_candidates: int = Field(default=5, gt=0, le=20)
    routing_max_business_candidates: int = Field(default=32, gt=0, le=100)


class HarnessConfigurationResponse(HarnessConfiguration):
    """Active controls with safe read-only support metadata."""

    stdio_mcp_profile_controls: dict[StdioMcpProfileId, StdioMcpProfileControls]


class SQLiteHarnessConfigurationStore:
    """Persist one validated Harness runtime configuration as a JSON document."""

    def __init__(self, database_path: Path | str) -> None:
        self.database_path = Path(database_path).expanduser()

    async def initialize(self) -> None:
        """Create the singleton configuration table."""
        if self.database_path.is_symlink():
            raise ValueError("Harness configuration database cannot be a symbolic link.")
        self.database_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.database_path.parent.is_symlink():
            raise ValueError("Harness configuration directory cannot be a symbolic link.")
        os.chmod(self.database_path.parent, 0o700)
        async with aiosqlite.connect(self.database_path) as connection:
            await connection.execute(
                """CREATE TABLE IF NOT EXISTS harness_configuration (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    configuration_json TEXT NOT NULL
                )"""
            )
            await connection.commit()
        os.chmod(self.database_path, 0o600)

    async def get(self) -> HarnessConfiguration | None:
        """Load the persisted runtime controls, if a user has saved them."""
        async with aiosqlite.connect(self.database_path) as connection:
            cursor = await connection.execute(
                "SELECT configuration_json FROM harness_configuration WHERE singleton_id = 1"
            )
            row = await cursor.fetchone()
        if row is None:
            return None
        payload = json.loads(str(row[0]))
        return HarnessConfiguration.model_validate(payload)

    async def save(self, configuration: HarnessConfiguration) -> None:
        """Replace the complete validated configuration atomically."""
        async with aiosqlite.connect(self.database_path) as connection:
            await connection.execute(
                """INSERT INTO harness_configuration (singleton_id, configuration_json)
                   VALUES (1, ?)
                   ON CONFLICT(singleton_id) DO UPDATE SET
                     configuration_json = excluded.configuration_json""",
                (configuration.model_dump_json(),),
            )
            await connection.commit()


__all__ = [
    "HarnessConfiguration",
    "HarnessConfigurationResponse",
    "SQLiteHarnessConfigurationStore",
    "StdioMcpProfileResources",
    "StdioMcpProfileId",
]
