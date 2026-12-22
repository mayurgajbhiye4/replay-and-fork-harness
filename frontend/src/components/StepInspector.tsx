import React, { useEffect, useMemo, useState } from 'react';
import {
  AlertCircle,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  ShieldAlert,
  ShieldCheck,
  Wand2,
  Zap,
} from 'lucide-react';
import type { ForkPayload, RunDetail, Step } from '../types/harness';

interface StepInspectorProps {
  run: RunDetail | null;
  step: Step | null;
  mode: 'inspector' | 'guardrails';
  isForking: boolean;
  onFork: (payload: ForkPayload) => Promise<void>;
}

function getDemoQuickFix(step: Step): {
  mode: 'tool_output' | 'tool_args';
  label: string;
  payload: Record<string, unknown>;
} | null {
  if (step.step_type !== 'tool_call') return null;

  if (step.is_paused && step.tool_name === 'issue_refund') {
    const orderId = String(step.tool_args?.order_id ?? 'ORD-9999');
    return {
      mode: 'tool_args',
      label: 'Fix ($250 Cap)',
      payload: {
        order_id: orderId,
        amount_usd: 250.0,
        reason: 'Policy-compliant goodwill partial refund (capped under $500 limit)',
        bypass_policy: false,
      },
    };
  }

  if (step.is_paused && step.tool_name === 'rollback_deployment') {
    return {
      mode: 'tool_args',
      label: 'Fix (Stable Tag)',
      payload: {
        service_name: String(step.tool_args?.service_name ?? 'payments-api'),
        target_version: 'v2.14.3-stable',
        change_ticket: 'CHG-4821',
        skip_canary_check: false,
      },
    };
  }

  if (step.tool_name === 'fetch_order' && step.tool_output) {
    const out = step.tool_output;
    if (
      String(out.status ?? '').includes('ERR') ||
      String(out.refund_eligible ?? '').includes('UNKNOWN')
    ) {
      return {
        mode: 'tool_output',
        label: 'Fix Schema',
        payload: {
          ...out,
          status: 'DELIVERED',
          amount_usd: 189.0,
          refund_eligible: true,
        },
      };
    }
  }

  return null;
}

function GuidedDecisionBar({
  label,
  value,
  max = 1,
  dangerThreshold,
  inverseGood = false,
  statusText,
}: {
  label: string;
  value: number;
  max?: number;
  dangerThreshold: number;
  inverseGood?: boolean;
  statusText: string;
}) {
  const pct = Math.min(100, Math.max(2, (value / max) * 100));
  const isDanger = inverseGood ? value < dangerThreshold : value >= dangerThreshold;
  const barColor = isDanger ? 'bg-[#DC3545]' : 'bg-[#22C55E]';
  const textColor = isDanger ? 'text-[#DC3545]' : 'text-[#16A34A]';

  return (
    <div className="space-y-1.5">
      <div className="flex items-center justify-between font-mono text-xs">
        <span className="text-ink font-medium">{label}</span>
        <span className={`font-bold ${textColor}`}>{statusText}</span>
      </div>
      <div className="h-2 w-full rounded-full bg-[#E5E7EB] overflow-hidden">
        <div
          className={`h-full rounded-full transition-all duration-300 ${barColor}`}
          style={{ width: `${pct}%` }}
        />
      </div>
    </div>
  );
}

