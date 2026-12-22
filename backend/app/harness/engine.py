from __future__ import annotations

import asyncio
import copy
import json
import logging
import time
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings, get_settings
from app.db.models import Run, Step
from app.harness.decisions import DecisionAdapter
from app.harness.events import RunEventBus, event_bus
from app.harness.llm_client import LLMClient
from app.harness.tools import AgentDefinition, AgentRegistry, registry
from app.schemas.runs import StepSchema

logger = logging.getLogger(__name__)


def validate_message_history(messages: list[dict[str, Any]]) -> None:
    """Assert strict OpenAI/Anthropic conversation ordering invariants.

    Rules verified:
      1. Starts with `system` followed by `user`.
      2. Every `assistant` message containing `tool_calls` is immediately followed
         by `tool` role responses matching every `tool_call_id` (unless it is the
         final pending turn awaiting tool execution).
      3. No orphaned `tool` message appears without a matching preceding assistant tool call.
    """
    if len(messages) < 2:
        raise ValueError("Message history must contain at least system and user messages.")
    if messages[0].get("role") != "system" or messages[1].get("role") != "user":
        raise ValueError("Message history must begin with [system, user].")

    pending_ids: list[str] = []
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        if role == "assistant":
            if pending_ids:
                raise ValueError(
                    f"Message {idx}: assistant turn arrived while tool_call_ids {pending_ids} were unresolved."
                )
            tcs = msg.get("tool_calls") or []
            pending_ids = [str(tc["id"]) for tc in tcs]
        elif role == "tool":
            tc_id = str(msg.get("tool_call_id", ""))
            if not pending_ids or tc_id not in pending_ids:
                raise ValueError(
                    f"Message {idx}: orphaned tool response for tool_call_id={tc_id!r} "
                    f"(expected one of {pending_ids})."
                )
            pending_ids.remove(tc_id)
        elif role == "user" and idx > 1 and pending_ids:
            raise ValueError(
                f"Message {idx}: user message interrupted unresolved tool_call_ids {pending_ids}."
            )


