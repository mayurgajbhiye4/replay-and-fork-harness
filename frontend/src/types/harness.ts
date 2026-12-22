export type RunStatus = 'running' | 'completed' | 'failed' | 'paused';
export type StepType = 'llm_call' | 'tool_call' | 'final_answer';

export interface NoulCheck {
  type: 'noul';
  probability: number;
  confidence: number;
}

export interface ScoreCheck {
  type: 'score';
  score: number;
  max_score: number;
  confidence: number;
}

export interface PreToolGuardrail {
  kind: 'pre_tool_guardrail';
  provider: string;
  model: string;
  mode: string;
  output_tokens: number;
  latency_ms: number;
  threshold: number;
  blocked: boolean;
  max_risk: number;
  triggered_rules: string[];
  checks: {
    is_prompt_injection: NoulCheck;
    violates_policy: NoulCheck;
    action_risk_severity: ScoreCheck;
  };
}

export interface TrajectoryEval {
  kind: 'trajectory_eval';
  provider: string;
  model: string;
  mode: string;
  output_tokens: number;
  latency_ms: number;
  checks: {
    hallucinated_data: NoulCheck;
    stuck_in_retry_loop: NoulCheck;
    step_quality: ScoreCheck;
  };
}

export interface ModelRoutingDecision {
  kind: 'model_routing';
  provider: string;
  model: string;
  mode: string;
  output_tokens: number;
  latency_ms: number;
  selected_tier: 'fast' | 'reasoning';
  selected_model: string;
  escalated: boolean;
  confidence: number;
  probabilities: Record<string, number>;
  reason: string;
}

export interface DecisionChecks {
  pre_tool_guardrail?: PreToolGuardrail;
  trajectory_eval?: TrajectoryEval;
  model_routing?: ModelRoutingDecision;
  replayed_from_cache?: boolean;
}

export interface MessageEntry {
  role: 'system' | 'user' | 'assistant' | 'tool';
  content: string;
  name?: string;
  tool_call_id?: string;
  tool_calls?: Array<{
    id: string;
    type: string;
    function: {
      name: string;
      arguments: string;
    };
  }>;
}

export interface Step {
  id: string;
  run_id: string;
  step_index: number;
  step_type: StepType;
  messages_snapshot: MessageEntry[];
  tool_name: string | null;
  tool_args: Record<string, unknown> | null;
  tool_output: Record<string, unknown> | null;
  model_output: {
    role?: string;
    content?: string;
    tool_calls?: Array<{
      id: string;
      type: string;
      function: { name: string; arguments: string };
    }>;
    provider?: string;
    model_used?: string;
    prompt_tokens?: number;
    completion_tokens?: number;
    aborted?: boolean;
  } | null;
  decision_checks: DecisionChecks | null;
  is_cached: boolean;
  is_edited: boolean;
  is_paused: boolean;
  tokens_used: number;
  latency_ms: number;
  created_at: string;
}

export interface RunSummary {
  id: string;
  parent_run_id: string | null;
  forked_from_step: number | null;
  agent_id: string;
  task_prompt: string;
  system_prompt: string;
  model: string;
  status: RunStatus;
  total_tokens: number;
  tokens_saved_by_cache: number;
  total_latency_ms: number;
  step_count: number;
  avg_decision_latency_ms: number;
  has_guardrail_pause: boolean;
  created_at: string;
}

export interface RunDetail {
  id: string;
  parent_run_id: string | null;
  forked_from_step: number | null;
  agent_id: string;
  task_prompt: string;
  system_prompt: string;
  model: string;
  status: RunStatus;
  total_tokens: number;
  tokens_saved_by_cache: number;
  total_latency_ms: number;
  created_at: string;
  steps: Step[];
}

export interface CreateRunPayload {
  task_prompt: string;
  system_prompt: string;
  model: string;
  agent_id: string;
}

export interface ForkPayload {
  step_index: number;
  edited_tool_output?: Record<string, unknown> | null;
  edited_tool_args?: Record<string, unknown> | null;
  edited_system_prompt?: string | null;
}

export interface DiffStepPair {
  step_index: number;
  status: 'shared_cached' | 'divergence' | 'branch_only_a' | 'branch_only_b' | 'diverged';
  step_a: Step | null;
  step_b: Step | null;
}

export interface RunDiff {
  run_a: RunSummary;
  run_b: RunSummary;
  shared_cached_prefix_steps: number[];
  divergence_step: number | null;
  tokens_saved_by_cache: number;
  tokens_saved_pct: number;
  token_delta: number;
  latency_delta_ms: number;
  banner_summary: string;
  evaluation_summary: {
    run_a_avg_quality: number | null;
    run_b_avg_quality: number | null;
    run_a_max_risk: number | null;
    run_b_max_risk: number | null;
    verdict: string;
  };
  step_pairs: DiffStepPair[];
}

export interface DemoPreset {
  id: string;
  title: string;
  subtitle: string;
  badge: string;
  agent_id: string;
  model: string;
  task_prompt: string;
  system_prompt: string;
  demo_hint: string;
}

export interface AgentInfo {
  id: string;
  name: string;
  description: string;
  default_system_prompt: string;
  tools: Array<{
    name: string;
    description: string;
    mutating: boolean;
    policy_rules: string;
  }>;
  presets: DemoPreset[];
}

export interface HealthInfo {
  status: string;
  database_dialect: string;
  decision_provider: string;
  decision_model: string;
  decision_mode: string;
  guardrail_threshold: number;
  registered_agents: string[];
}
