-- PostgreSQL / Neon Serverless Schema for Replay & Fork Harness

CREATE TABLE IF NOT EXISTS runs (
    id UUID PRIMARY KEY,
    parent_run_id UUID REFERENCES runs(id) NULL,
    forked_from_step INT NULL,
    agent_id VARCHAR(64) NOT NULL DEFAULT 'refund_agent',
    task_prompt TEXT NOT NULL,
    system_prompt TEXT NOT NULL,
    model VARCHAR(64) NOT NULL,
    status VARCHAR(20) NOT NULL, -- 'running' | 'completed' | 'failed' | 'paused'
    total_tokens INT DEFAULT 0,
    tokens_saved_by_cache INT DEFAULT 0,
    total_latency_ms INT DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_runs_parent_run_id ON runs(parent_run_id);
CREATE INDEX IF NOT EXISTS idx_runs_created_at ON runs(created_at DESC);

CREATE TABLE IF NOT EXISTS steps (
    id UUID PRIMARY KEY,
    run_id UUID NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    step_index INT NOT NULL,
    step_type VARCHAR(20) NOT NULL, -- 'llm_call' | 'tool_call' | 'final_answer'
    messages_snapshot JSONB NOT NULL, -- full conversation state at this step
    tool_name VARCHAR(64) NULL,
    tool_args JSONB NULL,
    tool_output JSONB NULL,
    model_output JSONB NULL,
    decision_checks JSONB NULL, -- Gemini Decision 2 / Jev guardrail, routing & eval probabilities
    is_cached BOOLEAN DEFAULT FALSE,
    is_edited BOOLEAN DEFAULT FALSE,
    is_paused BOOLEAN DEFAULT FALSE,
    tokens_used INT DEFAULT 0,
    latency_ms INT DEFAULT 0,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (run_id, step_index)
);

CREATE INDEX IF NOT EXISTS idx_steps_run_id_index ON steps(run_id, step_index);
