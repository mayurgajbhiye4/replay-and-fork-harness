from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import get_settings
from app.db.models import Run, Step
from app.db.session import AsyncSessionLocal, get_db
from app.harness.engine import HarnessEngine
from app.harness.events import event_bus
from app.harness.forker import RunForker
from app.harness.tools import registry
from app.schemas.runs import (
    AgentInfoSchema,
    BranchEvaluationSummary,
    CreateRunRequest,
    CreateRunResponse,
    DemoPresetSchema,
    DiffStepPair,
    ForkRunRequest,
    ForkRunResponse,
    RunDetailSchema,
    RunDiffResponse,
    RunSummarySchema,
    StepSchema,
)

router = APIRouter(prefix="/api", tags=["runs"])

# Keep strong references to background asyncio tasks so GC never cancels them
_background_tasks: set[asyncio.Task[Any]] = set()


def _track_task(task: asyncio.Task[Any]) -> None:
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)


def _get_engine(request: Request) -> HarnessEngine:
    eng = getattr(request.app.state, "harness_engine", None)
    if eng is None:
        session_factory = getattr(request.app.state, "session_factory", AsyncSessionLocal)
        eng = HarnessEngine(session_factory=session_factory)
        request.app.state.harness_engine = eng
    return eng


def _get_forker(request: Request) -> RunForker:
    forker = getattr(request.app.state, "run_forker", None)
    if forker is None:
        eng = _get_engine(request)
        forker = RunForker(session_factory=eng.session_factory, engine=eng)
        request.app.state.run_forker = forker
    return forker


def _extract_step_decision_metrics(steps: list[Step]) -> tuple[int, bool, float | None, float | None]:
    latencies: list[int] = []
    qualities: list[float] = []
    risks: list[float] = []
    has_pause = False

    for s in steps:
        if s.is_paused:
            has_pause = True
        dc = s.decision_checks or {}
        if s.is_cached:
            continue
        for key in ("pre_tool_guardrail", "trajectory_eval", "model_routing"):
            block = dc.get(key)
            if isinstance(block, dict):
                if isinstance(block.get("latency_ms"), (int, float)):
                    latencies.append(int(block["latency_ms"]))
                if key == "pre_tool_guardrail" and isinstance(block.get("max_risk"), (int, float)):
                    risks.append(float(block["max_risk"]))
                if key == "trajectory_eval":
                    q = block.get("checks", {}).get("step_quality", {}).get("score")
                    if isinstance(q, (int, float)):
                        qualities.append(float(q))

    avg_lat = int(round(sum(latencies) / len(latencies))) if latencies else 0
    avg_q = round(sum(qualities) / len(qualities), 2) if qualities else None
    max_r = round(max(risks), 2) if risks else None
    return avg_lat, has_pause, avg_q, max_r


def _to_run_summary(run: Run) -> RunSummarySchema:
    steps = list(run.steps or [])
    avg_lat, has_pause, _, _ = _extract_step_decision_metrics(steps)
    return RunSummarySchema(
        id=run.id,
        parent_run_id=run.parent_run_id,
        forked_from_step=run.forked_from_step,
        agent_id=run.agent_id,
        task_prompt=run.task_prompt,
        system_prompt=run.system_prompt,
        model=run.model,
        status=run.status,
        total_tokens=run.total_tokens,
        tokens_saved_by_cache=run.tokens_saved_by_cache,
        total_latency_ms=run.total_latency_ms,
        step_count=len(steps),
        avg_decision_latency_ms=avg_lat,
        has_guardrail_pause=has_pause,
        created_at=run.created_at,
    )


@router.get("/health")
async def health_check(request: Request) -> dict[str, Any]:
    settings = get_settings()
    engine = _get_engine(request)
    db_dialect = "postgresql" if "postgres" in settings.database_url else "sqlite"
    return {
        "status": "ok",
        "database_dialect": db_dialect,
        "decision_provider": settings.decision_provider,
        "decision_model": settings.decision_model,
        "decision_mode": engine.decisions.active_mode,
        "require_live_apis": settings.require_live_apis,
        "guardrail_threshold": settings.guardrail_risk_threshold,
        "registered_agents": [a.id for a in registry.list_agents()],
    }


@router.get("/agents", response_model=list[AgentInfoSchema])
async def list_agents() -> list[AgentInfoSchema]:
    items: list[AgentInfoSchema] = []
    for agent in registry.list_agents():
        items.append(
            AgentInfoSchema(
                id=agent.id,
                name=agent.name,
                description=agent.description,
                default_system_prompt=agent.default_system_prompt,
                tools=[
                    {
                        "name": t.name,
                        "description": t.description,
                        "mutating": t.mutating,
                        "policy_rules": t.policy_rules,
                    }
                    for t in agent.tools
                ],
                presets=[
                    DemoPresetSchema(
                        id=p.id,
                        title=p.title,
                        subtitle=p.subtitle,
                        badge=p.badge,
                        agent_id=p.agent_id,
                        model=p.model,
                        task_prompt=p.task_prompt,
                        system_prompt=p.system_prompt,
                        demo_hint=p.demo_hint,
                    )
                    for p in agent.presets
                ],
            )
        )
    return items


