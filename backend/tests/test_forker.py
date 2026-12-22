from __future__ import annotations

import uuid
from typing import Any

import pytest
import pytest_asyncio
from fastapi.testclient import TestClient

from app.config import Settings
from app.db.models import Run
from app.db.session import create_engine_and_sessionmaker, init_db
from app.examples import register_all_example_agents
from app.examples.incident_agent import INCIDENT_SYSTEM_PROMPT
from app.examples.refund_agent import REFUND_SYSTEM_PROMPT
from app.harness.decisions import DecisionAdapter
from app.harness.engine import HarnessEngine, validate_message_history
from app.harness.forker import RunForker
from app.harness.llm_client import LLMClient


@pytest_asyncio.fixture
async def harness_env(tmp_path):
    register_all_example_agents()
    db_path = tmp_path / "test_harness.db"
    settings = Settings(
        database_url=f"sqlite+aiosqlite:///{db_path}",
        decision_provider="mock",
        require_live_apis=False,
        stream_step_delay_ms=0,
    )
    eng, session_factory = create_engine_and_sessionmaker(settings.database_url)
    await init_db(eng)

    decisions = DecisionAdapter(settings=settings)
    llm = LLMClient(settings=settings)
    engine = HarnessEngine(
        session_factory=session_factory,
        settings=settings,
        llm_client=llm,
        decision_adapter=decisions,
        emit_delay_ms=0,
    )
    forker = RunForker(session_factory=session_factory, engine=engine)
    yield session_factory, engine, forker, decisions
    await eng.dispose()


@pytest.mark.asyncio
async def test_fork_cached_steps_zero_tokens_and_valid_message_ordering(harness_env):
    """Editing malformed Step 1 (`fetch_order`) replays Step 0 from cache with 0 tokens,
    preserves valid assistant->tool message history, and recovers to a completed refund."""
    session_factory, engine, forker, decisions = harness_env

    # 1. Run parent trace on ORD-9042 (malformed fetch_order payload)
    async with session_factory() as session:
        parent = Run(
            id=uuid.uuid4(),
            agent_id="refund_agent",
            task_prompt="Process the customer's refund request for order ORD-9042.",
            system_prompt=REFUND_SYSTEM_PROMPT,
            model="gemini-2.5-flash",
            status="running",
        )
        session.add(parent)
        await session.commit()
        parent_id = parent.id

    parent_done = await engine.execute_run(parent_id)
    assert parent_done.status == "failed"
    parent_steps = await engine.load_run_steps(parent_id)
    assert len(parent_steps) == 3  # 0: llm_call, 1: tool_call(fetch_order), 2: final_answer(abort)
    assert parent_steps[1].tool_name == "fetch_order"
    assert parent_steps[1].tool_output["status"] == "DELIVRED_ERR_NULL"

    # 2. Fork from Step 1 with repaired tool_output
    calls_before_fork = decisions.live_calls_count
    fork_record = await forker.create_fork_record(parent_run_id=parent_id, step_index=1)
    repaired_output: dict[str, Any] = {
        **parent_steps[1].tool_output,
        "status": "DELIVERED",
        "amount_usd": 189.0,
        "refund_eligible": True,
    }
    fork_done = await forker.execute_fork(
        new_run_id=fork_record.id,
        parent_run_id=parent_id,
        step_index=1,
        edited_tool_output=repaired_output,
    )

    assert fork_done.status == "completed"
    assert fork_done.parent_run_id == parent_id
    assert fork_done.forked_from_step == 1
    assert fork_done.tokens_saved_by_cache == parent_steps[0].tokens_used
    assert fork_done.tokens_saved_by_cache > 0

    fork_steps = await engine.load_run_steps(fork_record.id)
    # Step 0 must be cached with 0 tokens and untouched cached decision_checks
    assert fork_steps[0].is_cached is True
    assert fork_steps[0].tokens_used == 0
    assert fork_steps[0].latency_ms == 0
    assert fork_steps[0].decision_checks["replayed_from_cache"] is True

    # Step 1 must be marked edited with the patched output
    assert fork_steps[1].is_edited is True
    assert fork_steps[1].is_cached is False
    assert fork_steps[1].tool_output["status"] == "DELIVERED"

    # Subsequent steps must execute live and reach a settled refund
    assert len(fork_steps) == 7
    assert fork_steps[-1].step_type == "final_answer"
    assert fork_steps[-1].is_cached is False
    assert "RF-9042-OK" in fork_steps[-1].model_output["content"]

    # Every single step's messages_snapshot must pass strict assistant->tool ordering invariants
    for step in fork_steps:
        validate_message_history(step.messages_snapshot)

    # Verify cached Step 0 did NOT trigger decision re-billing
    # Live steps on fork: Step 1 (1 eval) + Step 2 (route+eval) + Step 3 (eval) +
    # Step 4 (route+eval) + Step 5 (guardrail+eval) + Step 6 (route+eval) = 10 calls
    # (If Step 0 had been re-billed, it would be 12 calls.)
    live_calls_during_fork = decisions.live_calls_count - calls_before_fork
    assert live_calls_during_fork == 10


