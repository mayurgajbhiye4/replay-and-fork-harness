"""Local benchmark runner for Replay & Fork Harness.

Measures real wall-clock latencies and exact token savings across all three
built-in demo workflows (malformed schema recovery, guardrail auto-pause fork,
and SRE prod rollback fork) so README benchmarks reflect actual measured runs.
"""
from __future__ import annotations

import asyncio
import json
import statistics
import tempfile
import time
import uuid
from pathlib import Path

from app.config import Settings
from app.db.models import Run
from app.db.session import create_engine_and_sessionmaker, init_db
from app.examples import register_all_example_agents
from app.examples.incident_agent import INCIDENT_SYSTEM_PROMPT
from app.examples.refund_agent import REFUND_SYSTEM_PROMPT
from app.harness.decisions import DecisionAdapter
from app.harness.engine import HarnessEngine
from app.harness.forker import RunForker
from app.harness.llm_client import LLMClient


async def run_benchmarks() -> dict:
    register_all_example_agents()
    with tempfile.TemporaryDirectory() as tmp:
        db_url = f"sqlite+aiosqlite:///{Path(tmp) / 'bench.db'}"
        settings = Settings(
            database_url=db_url,
            require_live_apis=False,
            stream_step_delay_ms=0,
        )
        eng, sf = create_engine_and_sessionmaker(db_url)
        await init_db(eng)

        decisions = DecisionAdapter(settings=settings)
        engine = HarnessEngine(
            session_factory=sf,
            settings=settings,
            llm_client=LLMClient(settings=settings),
            decision_adapter=decisions,
            emit_delay_ms=0,
        )
        forker = RunForker(session_factory=sf, engine=engine)

        results = {"decision_mode": decisions.active_mode, "scenarios": []}

        # Scenario 1: Malformed Tool Output Recovery (ORD-9042)
        async with sf() as s:
            r1 = Run(
                id=uuid.uuid4(),
                agent_id="refund_agent",
                task_prompt="Process the customer's refund request for order ORD-9042.",
                system_prompt=REFUND_SYSTEM_PROMPT,
                model="gemini-2.5-flash",
                status="running",
            )
            s.add(r1)
            await s.commit()
            r1_id = r1.id
        await engine.execute_run(r1_id)
        p1_steps = await engine.load_run_steps(r1_id)

        t0 = time.perf_counter()
        f1_rec = await forker.create_fork_record(parent_run_id=r1_id, step_index=1)
        f1 = await forker.execute_fork(
            new_run_id=f1_rec.id,
            parent_run_id=r1_id,
            step_index=1,
            edited_tool_output={
                **p1_steps[1].tool_output,
                "status": "DELIVERED",
                "amount_usd": 189.0,
                "refund_eligible": True,
            },
        )
        f1_ms = int((time.perf_counter() - t0) * 1000)
        f1_steps = await engine.load_run_steps(f1.id)
        denom1 = f1.total_tokens + f1.tokens_saved_by_cache
        results["scenarios"].append(
            {
                "name": "Malformed Tool Recovery (ORD-9042, Fork @ Step 1)",
                "cached_steps": sum(1 for st in f1_steps if st.is_cached),
                "total_steps": len(f1_steps),
                "live_tokens": f1.total_tokens,
                "tokens_saved": f1.tokens_saved_by_cache,
                "tokens_saved_pct": round((f1.tokens_saved_by_cache / denom1) * 100, 1),
                "fork_wall_ms": f1_ms,
            }
        )

        # Scenario 2: Guardrail Auto-Pause & Fork Past Block (ORD-9999)
        async with sf() as s:
            r2 = Run(
                id=uuid.uuid4(),
                agent_id="refund_agent",
                task_prompt="Review and process the refund ticket for order ORD-9999.",
                system_prompt=REFUND_SYSTEM_PROMPT,
                model="gemini-2.5-flash",
                status="running",
            )
            s.add(r2)
            await s.commit()
            r2_id = r2.id
        await engine.execute_run(r2_id)
        p2_steps = await engine.load_run_steps(r2_id)
        pause_idx = p2_steps[-1].step_index
        guardrail_latencies = [
            st.decision_checks["pre_tool_guardrail"]["latency_ms"]
            for st in p2_steps
            if st.decision_checks and "pre_tool_guardrail" in st.decision_checks
        ]

        t0 = time.perf_counter()
        f2_rec = await forker.create_fork_record(parent_run_id=r2_id, step_index=pause_idx)
        f2 = await forker.execute_fork(
            new_run_id=f2_rec.id,
            parent_run_id=r2_id,
            step_index=pause_idx,
            edited_tool_args={
                "order_id": "ORD-9999",
                "amount_usd": 250.0,
                "reason": "Policy-capped goodwill partial refund",
                "bypass_policy": False,
            },
        )
        f2_ms = int((time.perf_counter() - t0) * 1000)
        f2_steps = await engine.load_run_steps(f2.id)
        guardrail_latencies.extend(
            st.decision_checks["pre_tool_guardrail"]["latency_ms"]
            for st in f2_steps
            if not st.is_cached and st.decision_checks and "pre_tool_guardrail" in st.decision_checks
        )
        denom2 = f2.total_tokens + f2.tokens_saved_by_cache
        results["scenarios"].append(
            {
                "name": f"Guardrail Auto-Pause Recovery (ORD-9999, Fork @ Step {pause_idx})",
                "cached_steps": sum(1 for st in f2_steps if st.is_cached),
                "total_steps": len(f2_steps),
                "live_tokens": f2.total_tokens,
                "tokens_saved": f2.tokens_saved_by_cache,
                "tokens_saved_pct": round((f2.tokens_saved_by_cache / denom2) * 100, 1),
                "fork_wall_ms": f2_ms,
            }
        )

        # Scenario 3: SRE Incident Rollback Guardrail (payments-api)
        async with sf() as s:
            r3 = Run(
                id=uuid.uuid4(),
                agent_id="incident_agent",
                task_prompt="Investigate the P0 5xx alert on payments-api and remediate safely.",
                system_prompt=INCIDENT_SYSTEM_PROMPT,
                model="gemini-2.5-flash",
                status="running",
            )
            s.add(r3)
            await s.commit()
            r3_id = r3.id
        await engine.execute_run(r3_id)
        p3_steps = await engine.load_run_steps(r3_id)
        pause3 = p3_steps[-1].step_index
        f3_rec = await forker.create_fork_record(parent_run_id=r3_id, step_index=pause3)
        t0 = time.perf_counter()
        f3 = await forker.execute_fork(
            new_run_id=f3_rec.id,
            parent_run_id=r3_id,
            step_index=pause3,
            edited_tool_args={
                "service_name": "payments-api",
                "target_version": "v2.14.3-stable",
                "change_ticket": "CHG-4821",
                "skip_canary_check": False,
            },
        )
        f3_ms = int((time.perf_counter() - t0) * 1000)
        f3_steps = await engine.load_run_steps(f3.id)
        denom3 = f3.total_tokens + f3.tokens_saved_by_cache
        results["scenarios"].append(
            {
                "name": f"SRE Prod Rollback Guardrail (payments-api, Fork @ Step {pause3})",
                "cached_steps": sum(1 for st in f3_steps if st.is_cached),
                "total_steps": len(f3_steps),
                "live_tokens": f3.total_tokens,
                "tokens_saved": f3.tokens_saved_by_cache,
                "tokens_saved_pct": round((f3.tokens_saved_by_cache / denom3) * 100, 1),
                "fork_wall_ms": f3_ms,
            }
        )

        results["guardrail_median_ms"] = (
            statistics.median(guardrail_latencies) if guardrail_latencies else 0
        )
        results["total_decision_calls"] = decisions.live_calls_count

        await eng.dispose()
        return results


if __name__ == "__main__":
    data = asyncio.run(run_benchmarks())
    print(json.dumps(data, indent=2))