@router.post("/runs", response_model=CreateRunResponse, status_code=201)
async def create_run(
    payload: CreateRunRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
) -> CreateRunResponse:
    try:
        registry.get(payload.agent_id)
    except KeyError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    run = Run(
        id=uuid.uuid4(),
        agent_id=payload.agent_id,
        task_prompt=payload.task_prompt,
        system_prompt=payload.system_prompt,
        model=payload.model,
        status="running",
        total_tokens=0,
        tokens_saved_by_cache=0,
        total_latency_ms=0,
    )
    db.add(run)
    await db.commit()
    await db.refresh(run)

    engine = _get_engine(request)
    task = asyncio.create_task(engine.execute_run(run.id))
    _track_task(task)

    return CreateRunResponse(run_id=run.id)


@router.get("/runs", response_model=list[RunSummarySchema])
async def list_runs(db: AsyncSession = Depends(get_db)) -> list[RunSummarySchema]:
    stmt = select(Run).options(selectinload(Run.steps)).order_by(Run.created_at.desc())
    result = await db.execute(stmt)
    runs = list(result.scalars().all())
    return [_to_run_summary(r) for r in runs]


@router.get("/runs/{run_id}", response_model=RunDetailSchema)
async def get_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> RunDetailSchema:
    stmt = select(Run).options(selectinload(Run.steps)).where(Run.id == run_id)
    result = await db.execute(stmt)
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
    return RunDetailSchema.model_validate(run)


