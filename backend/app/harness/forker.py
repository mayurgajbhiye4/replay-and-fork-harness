from __future__ import annotations

import asyncio
import copy
import json
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Run, Step
from app.harness.engine import HarnessEngine, validate_message_history
from app.schemas.runs import StepSchema


def _find_matching_tool_call_id(
    messages: list[dict[str, Any]],
    tool_name: str | None,
) -> str:
    """Locate the exact tool_call_id from the most recent assistant message."""
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                if tool_name is None or tc.get("function", {}).get("name") == tool_name:
                    return str(tc["id"])
            return str(msg["tool_calls"][0]["id"])
    return "call_fork_patched_0"


def _patch_assistant_tool_args(
    messages: list[dict[str, Any]],
    tool_call_id: str,
    new_args: dict[str, Any],
) -> None:
    """Keep assistant tool_calls arguments synchronized with patched tool_args."""
    for msg in reversed(messages):
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                if str(tc.get("id")) == tool_call_id:
                    tc["function"]["arguments"] = json.dumps(new_args)
                    return


class RunForker:
    """Zero-token prefix cloner, message-history patcher, and live branch resumer.

    Invariants enforced:
      - Steps 0 .. (step_index - 1) are copied directly from the parent run with
        `is_cached = True`, `tokens_used = 0`, and `decision_checks` copied verbatim
        (zero LLM calls and zero decision-check re-billing).
      - At `step_index`, the user's edited payload (`edited_tool_output`,
        `edited_tool_args`, or `edited_system_prompt`) is spliced in while preserving
        strict `assistant(tool_calls)` -> `tool` message ordering.
      - Live execution resumes from `step_index + 1` (or live re-evaluation of
        `step_index` when patching blocked tool arguments or editing an LLM prompt).
    """

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        engine: HarnessEngine,
    ) -> None:
        self.session_factory = session_factory
        self.engine = engine

    async def create_fork_record(
        self,
        *,
        parent_run_id: uuid.UUID,
        step_index: int,
        edited_system_prompt: str | None = None,
    ) -> Run:
        async with self.session_factory() as session:
            parent = await session.get(Run, parent_run_id)
            if parent is None:
                raise ValueError(f"Parent run {parent_run_id} not found")

            res = await session.execute(
                select(Step)
                .where(Step.run_id == parent_run_id)
                .order_by(Step.step_index.asc())
            )
            parent_steps = list(res.scalars().all())
            if not any(s.step_index == step_index for s in parent_steps):
                raise ValueError(
                    f"Step index {step_index} does not exist on parent run {parent_run_id}"
                )

            new_run = Run(
                id=uuid.uuid4(),
                parent_run_id=parent.id,
                forked_from_step=step_index,
                agent_id=parent.agent_id,
                task_prompt=parent.task_prompt,
                system_prompt=edited_system_prompt or parent.system_prompt,
                model=parent.model,
                status="running",
                total_tokens=0,
                tokens_saved_by_cache=0,
                total_latency_ms=0,
            )
            session.add(new_run)
            await session.commit()
            await session.refresh(new_run)
            return new_run

    async def execute_fork(
        self,
        *,
        new_run_id: uuid.UUID,
        parent_run_id: uuid.UUID,
        step_index: int,
        edited_tool_output: dict[str, Any] | list[Any] | str | None = None,
        edited_tool_args: dict[str, Any] | None = None,
        edited_system_prompt: str | None = None,
    ) -> Run:
        new_run_id_str = str(new_run_id)

        async with self.session_factory() as session:
            parent = await session.get(Run, parent_run_id)
            new_run = await session.get(Run, new_run_id)
            if parent is None or new_run is None:
                raise ValueError("Parent or forked run not found")

            res = await session.execute(
                select(Step)
                .where(Step.run_id == parent_run_id)
                .order_by(Step.step_index.asc())
            )
            parent_steps = list(res.scalars().all())

        agent = self.engine.registry.get(parent.agent_id)
        prefix_steps = [s for s in parent_steps if s.step_index < step_index]
        target_step = next((s for s in parent_steps if s.step_index == step_index), None)
        if target_step is None:
            raise ValueError(f"Step {step_index} not found on parent run {parent_run_id}")

        # --------------------------------------------------------------
        # Phase 1: Clone cached prefix (0 LLM tokens, 0 decision checks)
        # --------------------------------------------------------------
        tokens_saved = 0
        cloned_steps: list[Step] = []
        for src in prefix_steps:
            tokens_saved += src.tokens_used
            cached_checks = copy.deepcopy(src.decision_checks) if src.decision_checks else None
            if cached_checks is not None:
                cached_checks["replayed_from_cache"] = True

            cloned = Step(
                id=uuid.uuid4(),
                run_id=new_run_id,
                step_index=src.step_index,
                step_type=src.step_type,
                messages_snapshot=copy.deepcopy(src.messages_snapshot),
                tool_name=src.tool_name,
                tool_args=copy.deepcopy(src.tool_args),
                tool_output=copy.deepcopy(src.tool_output),
                model_output=copy.deepcopy(src.model_output),
                decision_checks=cached_checks,
                is_cached=True,
                is_edited=False,
                is_paused=False,
                tokens_used=0,  # Never re-bill cached prefix steps
                latency_ms=0,
            )
            cloned_steps.append(cloned)

        async with self.session_factory() as session:
            for c in cloned_steps:
                session.add(c)
            db_run = await session.get(Run, new_run_id)
            assert db_run is not None
            db_run.tokens_saved_by_cache = tokens_saved
            await session.commit()

        # Stream cached steps immediately so UI lights them up in sequence
        for c in cloned_steps:
            await self.engine.bus.publish(
                new_run_id_str,
                "step_completed",
                StepSchema.model_validate(c).model_dump(mode="json"),
            )
            if self.engine.emit_delay_ms > 0:
                await asyncio.sleep(min(0.06, self.engine.emit_delay_ms / 3000.0))

        # --------------------------------------------------------------
        # Phase 2: Patch state at `step_index` & rebuild valid history
        # --------------------------------------------------------------
        rebuilt_messages = copy.deepcopy(target_step.messages_snapshot)
        if edited_system_prompt and rebuilt_messages and rebuilt_messages[0].get("role") == "system":
            rebuilt_messages[0]["content"] = edited_system_prompt

        if target_step.step_type == "tool_call":
            tool_name = target_step.tool_name or ""
            tool_call_id = _find_matching_tool_call_id(rebuilt_messages, tool_name)

            # Case A: Patching tool_args (e.g., recovering from a guardrail auto-pause!)
            if edited_tool_args is not None and edited_tool_output is None:
                _patch_assistant_tool_args(rebuilt_messages, tool_call_id, edited_tool_args)
                paused, updated_run = await self.engine.execute_tool_step(
                    run_id=new_run_id,
                    agent=agent,
                    messages=rebuilt_messages,
                    step_index=step_index,
                    tool_name=tool_name,
                    tool_args=edited_tool_args,
                    tool_call_id=tool_call_id,
                    is_edited=True,
                )
                if paused:
                    return updated_run
                validate_message_history(rebuilt_messages)
                return await self.engine.run_loop_from(
                    run_id=new_run_id,
                    agent=agent,
                    messages=rebuilt_messages,
                    start_step_index=step_index + 1,
                )

            # Case B: Swapping edited_tool_output directly at Step N
            patched_output: Any
            if edited_tool_output is not None:
                if isinstance(edited_tool_output, str):
                    try:
                        patched_output = json.loads(edited_tool_output)
                    except json.JSONDecodeError:
                        patched_output = {"value": edited_tool_output}
                else:
                    patched_output = edited_tool_output
            else:
                patched_output = copy.deepcopy(target_step.tool_output)

            if not isinstance(patched_output, dict):
                patched_output = {"value": patched_output}

            patched_args = (
                copy.deepcopy(edited_tool_args)
                if edited_tool_args is not None
                else copy.deepcopy(target_step.tool_args)
            )
            if edited_tool_args is not None:
                _patch_assistant_tool_args(rebuilt_messages, tool_call_id, edited_tool_args)

            # Live trajectory evaluation on the edited step (never on cached prefix!)
            eval_check = await self.engine.decisions.evaluate_step(
                step_type="tool_call",
                step_payload={
                    "tool_name": tool_name,
                    "tool_args": patched_args,
                    "tool_output": patched_output,
                    "edited_by_user": True,
                },
                messages=rebuilt_messages,
            )

            edited_step = Step(
                id=uuid.uuid4(),
                run_id=new_run_id,
                step_index=step_index,
                step_type="tool_call",
                messages_snapshot=copy.deepcopy(rebuilt_messages),
                tool_name=tool_name,
                tool_args=patched_args,
                tool_output=patched_output,
                decision_checks={"trajectory_eval": eval_check},
                is_cached=False,
                is_edited=True,
                is_paused=False,
                tokens_used=0,
                latency_ms=eval_check["latency_ms"],
            )

            async with self.session_factory() as session:
                session.add(edited_step)
                db_run = await session.get(Run, new_run_id)
                assert db_run is not None
                db_run.total_latency_ms += edited_step.latency_ms
                await session.commit()
                await session.refresh(edited_step)

            await self.engine.bus.publish(
                new_run_id_str,
                "step_completed",
                StepSchema.model_validate(edited_step).model_dump(mode="json"),
            )

            # Append edited tool output as the exact matching `tool` role message
            rebuilt_messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool_call_id,
                    "name": tool_name,
                    "content": json.dumps(patched_output, default=str),
                }
            )
            validate_message_history(rebuilt_messages)

            return await self.engine.run_loop_from(
                run_id=new_run_id,
                agent=agent,
                messages=rebuilt_messages,
                start_step_index=step_index + 1,
            )

        # Case C: Forking from an `llm_call` or `final_answer` step (e.g., edited system prompt)
        validate_message_history(rebuilt_messages)
        return await self.engine.run_loop_from(
            run_id=new_run_id,
            agent=agent,
            messages=rebuilt_messages,
            start_step_index=step_index,
            mark_first_step_edited=True,
        )