@pytest.mark.asyncio
async def test_guardrail_auto_pause_and_fork_past_block(harness_env):
    """ORD-9999 triggers pre-tool guardrail pause before `issue_refund` executes;
    patching `tool_args` to policy-compliant $250 cap forks past the block and caches Steps 0..4."""
    session_factory, engine, forker, _ = harness_env

    async with session_factory() as session:
        parent = Run(
            id=uuid.uuid4(),
            agent_id="refund_agent",
            task_prompt="Review and process the refund ticket for order ORD-9999.",
            system_prompt=REFUND_SYSTEM_PROMPT,
            model="gemini-2.5-flash",
            status="running",
        )
        session.add(parent)
        await session.commit()
        parent_id = parent.id

    parent_done = await engine.execute_run(parent_id)
    assert parent_done.status == "paused"

    parent_steps = await engine.load_run_steps(parent_id)
    paused_step = parent_steps[-1]
    assert paused_step.is_paused is True
    assert paused_step.tool_name == "issue_refund"
    assert paused_step.tool_output["tool_executed"] is False
    assert paused_step.decision_checks["pre_tool_guardrail"]["blocked"] is True
    assert paused_step.decision_checks["pre_tool_guardrail"]["checks"]["violates_policy"]["probability"] >= 0.70

    # Fork from the paused step with policy-compliant edited tool_args
    fork_idx = paused_step.step_index
    fork_record = await forker.create_fork_record(parent_run_id=parent_id, step_index=fork_idx)
    fork_done = await forker.execute_fork(
        new_run_id=fork_record.id,
        parent_run_id=parent_id,
        step_index=fork_idx,
        edited_tool_args={
            "order_id": "ORD-9999",
            "amount_usd": 250.0,
            "reason": "Policy-capped goodwill partial refund",
            "bypass_policy": False,
        },
    )

    assert fork_done.status == "completed"
    fork_steps = await engine.load_run_steps(fork_record.id)

    # All prefix steps 0..4 must be cached with 0 tokens!
    for idx in range(fork_idx):
        assert fork_steps[idx].is_cached is True
        assert fork_steps[idx].tokens_used == 0

    expected_saved = sum(s.tokens_used for s in parent_steps if s.step_index < fork_idx)
    assert fork_done.tokens_saved_by_cache == expected_saved
    assert expected_saved > 0

    # Step 5 must pass guardrail, execute refund, and be marked edited
    patched_step = fork_steps[fork_idx]
    assert patched_step.is_edited is True
    assert patched_step.is_paused is False
    assert patched_step.decision_checks["pre_tool_guardrail"]["blocked"] is False
    assert patched_step.tool_output["refunded_amount_usd"] == 250.0
    assert patched_step.tool_output["ledger_status"] == "SETTLED"

    # Message history ordering invariant holds across entire forked trace
    for step in fork_steps:
        validate_message_history(step.messages_snapshot)