@router.delete("/runs/{run_id}")
async def delete_run(run_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Delete a run (or fork) and any descendant forks + their steps."""
    target = await db.get(Run, run_id)
    if target is None:
        raise HTTPException(status_code=404, detail=f"Run {run_id} not found")

    # Collect target and all descendant forks (children first so FK constraints are respected)
    all_runs_res = await db.execute(select(Run.id, Run.parent_run_id))
    children_map: dict[uuid.UUID | None, list[uuid.UUID]] = {}
    for rid, pid in all_runs_res.all():
        children_map.setdefault(pid, []).append(rid)

    postorder_ids: list[uuid.UUID] = []

    def _collect(curr_id: uuid.UUID) -> None:
        for child_id in children_map.get(curr_id, []):
            _collect(child_id)
        postorder_ids.append(curr_id)

    _collect(run_id)

    await db.execute(delete(Step).where(Step.run_id.in_(postorder_ids)))
    for rid in postorder_ids:
        await db.execute(delete(Run).where(Run.id == rid))
    await db.commit()

    return {"deleted_run_ids": [str(rid) for rid in postorder_ids]}


@router.delete("/runs")
async def delete_all_runs(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Clear all runs, forks, and steps from the database."""
    count_res = await db.execute(select(Run.id))
    count = len(count_res.all())
    await db.execute(delete(Step))
    await db.execute(delete(Run))
    await db.commit()
    return {"deleted_count": count}


@router.get("/runs/{run_id}/stream")
async def stream_run(run_id: uuid.UUID, request: Request) -> StreamingResponse:
    engine = _get_engine(request)

    async def event_generator() -> AsyncIterator[str]:
        run_id_str = str(run_id)
        seen_completed: set[int] = set()

        async with event_bus.subscribe(run_id_str) as queue:
            # Snapshot any steps that already persisted before the SSE client connected
            async with engine.session_factory() as session:
                stmt = select(Run).options(selectinload(Run.steps)).where(Run.id == run_id)
                res = await session.execute(stmt)
                run = res.scalar_one_or_none()
                if run is None:
                    err_payload = json.dumps({"error": f"Run {run_id_str} not found"})
                    yield f"event: error\ndata: {err_payload}\n\n"
                    return

                for step in sorted(run.steps, key=lambda s: s.step_index):
                    evt_name = "step_paused" if step.is_paused else "step_completed"
                    serialized = StepSchema.model_validate(step).model_dump(mode="json")
                    seen_completed.add(step.step_index)
                    yield f"event: {evt_name}\ndata: {json.dumps(serialized)}\n\n"

                if run.status in {"completed", "failed", "paused"}:
                    done_payload = {
                        "run_id": run_id_str,
                        "status": run.status,
                        "total_tokens": run.total_tokens,
                        "tokens_saved_by_cache": run.tokens_saved_by_cache,
                        "total_latency_ms": run.total_latency_ms,
                    }
                    yield f"event: run_finished\ndata: {json.dumps(done_payload)}\n\n"
                    return

            # Stream live events from the asyncio.Queue until completion or client disconnect
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                    continue

                evt = msg["event"]
                data = msg["data"]
                if evt in {"step_completed", "step_paused"}:
                    s_idx = data.get("step_index")
                    if isinstance(s_idx, int) and s_idx in seen_completed:
                        continue
                    if isinstance(s_idx, int):
                        seen_completed.add(s_idx)

                yield f"event: {evt}\ndata: {json.dumps(data)}\n\n"
                if evt == "run_finished":
                    break

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/runs/{run_id}/fork", response_model=ForkRunResponse, status_code=201)
async def fork_run(
    run_id: uuid.UUID,
    payload: ForkRunRequest,
    request: Request,
) -> ForkRunResponse:
    forker = _get_forker(request)
    try:
        new_run = await forker.create_fork_record(
            parent_run_id=run_id,
            step_index=payload.step_index,
            edited_system_prompt=payload.edited_system_prompt,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    task = asyncio.create_task(
        forker.execute_fork(
            new_run_id=new_run.id,
            parent_run_id=run_id,
            step_index=payload.step_index,
            edited_tool_output=payload.edited_tool_output,
            edited_tool_args=payload.edited_tool_args,
            edited_system_prompt=payload.edited_system_prompt,
        )
    )
    _track_task(task)
    return ForkRunResponse(new_run_id=new_run.id)


@router.get("/runs/{run_a_id}/diff/{run_b_id}", response_model=RunDiffResponse)
async def diff_runs(
    run_a_id: uuid.UUID,
    run_b_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
) -> RunDiffResponse:
    stmt_a = select(Run).options(selectinload(Run.steps)).where(Run.id == run_a_id)
    stmt_b = select(Run).options(selectinload(Run.steps)).where(Run.id == run_b_id)
    run_a = (await db.execute(stmt_a)).scalar_one_or_none()
    run_b = (await db.execute(stmt_b)).scalar_one_or_none()
    if run_a is None or run_b is None:
        raise HTTPException(status_code=404, detail="One or both runs not found")

    steps_a = {s.step_index: s for s in run_a.steps}
    steps_b = {s.step_index: s for s in run_b.steps}
    all_indices = sorted(set(steps_a.keys()) | set(steps_b.keys()))

    shared_cached: list[int] = []
    divergence_step: int | None = None
    step_pairs: list[DiffStepPair] = []

    for idx in all_indices:
        sa = steps_a.get(idx)
        sb = steps_b.get(idx)
        schema_a = StepSchema.model_validate(sa) if sa else None
        schema_b = StepSchema.model_validate(sb) if sb else None

        if sa and sb and (sb.is_cached or sa.is_cached):
            shared_cached.append(idx)
            status = "shared_cached"
        elif sa and sb and (sb.is_edited or sa.is_edited):
            if divergence_step is None:
                divergence_step = idx
            status = "divergence"
        elif sa and sb:
            if divergence_step is None and (
                sa.step_type != sb.step_type
                or sa.tool_output != sb.tool_output
                or sa.model_output != sb.model_output
            ):
                divergence_step = idx
                status = "divergence"
            else:
                status = "diverged"
        elif sa:
            if divergence_step is None:
                divergence_step = idx
            status = "branch_only_a"
        else:
            if divergence_step is None:
                divergence_step = idx
            status = "branch_only_b"

        step_pairs.append(DiffStepPair(step_index=idx, status=status, step_a=schema_a, step_b=schema_b))

    tokens_saved = max(run_b.tokens_saved_by_cache, run_a.tokens_saved_by_cache)
    denom = run_b.total_tokens + tokens_saved
    tokens_saved_pct = round((tokens_saved / denom) * 100.0, 1) if denom > 0 else 0.0

    if shared_cached:
        lo, hi = shared_cached[0], shared_cached[-1]
        range_label = f"Step {lo}" if lo == hi else f"Steps {lo}–{hi}"
        banner = (
            f"{range_label} replayed from cache · {tokens_saved:,} tokens saved ({tokens_saved_pct:.1f}%)"
        )
    else:
        banner = "No shared cached prefix between selected runs"

    _, _, q_a, r_a = _extract_step_decision_metrics(list(run_a.steps))
    _, _, q_b, r_b = _extract_step_decision_metrics(list(run_b.steps))

    if run_a.status in {"failed", "paused"} and run_b.status == "completed":
        verdict = "Forked branch recovered cleanly and passed all guardrails."
    elif q_a is not None and q_b is not None and q_b > q_a:
        verdict = f"Fork improved avg step quality from {q_a:.2f}/3.0 to {q_b:.2f}/3.0."
    else:
        verdict = f"Branch B finished with status '{run_b.status}' ({run_b.total_tokens:,} live tokens)."

    return RunDiffResponse(
        run_a=_to_run_summary(run_a),
        run_b=_to_run_summary(run_b),
        shared_cached_prefix_steps=shared_cached,
        divergence_step=divergence_step,
        tokens_saved_by_cache=tokens_saved,
        tokens_saved_pct=tokens_saved_pct,
        token_delta=run_b.total_tokens - run_a.total_tokens,
        latency_delta_ms=run_b.total_latency_ms - run_a.total_latency_ms,
        banner_summary=banner,
        evaluation_summary=BranchEvaluationSummary(
            run_a_avg_quality=q_a,
            run_b_avg_quality=q_b,
            run_a_max_risk=r_a,
            run_b_max_risk=r_b,
            verdict=verdict,
        ),
        step_pairs=step_pairs,
    )
