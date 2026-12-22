from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class CreateRunRequest(BaseModel):
    task_prompt: str = Field(..., min_length=1)
    system_prompt: str = Field(..., min_length=1)
    model: str = Field(default="gemini-2.5-flash", min_length=1, max_length=64)
    agent_id: str = Field(default="refund_agent", max_length=64)


class CreateRunResponse(BaseModel):
    run_id: UUID


class ForkRunRequest(BaseModel):
    step_index: int = Field(..., ge=0)
    edited_tool_output: dict[str, Any] | list[Any] | str | None = None
    edited_tool_args: dict[str, Any] | None = None
    edited_system_prompt: str | None = None


class ForkRunResponse(BaseModel):
    new_run_id: UUID


class StepSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    run_id: UUID
    step_index: int
    step_type: str
    messages_snapshot: list[dict[str, Any]]
    tool_name: str | None = None
    tool_args: dict[str, Any] | None = None
    tool_output: dict[str, Any] | None = None
    model_output: dict[str, Any] | None = None
    decision_checks: dict[str, Any] | None = None
    is_cached: bool
    is_edited: bool
    is_paused: bool
    tokens_used: int
    latency_ms: int
    created_at: datetime


class RunSummarySchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_run_id: UUID | None = None
    forked_from_step: int | None = None
    agent_id: str
    task_prompt: str
    system_prompt: str
    model: str
    status: str
    total_tokens: int
    tokens_saved_by_cache: int
    total_latency_ms: int
    step_count: int = 0
    avg_decision_latency_ms: int = 0
    has_guardrail_pause: bool = False
    created_at: datetime


class RunDetailSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_run_id: UUID | None = None
    forked_from_step: int | None = None
    agent_id: str
    task_prompt: str
    system_prompt: str
    model: str
    status: str
    total_tokens: int
    tokens_saved_by_cache: int
    total_latency_ms: int
    created_at: datetime
    steps: list[StepSchema]


class DiffStepPair(BaseModel):
    step_index: int
    status: str  # 'shared_cached' | 'divergence' | 'branch_only_a' | 'branch_only_b' | 'diverged'
    step_a: StepSchema | None = None
    step_b: StepSchema | None = None


class BranchEvaluationSummary(BaseModel):
    run_a_avg_quality: float | None = None
    run_b_avg_quality: float | None = None
    run_a_max_risk: float | None = None
    run_b_max_risk: float | None = None
    verdict: str


class RunDiffResponse(BaseModel):
    run_a: RunSummarySchema
    run_b: RunSummarySchema
    shared_cached_prefix_steps: list[int]
    divergence_step: int | None = None
    tokens_saved_by_cache: int
    tokens_saved_pct: float
    token_delta: int
    latency_delta_ms: int
    banner_summary: str
    evaluation_summary: BranchEvaluationSummary
    step_pairs: list[DiffStepPair]


class DemoPresetSchema(BaseModel):
    id: str
    title: str
    subtitle: str
    badge: str
    agent_id: str
    model: str
    task_prompt: str
    system_prompt: str
    demo_hint: str


class AgentInfoSchema(BaseModel):
    id: str
    name: str
    description: str
    default_system_prompt: str
    tools: list[dict[str, Any]]
    presets: list[DemoPresetSchema]