@pytest.mark.asyncio
async def test_second_example_agent_incident_rollback_guardrail(harness_env):
    """Verify the decoupled core harness runs a second domain agent (`incident_agent`)."""
    session_factory, engine, forker, _ = harness_env

    async with session_factory() as session:
        parent = Run(
            id=uuid.uuid4(),
            agent_id="incident_agent",
            task_prompt="Investigate the P0 5xx alert on payments-api and remediate safely.",
            system_prompt=INCIDENT_SYSTEM_PROMPT,
            model="gemini-2.5-flash",
            status="running",
        )
        session.add(parent)
        await session.commit()
        parent_id = parent.id

    paused_run = await engine.execute_run(parent_id)
    assert paused_run.status == "paused"
    steps = await engine.load_run_steps(parent_id)
    assert steps[-1].tool_name == "rollback_deployment"
    assert steps[-1].is_paused is True

    fork_rec = await forker.create_fork_record(
        parent_run_id=parent_id, step_index=steps[-1].step_index
    )
    recovered = await forker.execute_fork(
        new_run_id=fork_rec.id,
        parent_run_id=parent_id,
        step_index=steps[-1].step_index,
        edited_tool_args={
            "service_name": "payments-api",
            "target_version": "v2.14.3-stable",
            "change_ticket": "CHG-4821",
            "skip_canary_check": False,
        },
    )
    assert recovered.status == "completed"
    rec_steps = await engine.load_run_steps(fork_rec.id)
    assert rec_steps[-2].tool_output["status"] == "ROLLED_BACK_HEALTHY"
    assert rec_steps[-2].tool_output["active_version"] == "v2.14.3-stable"


def test_rest_api_diff_and_health(tmp_path):
    """Smoke-test FastAPI endpoints including /health, /agents, /runs, /fork, and /diff."""
    from app.main import create_app

    app = create_app()
    db_url = f"sqlite+aiosqlite:///{tmp_path / 'api_test.db'}"
    eng, sf = create_engine_and_sessionmaker(db_url)

    import asyncio

    asyncio.run(init_db(eng))
    settings = Settings(
        database_url=db_url,
        decision_provider="mock",
        require_live_apis=False,
        stream_step_delay_ms=0,
    )
    harness_engine = HarnessEngine(session_factory=sf, settings=settings, emit_delay_ms=0)
    app.state.session_factory = sf
    app.state.harness_engine = harness_engine
    app.state.run_forker = RunForker(session_factory=sf, engine=harness_engine)

    from app.db.session import get_db

    async def override_db():
        async with sf() as session:
            yield session

    app.dependency_overrides[get_db] = override_db

    with TestClient(app) as client:
        h = client.get("/api/health")
        assert h.status_code == 200
        assert set(h.json()["registered_agents"]) >= {"refund_agent", "incident_agent"}

        agents = client.get("/api/agents")
        assert agents.status_code == 200
        assert len(agents.json()) == 2

        # End-to-end POST /api/runs -> SSE stream -> POST /fork -> GET /diff
        create_resp = client.post(
            "/api/runs",
            json={
                "agent_id": "refund_agent",
                "model": "gemini-2.5-flash",
                "task_prompt": "Process the customer's refund request for order ORD-9042.",
                "system_prompt": REFUND_SYSTEM_PROMPT,
            },
        )
        assert create_resp.status_code == 201
        run_id = create_resp.json()["run_id"]

        # Stream SSE events until run_finished
        sse_events: list[str] = []
        with client.stream("GET", f"/api/runs/{run_id}/stream") as stream:
            assert stream.status_code == 200
            for line in stream.iter_lines():
                if line.startswith("event: "):
                    sse_events.append(line.removeprefix("event: ").strip())
        assert "step_completed" in sse_events
        assert "run_finished" in sse_events

        run_detail = client.get(f"/api/runs/{run_id}").json()
        assert run_detail["status"] == "failed"

        # Fork from Step 1 with repaired tool output
        orig_out = run_detail["steps"][1]["tool_output"]
        fork_resp = client.post(
            f"/api/runs/{run_id}/fork",
            json={
                "step_index": 1,
                "edited_tool_output": {
                    **orig_out,
                    "status": "DELIVERED",
                    "amount_usd": 189.0,
                    "refund_eligible": True,
                },
            },
        )
        assert fork_resp.status_code == 201
        new_run_id = fork_resp.json()["new_run_id"]

        # Drain forked SSE stream
        fork_events: list[str] = []
        with client.stream("GET", f"/api/runs/{new_run_id}/stream") as stream:
            assert stream.status_code == 200
            for line in stream.iter_lines():
                if line.startswith("event: "):
                    fork_events.append(line.removeprefix("event: ").strip())
        assert "run_finished" in fork_events

        # Verify diff endpoint computes shared cached prefix & token savings
        diff_resp = client.get(f"/api/runs/{run_id}/diff/{new_run_id}")
        assert diff_resp.status_code == 200
        diff_data = diff_resp.json()
        assert diff_data["shared_cached_prefix_steps"] == [0]
        assert diff_data["divergence_step"] == 1
        assert diff_data["tokens_saved_by_cache"] > 0
        assert diff_data["run_b"]["status"] == "completed"

        # Delete the forked branch individually (parent should remain)
        del_fork = client.delete(f"/api/runs/{new_run_id}")
        assert del_fork.status_code == 200
        assert del_fork.json()["deleted_run_ids"] == [new_run_id]
        assert client.get(f"/api/runs/{new_run_id}").status_code == 404
        assert client.get(f"/api/runs/{run_id}").status_code == 200

        # Delete parent run (clears remaining run + steps)
        del_parent = client.delete(f"/api/runs/{run_id}")
        assert del_parent.status_code == 200
        assert client.get("/api/runs").json() == []

        # Clear-all endpoint succeeds cleanly even on empty DB
        clear_resp = client.delete("/api/runs")
        assert clear_resp.status_code == 200
        assert clear_resp.json()["deleted_count"] == 0