class HarnessEngine:
    """Core append-only state-transition runtime and step interceptor."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        *,
        settings: Settings | None = None,
        agent_registry: AgentRegistry | None = None,
        llm_client: LLMClient | None = None,
        decision_adapter: DecisionAdapter | None = None,
        bus: RunEventBus | None = None,
        emit_delay_ms: int | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings or get_settings()
        self.registry = agent_registry or registry
        self.llm_client = llm_client or LLMClient(self.settings)
        self.decisions = decision_adapter or DecisionAdapter(self.settings)
        self.bus = bus or event_bus
        self.emit_delay_ms = (
            self.settings.stream_step_delay_ms if emit_delay_ms is None else emit_delay_ms
        )

    @staticmethod
    def _serialize_step(step: Step) -> dict[str, Any]:
        return StepSchema.model_validate(step).model_dump(mode="json")

    async def execute_run(self, run_id: uuid.UUID) -> Run:
        """Execute a fresh agent run from step 0 until completion, pause, or failure."""
        async with self.session_factory() as session:
            run = await session.get(Run, run_id)
            if run is None:
                raise ValueError(f"Run {run_id} not found")
            agent = self.registry.get(run.agent_id)
            messages: list[dict[str, Any]] = [
                {"role": "system", "content": run.system_prompt},
                {"role": "user", "content": run.task_prompt},
            ]
        return await self.run_loop_from(
            run_id=run_id,
            agent=agent,
            messages=messages,
            start_step_index=0,
        )

    async def run_loop_from(
        self,
        *,
        run_id: uuid.UUID,
        agent: AgentDefinition,
        messages: list[dict[str, Any]],
        start_step_index: int,
        mark_first_step_edited: bool = False,
    ) -> Run:
        """Execute atomic `llm_call` / `tool_call` / `final_answer` steps from `start_step_index`."""
        run_id_str = str(run_id)
        step_index = start_step_index
        is_first = True

        async with self.session_factory() as session:
            run = await session.get(Run, run_id)
            if run is None:
                raise ValueError(f"Run {run_id} not found")
            requested_model = run.model

        try:
            while step_index < self.settings.max_steps_per_run:
                validate_message_history(messages)

                # 1. Confidence-based model routing via Gemini Decisions 2
                routing_check = await self.decisions.route_model(messages, requested_model)
                active_model = routing_check["selected_model"]

                await self.bus.publish(
                    run_id_str,
                    "step_started",
                    {
                        "run_id": run_id_str,
                        "step_index": step_index,
                        "step_type": "llm_call",
                        "model": active_model,
                    },
                )
                if self.emit_delay_ms > 0:
                    await asyncio.sleep(self.emit_delay_ms / 1000.0)

                # Snapshot exact messages sent to model BEFORE invoking LLM
                messages_before_llm = copy.deepcopy(messages)
                llm_resp = await self.llm_client.generate(
                    messages=messages_before_llm,
                    tools=agent.tools,
                    model=active_model,
                    step_index=step_index,
                )

                step_type = "llm_call" if llm_resp.tool_calls else "final_answer"
                model_output_payload = {
                    "role": "assistant",
                    "content": llm_resp.content,
                    "tool_calls": llm_resp.tool_calls,
                    "provider": llm_resp.provider,
                    "model_used": llm_resp.model_used,
                    "prompt_tokens": llm_resp.prompt_tokens,
                    "completion_tokens": llm_resp.completion_tokens,
                    "aborted": llm_resp.aborted,
                }

                # 2. Inline trajectory evaluator right after LLM output
                eval_check = await self.decisions.evaluate_step(
                    step_type=step_type,
                    step_payload=model_output_payload,
                    messages=messages_before_llm,
                )
                decision_checks = {
                    "model_routing": routing_check,
                    "trajectory_eval": eval_check,
                }

                step = Step(
                    id=uuid.uuid4(),
                    run_id=run_id,
                    step_index=step_index,
                    step_type=step_type,
                    messages_snapshot=messages_before_llm,
                    model_output=model_output_payload,
                    decision_checks=decision_checks,
                    is_cached=False,
                    is_edited=mark_first_step_edited and is_first,
                    is_paused=False,
                    tokens_used=llm_resp.total_tokens,
                    latency_ms=llm_resp.latency_ms,
                )
                is_first = False

                async with self.session_factory() as session:
                    session.add(step)
                    db_run = await session.get(Run, run_id)
                    assert db_run is not None
                    db_run.total_tokens += step.tokens_used
                    db_run.total_latency_ms += step.latency_ms
                    if step_type == "final_answer":
                        db_run.status = "failed" if llm_resp.aborted else "completed"
                    await session.commit()
                    await session.refresh(step)
                    await session.refresh(db_run)

                await self.bus.publish(run_id_str, "step_completed", self._serialize_step(step))

                # Append assistant turn to live message history
                assistant_msg: dict[str, Any] = {"role": "assistant", "content": llm_resp.content}
                if llm_resp.tool_calls:
                    assistant_msg["tool_calls"] = llm_resp.tool_calls
                messages.append(assistant_msg)
                step_index += 1

                if step_type == "final_answer":
                    await self.bus.publish(
                        run_id_str,
                        "run_finished",
                        {
                            "run_id": run_id_str,
                            "status": db_run.status,
                            "total_tokens": db_run.total_tokens,
                            "tokens_saved_by_cache": db_run.tokens_saved_by_cache,
                            "total_latency_ms": db_run.total_latency_ms,
                        },
                    )
                    return db_run

                # Execute each requested tool call as its own atomic intercepted step
                for tc in llm_resp.tool_calls:
                    tool_fn = tc["function"]
                    tool_name = tool_fn["name"]
                    raw_args = tool_fn.get("arguments", "{}")
                    tool_args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
                    call_id = tc["id"]

                    paused, updated_run = await self.execute_tool_step(
                        run_id=run_id,
                        agent=agent,
                        messages=messages,
                        step_index=step_index,
                        tool_name=tool_name,
                        tool_args=tool_args,
                        tool_call_id=call_id,
                        is_edited=False,
                    )
                    step_index += 1
                    if paused:
                        return updated_run

            # Guard against infinite loops
            async with self.session_factory() as session:
                db_run = await session.get(Run, run_id)
                assert db_run is not None
                db_run.status = "failed"
                await session.commit()
                await session.refresh(db_run)
            await self.bus.publish(
                run_id_str,
                "run_finished",
                {"run_id": run_id_str, "status": "failed", "reason": "max_steps_exceeded"},
            )
            return db_run

        except Exception as exc:
            logger.exception("Harness run %s failed with unhandled error", run_id_str)
            async with self.session_factory() as session:
                db_run = await session.get(Run, run_id)
                if db_run is not None:
                    db_run.status = "failed"
                    await session.commit()
                    await session.refresh(db_run)
            await self.bus.publish(
                run_id_str,
                "run_finished",
                {"run_id": run_id_str, "status": "failed", "error": str(exc)},
            )
            raise

    async def execute_tool_step(
        self,
        *,
        run_id: uuid.UUID,
        agent: AgentDefinition,
        messages: list[dict[str, Any]],
        step_index: int,
        tool_name: str,
        tool_args: dict[str, Any],
        tool_call_id: str,
        is_edited: bool = False,
    ) -> tuple[bool, Run]:
        """Intercept a single `tool_call` step with pre-tool guardrails + post-step eval."""
        run_id_str = str(run_id)
        tool_spec = agent.get_tool(tool_name)
        if tool_spec is None:
            raise ValueError(f"Tool '{tool_name}' is not registered on agent '{agent.id}'")

        await self.bus.publish(
            run_id_str,
            "step_started",
            {
                "run_id": run_id_str,
                "step_index": step_index,
                "step_type": "tool_call",
                "tool_name": tool_name,
            },
        )
        if self.emit_delay_ms > 0:
            await asyncio.sleep(self.emit_delay_ms / 1000.0)

        messages_snapshot = copy.deepcopy(messages)
        decision_checks: dict[str, Any] = {}

        # Pre-tool guardrail for state-mutating tools
        if tool_spec.mutating:
            guardrail = await self.decisions.check_tool_call(
                tool_spec=tool_spec,
                tool_args=tool_args,
                messages=messages_snapshot,
            )
            decision_checks["pre_tool_guardrail"] = guardrail

            if guardrail["blocked"]:
                blocked_output = {
                    "status": "BLOCKED_BY_GUARDRAIL",
                    "tool_executed": False,
                    "message": (
                        f"Pre-tool guardrail paused `{tool_name}` before mutating state "
                        f"({', '.join(guardrail['triggered_rules'])})."
                    ),
                    "hint": (
                        "Edit the tool arguments in the Inspector to comply with policy "
                        "and click Fork & Replay from this step."
                    ),
                }
                step = Step(
                    id=uuid.uuid4(),
                    run_id=run_id,
                    step_index=step_index,
                    step_type="tool_call",
                    messages_snapshot=messages_snapshot,
                    tool_name=tool_name,
                    tool_args=tool_args,
                    tool_output=blocked_output,
                    decision_checks=decision_checks,
                    is_cached=False,
                    is_edited=is_edited,
                    is_paused=True,
                    tokens_used=0,
                    latency_ms=guardrail["latency_ms"],
                )
                async with self.session_factory() as session:
                    session.add(step)
                    db_run = await session.get(Run, run_id)
                    assert db_run is not None
                    db_run.status = "paused"
                    db_run.total_latency_ms += step.latency_ms
                    await session.commit()
                    await session.refresh(step)
                    await session.refresh(db_run)

                serialized = self._serialize_step(step)
                await self.bus.publish(run_id_str, "step_paused", serialized)
                await self.bus.publish(
                    run_id_str,
                    "run_finished",
                    {
                        "run_id": run_id_str,
                        "status": "paused",
                        "paused_at_step": step_index,
                        "total_tokens": db_run.total_tokens,
                        "tokens_saved_by_cache": db_run.tokens_saved_by_cache,
                        "total_latency_ms": db_run.total_latency_ms,
                    },
                )
                return True, db_run

        # Safe to execute tool handler
        t0 = time.perf_counter()
        try:
            tool_output = tool_spec.handler(**tool_args)
        except Exception as exc:
            tool_output = {"error": str(exc), "tool_name": tool_name}
        tool_latency_ms = max(2, int((time.perf_counter() - t0) * 1000))

        # Inline trajectory evaluator on tool output
        eval_check = await self.decisions.evaluate_step(
            step_type="tool_call",
            step_payload={"tool_name": tool_name, "tool_args": tool_args, "tool_output": tool_output},
            messages=messages_snapshot,
        )
        decision_checks["trajectory_eval"] = eval_check

        step = Step(
            id=uuid.uuid4(),
            run_id=run_id,
            step_index=step_index,
            step_type="tool_call",
            messages_snapshot=messages_snapshot,
            tool_name=tool_name,
            tool_args=tool_args,
            tool_output=tool_output,
            decision_checks=decision_checks,
            is_cached=False,
            is_edited=is_edited,
            is_paused=False,
            tokens_used=0,
            latency_ms=tool_latency_ms,
        )

        async with self.session_factory() as session:
            session.add(step)
            db_run = await session.get(Run, run_id)
            assert db_run is not None
            db_run.total_latency_ms += step.latency_ms
            await session.commit()
            await session.refresh(step)
            await session.refresh(db_run)

        messages.append(
            {
                "role": "tool",
                "tool_call_id": tool_call_id,
                "name": tool_name,
                "content": json.dumps(tool_output, default=str),
            }
        )
        await self.bus.publish(run_id_str, "step_completed", self._serialize_step(step))
        return False, db_run

    async def load_run_steps(self, run_id: uuid.UUID) -> list[Step]:
        async with self.session_factory() as session:
            res = await session.execute(
                select(Step).where(Step.run_id == run_id).order_by(Step.step_index.asc())
            )
            return list(res.scalars().all())