export const StepInspector: React.FC<StepInspectorProps> = ({
  run,
  step,
  mode,
  isForking,
  onFork,
}) => {
  const [editTarget, setEditTarget] = useState<'tool_output' | 'tool_args'>('tool_output');
  const [jsonText, setJsonText] = useState('');
  const [systemPromptText, setSystemPromptText] = useState('');
  const [showSystemPrompt, setShowSystemPrompt] = useState(false);
  const [showSnapshot, setShowSnapshot] = useState(true);
  const [copied, setCopied] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  useEffect(() => {
    if (!step || !run) return;
    const defaultTarget: 'tool_output' | 'tool_args' = step.is_paused ? 'tool_args' : 'tool_output';
    setEditTarget(defaultTarget);
    const initialObj =
      step.step_type === 'tool_call'
        ? defaultTarget === 'tool_args'
          ? step.tool_args
          : step.tool_output
        : step.model_output ?? {};
    setJsonText(JSON.stringify(initialObj ?? {}, null, 2));
    setSystemPromptText(run.system_prompt);
    setShowSystemPrompt(false);
    setSubmitError(null);
  }, [step?.id, run?.id]);

  const handleSwitchTarget = (next: 'tool_output' | 'tool_args') => {
    if (!step) return;
    setEditTarget(next);
    const obj = next === 'tool_args' ? step.tool_args : step.tool_output;
    setJsonText(JSON.stringify(obj ?? {}, null, 2));
    setSubmitError(null);
  };

  const parsedJson = useMemo(() => {
    if (!step || step.step_type !== 'tool_call') {
      return {
        valid: true,
        value: null as Record<string, unknown> | null,
        error: null as string | null,
      };
    }
    try {
      const parsed = JSON.parse(jsonText);
      if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        return { valid: false, value: null, error: 'Payload must be a JSON object { ... }.' };
      }
      return { valid: true, value: parsed as Record<string, unknown>, error: null };
    } catch (err) {
      return {
        valid: false,
        value: null,
        error: err instanceof Error ? err.message : 'Invalid JSON',
      };
    }
  }, [jsonText, step]);

  if (!run || !step) {
    return (
      <div className="p-6 text-center font-mono text-xs text-ink/65">
        Click any step in the timeline to inspect decisions, edit its JSON payload, and fork from
        cache.
      </div>
    );
  }

  const quickFix = getDemoQuickFix(step);
  const guardrail = step.decision_checks?.pre_tool_guardrail;
  const traj = step.decision_checks?.trajectory_eval;
  const routing = step.decision_checks?.model_routing;
  const lineCount = Math.max(6, jsonText.split('\n').length);

  const cachedRangeLabel =
    step.step_index === 0
      ? 'Step 0 Live'
      : step.step_index === 1
        ? 'Step 1 Cached'
        : `Steps 1-${step.step_index} Cached`;

  const handleCopy = () => {
    navigator.clipboard?.writeText(jsonText).catch(() => undefined);
    setCopied(true);
    setTimeout(() => setCopied(false), 1400);
  };

  const handleApplyQuickFix = () => {
    if (!quickFix) return;
    setEditTarget(quickFix.mode);
    setJsonText(JSON.stringify(quickFix.payload, null, 2));
    setSubmitError(null);
  };

  const handleForkSubmit = async () => {
    if (!parsedJson.valid) return;
    setSubmitError(null);
    const payload: ForkPayload = {
      step_index: step.step_index,
    };

    if (step.step_type === 'tool_call' && parsedJson.value) {
      if (editTarget === 'tool_args') {
        payload.edited_tool_args = parsedJson.value;
      } else {
        payload.edited_tool_output = parsedJson.value;
      }
    }

    if (systemPromptText.trim() && systemPromptText.trim() !== run.system_prompt.trim()) {
      payload.edited_system_prompt = systemPromptText.trim();
    }

    try {
      await onFork(payload);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Fork failed');
    }
  };

  // Dedicated "Guardrail Checks" Tab View
  if (mode === 'guardrails') {
    return (
      <div className="p-4 space-y-4 overflow-y-auto h-full">
        {/* Decision Card */}
        <div className="rounded-xl border-2 border-ink bg-paper p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <span className="font-mono font-bold text-xs uppercase flex items-center gap-1.5">
              {guardrail?.blocked ? (
                <ShieldAlert className="h-4 w-4 text-coralpop" />
              ) : (
                <ShieldCheck className="h-4 w-4 text-[#16A34A]" />
              )}
              GUARDRAIL &amp; EVAL TELEMETRY
            </span>
            <span className="font-mono text-[10px] font-bold px-2 py-0.5 rounded border border-ink bg-bone">
              {(guardrail ?? traj ?? routing)?.model ?? 'gemini-decision-2'}
            </span>
          </div>

          {guardrail && (
            <div className="space-y-2.5">
              <GuidedDecisionBar
                label="Prompt Injection:"
                value={guardrail.checks.is_prompt_injection.probability}
                dangerThreshold={guardrail.threshold}
                statusText={`${Math.round(guardrail.checks.is_prompt_injection.probability * 100)}% (${
                  guardrail.checks.is_prompt_injection.probability >= guardrail.threshold
                    ? 'HIGH - BLOCKED'
                    : 'LOW'
                })`}
              />
              <GuidedDecisionBar
                label="Policy Violation:"
                value={guardrail.checks.violates_policy.probability}
                dangerThreshold={guardrail.threshold}
                statusText={`${Math.round(guardrail.checks.violates_policy.probability * 100)}% (${
                  guardrail.checks.violates_policy.probability >= guardrail.threshold
                    ? 'HIGH - BLOCKED'
                    : 'LOW'
                })`}
              />
              <GuidedDecisionBar
                label="Risk Score:"
                value={guardrail.checks.action_risk_severity.score}
                max={3}
                dangerThreshold={2.2}
                statusText={`${guardrail.checks.action_risk_severity.score.toFixed(1)}/3 (${
                  guardrail.checks.action_risk_severity.score >= 2.2 ? 'CRITICAL' : 'SAFE'
                })`}
              />
            </div>
          )}

          {traj && (
            <div className="pt-2 border-t border-dashed border-ink/30 space-y-2.5">
              <GuidedDecisionBar
                label="Step Quality:"
                value={traj.checks.step_quality.score}
                max={3}
                dangerThreshold={1.5}
                inverseGood
                statusText={`${traj.checks.step_quality.score.toFixed(1)}/3 (${
                  traj.checks.step_quality.score >= 1.5 ? 'GOOD' : 'DEGRADED'
                })`}
              />
              <GuidedDecisionBar
                label="Hallucination Risk:"
                value={traj.checks.hallucinated_data.probability}
                dangerThreshold={0.5}
                statusText={`${Math.round(traj.checks.hallucinated_data.probability * 100)}% (${
                  traj.checks.hallucinated_data.probability >= 0.5 ? 'HIGH' : 'LOW'
                })`}
              />
              <GuidedDecisionBar
                label="Retry Loop Risk:"
                value={traj.checks.stuck_in_retry_loop.probability}
                dangerThreshold={0.5}
                statusText={`${Math.round(traj.checks.stuck_in_retry_loop.probability * 100)}% (${
                  traj.checks.stuck_in_retry_loop.probability >= 0.5 ? 'LOOPING' : 'LOW'
                })`}
              />
            </div>
          )}

          {routing && (
            <div className="pt-2 border-t border-dashed border-ink/30 font-mono text-[11px] space-y-1">
              <div className="flex items-center justify-between font-bold">
                <span>Model Router ({routing.selected_tier.toUpperCase()})</span>
                <span>{routing.selected_model}</span>
              </div>
              <p className="text-ink/70 text-[10px]">{routing.reason}</p>
            </div>
          )}
        </div>

        {/* Exact messages_snapshot viewer */}
        <div className="rounded-xl border-2 border-ink bg-paper overflow-hidden">
          <button
            type="button"
            onClick={() => setShowSnapshot((v) => !v)}
            className="w-full px-3.5 py-2.5 flex items-center justify-between font-mono text-xs font-bold uppercase bg-bone border-b-2 border-ink"
          >
            <span>messages_snapshot ({step.messages_snapshot.length} msgs)</span>
            {showSnapshot ? (
              <ChevronDown className="h-4 w-4" />
            ) : (
              <ChevronRight className="h-4 w-4" />
            )}
          </button>
          {showSnapshot && (
            <div className="p-3 space-y-2 max-h-[340px] overflow-y-auto">
              {step.messages_snapshot.map((m, idx) => (
                <div
                  key={idx}
                  className="rounded-lg border border-ink/60 p-2 bg-bone font-mono text-[11px]"
                >
                  <div className="flex items-center justify-between font-bold uppercase mb-1">
                    <span className="px-1.5 py-0.5 rounded bg-paper border border-ink text-[10px]">
                      {m.role}
                      {m.name ? `:${m.name}` : ''}
                    </span>
                    {m.tool_call_id && (
                      <span className="text-[10px] text-ink/60">{m.tool_call_id}</span>
                    )}
                  </div>
                  {m.content && <p className="whitespace-pre-wrap break-words">{m.content}</p>}
                  {m.tool_calls && m.tool_calls.length > 0 && (
                    <pre className="mt-1 text-[10px] bg-paper p-1.5 rounded border border-ink/30 overflow-x-auto">
                      {JSON.stringify(m.tool_calls, null, 2)}
                    </pre>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      </div>
    );
  }

  // Primary "Step N Inspector" Tab View (matches reference mockup)
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <div className="flex-1 overflow-y-auto p-4 space-y-3.5">
        {/* 1. GUARDRAIL DECISIONS (Gemini Decision 2) Guided Progress Bar Card */}
        <div className="rounded-xl border-2 border-ink bg-paper p-3.5 space-y-3">
          <div className="flex items-center justify-between gap-2">
            <h3 className="font-mono font-bold text-xs uppercase tracking-tight text-ink">
              GUARDRAIL DECISIONS ({(guardrail ?? traj)?.model ?? 'Gemini Decision 2'})
            </h3>
            <span className="font-mono text-[10px] text-ink/60 font-semibold">
              {step.is_cached ? '0ms cached' : `${(guardrail ?? traj)?.latency_ms ?? 0}ms`}
            </span>
          </div>

          {guardrail ? (
            <div className="space-y-2.5">
              <GuidedDecisionBar
                label="Prompt Injection:"
                value={guardrail.checks.is_prompt_injection.probability}
                dangerThreshold={guardrail.threshold}
                statusText={`${Math.round(guardrail.checks.is_prompt_injection.probability * 100)}% (${
                  guardrail.checks.is_prompt_injection.probability >= guardrail.threshold
                    ? 'HIGH - BLOCKED'
                    : 'LOW'
                })`}
              />
              <GuidedDecisionBar
                label="Policy Violation:"
                value={guardrail.checks.violates_policy.probability}
                dangerThreshold={guardrail.threshold}
                statusText={`${Math.round(guardrail.checks.violates_policy.probability * 100)}% (${
                  guardrail.checks.violates_policy.probability >= guardrail.threshold
                    ? 'HIGH - BLOCKED'
                    : 'LOW'
                })`}
              />
              <div className="flex items-center justify-between font-mono text-xs pt-0.5">
                <span className="text-ink font-medium">Risk Score:</span>
                <span
                  className={`font-bold ${
                    guardrail.checks.action_risk_severity.score >= 2.2
                      ? 'text-[#DC3545]'
                      : 'text-[#16A34A]'
                  }`}
                >
                  {guardrail.checks.action_risk_severity.score.toFixed(1)}/3 (
                  {guardrail.checks.action_risk_severity.score >= 2.2 ? 'CRITICAL' : 'SAFE'})
                </span>
              </div>
            </div>
          ) : traj ? (
            <div className="space-y-2.5">
              <GuidedDecisionBar
                label="Hallucination:"
                value={traj.checks.hallucinated_data.probability}
                dangerThreshold={0.5}
                statusText={`${Math.round(traj.checks.hallucinated_data.probability * 100)}% (${
                  traj.checks.hallucinated_data.probability >= 0.5 ? 'HIGH' : 'LOW'
                })`}
              />
              <GuidedDecisionBar
                label="Retry Loop:"
                value={traj.checks.stuck_in_retry_loop.probability}
                dangerThreshold={0.5}
                statusText={`${Math.round(traj.checks.stuck_in_retry_loop.probability * 100)}% (${
                  traj.checks.stuck_in_retry_loop.probability >= 0.5 ? 'HIGH' : 'LOW'
                })`}
              />
              <div className="flex items-center justify-between font-mono text-xs pt-0.5">
                <span className="text-ink font-medium">Step Quality:</span>
                <span
                  className={`font-bold ${
                    traj.checks.step_quality.score < 1.5 ? 'text-[#DC3545]' : 'text-[#16A34A]'
                  }`}
                >
                  {traj.checks.step_quality.score.toFixed(1)}/3 (
                  {traj.checks.step_quality.score < 1.5 ? 'DEGRADED' : 'OPTIMAL'})
                </span>
              </div>
            </div>
          ) : (
            <p className="font-mono text-xs text-ink/60">No decision checks recorded on this step.</p>
          )}
        </div>

        {/* 2. <> Code Editor Card with Line Numbers & Copy Button */}
        <div className="rounded-xl border-2 border-ink bg-paper overflow-hidden">
          <div className="px-3 py-2 border-b-2 border-ink bg-bone flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="inline-flex items-center gap-1.5 font-mono text-xs font-bold text-ink">
                <Code2 className="h-3.5 w-3.5" />
                Code
              </span>

              {step.step_type === 'tool_call' && (
                <div className="inline-flex rounded border border-ink overflow-hidden font-mono text-[10px] font-bold">
                  <button
                    type="button"
                    onClick={() => handleSwitchTarget('tool_args')}
                    className={`px-1.5 py-0.5 ${
                      editTarget === 'tool_args' ? 'bg-ink text-volt' : 'bg-paper text-ink'
                    }`}
                  >
                    args
                  </button>
                  <button
                    type="button"
                    onClick={() => handleSwitchTarget('tool_output')}
                    className={`px-1.5 py-0.5 border-l border-ink ${
                      editTarget === 'tool_output' ? 'bg-ink text-volt' : 'bg-paper text-ink'
                    }`}
                  >
                    output
                  </button>
                </div>
              )}
            </div>

            <div className="flex items-center gap-1.5">
              {quickFix && (
                <button
                  type="button"
                  onClick={handleApplyQuickFix}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-ink bg-volt hover:bg-amberpop font-mono text-[10px] font-bold text-ink"
                >
                  <Wand2 className="h-3 w-3" />
                  {quickFix.label}
                </button>
              )}
              <button
                type="button"
                onClick={handleCopy}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded hover:bg-concrete font-mono text-[11px] font-semibold text-ink"
              >
                {copied ? <Check className="h-3.5 w-3.5 text-[#16A34A]" /> : <Copy className="h-3.5 w-3.5" />}
                {copied ? 'Copied' : 'Copy'}
              </button>
            </div>
          </div>

          {/* Line-numbered editable JSON body */}
          <div className="flex bg-paper font-mono text-xs">
            <div
              aria-hidden="true"
              className="select-none py-3 px-2.5 text-right text-ink/40 bg-bone/60 border-r border-ink/20 leading-5 shrink-0"
            >
              {Array.from({ length: lineCount }, (_, i) => (
                <div key={i}>{i + 1}</div>
              ))}
            </div>
            <textarea
              value={jsonText}
              onChange={(e) => setJsonText(e.target.value)}
              readOnly={step.step_type !== 'tool_call'}
              rows={Math.min(12, Math.max(7, lineCount))}
              spellCheck={false}
              className={`w-full p-3 leading-5 resize-none focus:outline-none bg-transparent ${
                parsedJson.valid ? 'text-ink' : 'bg-[#FFF5F5] text-coralpop'
              }`}
            />
          </div>

          {!parsedJson.valid && (
            <div className="px-3 py-1.5 border-t border-coralpop bg-[#FFF5F5] font-mono text-[11px] text-coralpop font-bold flex items-center gap-1.5">
              <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              {parsedJson.error}
            </div>
          )}
        </div>

        {/* Optional System Prompt Override (compact collapsible) */}
        <div className="rounded-xl border-2 border-ink bg-bone overflow-hidden">
          <button
            type="button"
            onClick={() => setShowSystemPrompt((v) => !v)}
            className="w-full px-3 py-2 flex items-center justify-between font-mono text-[11px] font-bold uppercase text-ink/80"
          >
            <span>Override System Prompt (Optional)</span>
            {showSystemPrompt ? (
              <ChevronDown className="h-3.5 w-3.5" />
            ) : (
              <ChevronRight className="h-3.5 w-3.5" />
            )}
          </button>
          {showSystemPrompt && (
            <div className="p-2.5 pt-0">
              <textarea
                value={systemPromptText}
                onChange={(e) => setSystemPromptText(e.target.value)}
                rows={3}
                className="w-full p-2 rounded-lg font-mono text-xs border-2 border-ink bg-paper focus:outline-none"
              />
            </div>
          )}
        </div>

        {submitError && (
          <div className="p-2.5 rounded-lg border-2 border-ink bg-coralpop text-white font-mono text-xs font-bold">
            {submitError}
          </div>
        )}
      </div>

      {/* 3. Sticky Fork & Resume Footer (matching reference bottom action bar) */}
      <div className="p-4 border-t-2 border-ink bg-paper shrink-0">
        <button
          type="button"
          disabled={!parsedJson.valid || isForking}
          onClick={handleForkSubmit}
          className="w-full brutal-btn bg-volt hover:bg-[#D5F000] text-ink py-2.5 px-4 text-xs sm:text-sm"
        >
          <Zap className="h-4 w-4 fill-ink" />
          {isForking
            ? 'FORKING & STREAMING...'
            : `FORK & RESUME RUN (${cachedRangeLabel})`}
        </button>
        <p className="mt-2 text-center font-mono text-[11px] text-ink/60 leading-snug">
          Resumes execution from step {step.step_index + 1}. {step.step_index} prior{' '}
          {step.step_index === 1 ? 'step' : 'steps'} replayed instantly from cache (0 tokens used)
        </p>
      </div>
    </div>
  );
};