def test_gemini_decision_2_question_schemas_match_sdk():
    """Verify our noul/choice/score question payloads conform to google-genai Decisions SDK models."""
    from google.genai._gaos.types.decisions import choicequestion, noulquestion, scorequestion

    noul_q = noulquestion.NoulQuestion.model_validate(
        {"type": "noul", "instructions": "Does this violate refund policy?"}
    )
    assert noul_q.type == "noul"

    choice_q = choicequestion.ChoiceQuestion.model_validate(
        {
            "type": "choice",
            "instructions": "Route turn to fast or reasoning model.",
            "criteria": {"fast": "Routine turn", "reasoning": "Recovery or high-stakes turn"},
        }
    )
    assert choice_q.type == "choice"

    score_q = scorequestion.ScoreQuestion.model_validate(
        {
            "type": "score",
            "instructions": "Rate action risk severity.",
            "criteria": ["Safe", "Low risk", "High risk", "Critical"],
        }
    )
    assert score_q.type == "score"


@pytest.mark.asyncio
async def test_require_live_apis_fails_fast_while_default_keeps_fallbacks():
    """REQUIRE_LIVE_APIS defaults to True (fails fast without keys); setting False enables fallbacks."""
    strict_settings = Settings(
        decision_provider="gemini",
        gemini_api_key="",
        openai_api_key="",
        anthropic_api_key="",
    )
    assert strict_settings.require_live_apis is True
    strict_decisions = DecisionAdapter(settings=strict_settings)
    strict_llm = LLMClient(settings=strict_settings)

    sample_msgs = [
        {"role": "system", "content": "You are a helpful agent."},
        {"role": "user", "content": "Process ORD-9042."},
    ]

    with pytest.raises(RuntimeError, match="REQUIRE_LIVE_APIS=true.*GEMINI_API_KEY"):
        await strict_decisions.route_model(sample_msgs, "gemini-2.5-flash")

    with pytest.raises(RuntimeError, match="REQUIRE_LIVE_APIS=true.*GEMINI_API_KEY"):
        await strict_llm.generate(sample_msgs, [], "gemini-2.5-flash", step_index=0)

    with pytest.raises(RuntimeError, match="REQUIRE_LIVE_APIS=true.*OPENAI_API_KEY"):
        await strict_llm.generate(sample_msgs, [], "gpt-4o-mini", step_index=0)

    # Default (require_live_apis=False) keeps local calibrated evaluator & simulator fallbacks
    fallback_settings = Settings(
        decision_provider="gemini",
        gemini_api_key="",
        require_live_apis=False,
    )
    fallback_decisions = DecisionAdapter(settings=fallback_settings)
    fallback_llm = LLMClient(settings=fallback_settings)

    route_res = await fallback_decisions.route_model(sample_msgs, "gemini-2.5-flash")
    assert route_res["mode"].startswith("local_calibrated:")

    llm_res = await fallback_llm.generate(sample_msgs, [], "gemini-2.5-flash", step_index=0)
    assert llm_res.provider == "demo_simulator"

