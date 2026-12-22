import React from 'react';
import { AlertTriangle, Clock, Coins, GitFork, Layers, Loader2 } from 'lucide-react';
import type { RunDetail, Step } from '../types/harness';

interface StepTimelineProps {
  run: RunDetail | null;
  selectedStepIndex: number | null;
  onSelectStep: (stepIndex: number) => void;
  onFocusForkEngine: () => void;
  livePendingStep: {
    step_index: number;
    step_type: string;
    tool_name?: string;
    model?: string;
  } | null;
}

function formatStepTime(iso: string): string {
  try {
    return new Date(iso).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '—';
  }
}

function getStepTitle(step: Step): string {
  if (step.step_type === 'tool_call') {
    return `TOOL: ${step.tool_name ?? 'tool'}`;
  }
  if (step.step_type === 'final_answer') {
    return 'FINAL ANSWER';
  }
  return 'LLM CALL';
}

function getStepPreview(step: Step): string {
  if (step.step_type === 'tool_call') {
    if (step.is_paused) {
      const guardrail = step.decision_checks?.pre_tool_guardrail;
      if (guardrail) {
        const polPct = Math.round(guardrail.checks.violates_policy.probability * 100);
        const injPct = Math.round(guardrail.checks.is_prompt_injection.probability * 100);
        const reason =
          polPct >= injPct
            ? `Policy Violation (${polPct}% probability: ${guardrail.triggered_rules[0] ?? 'exceeds safety threshold'})`
            : `Prompt Injection (${injPct}% probability detected in tool context)`;
        return `GEMINI DECISIONS API BLOCK: ${reason}`;
      }
      if (step.tool_output && typeof step.tool_output.message === 'string') {
        return step.tool_output.message;
      }
    }
    if (step.tool_output) {
      const compact = JSON.stringify(step.tool_output);
      return `Output: ${compact.length > 130 ? `${compact.slice(0, 130)}…` : compact}`;
    }
    return `Args: ${JSON.stringify(step.tool_args ?? {})}`;
  }

  const content = step.model_output?.content ?? '';
  if (content) return content;
  const tc = step.model_output?.tool_calls?.[0];
  if (tc) return `Invoke ${tc.function.name}(${tc.function.arguments})`;
  return '—';
}

function StepPill({ step }: { step: Step }) {
  if (step.is_paused) {
    return (
      <span className="brutal-pill bg-coralpop text-white shrink-0">
        PAUSED // GUARDRAIL BLOCKED
      </span>
    );
  }
  if (step.is_cached) {
    const bgClass = step.step_type === 'tool_call' ? 'bg-skypop text-ink' : 'bg-amberpop text-ink';
    return <span className={`brutal-pill ${bgClass} shrink-0`}>CACHED · $0</span>;
  }
  if (step.is_edited) {
    return <span className="brutal-pill bg-volt text-ink border border-ink shrink-0">EDITED · FORK</span>;
  }
  return (
    <span className="brutal-pill bg-emeraldpop text-white shrink-0">
      LIVE{step.tokens_used > 0 ? ` · ${step.tokens_used} TOK` : ''}
    </span>
  );
}

export const StepTimeline: React.FC<StepTimelineProps> = ({
  run,
  selectedStepIndex,
  onSelectStep,
  onFocusForkEngine,
  livePendingStep,
}) => {
  if (!run) {
    return (
      <section className="timeline-dotted-canvas flex flex-col items-center justify-center p-8 text-center h-full">
        <div className="w-14 h-14 rounded-xl border-2 border-ink bg-volt shadow-brutal flex items-center justify-center mb-4">
          <Layers className="h-7 w-7" />
        </div>
        <h2 className="font-display font-bold text-lg uppercase tracking-tight mb-1.5">
          STEP TIMELINE
        </h2>
        <p className="text-xs text-ink/75 max-w-sm leading-relaxed font-mono">
          Select a run from <span className="font-bold">RUNS &amp; FORKS</span> or click{' '}
          <span className="font-bold">NEW RUN +</span> to stream atomic steps live over SSE.
        </p>
      </section>
    );
  }

  const showForkReplayCard = run.steps.length > 0 && !livePendingStep;
  const nextStepNum = run.steps.length + 1;

  return (
    <section className="timeline-dotted-canvas flex flex-col h-full overflow-hidden">
      <div className="px-5 pt-4 pb-2.5 flex items-center justify-between gap-2 shrink-0">
        <h2 className="font-display font-bold text-xs uppercase tracking-wider text-ink">
          STEP TIMELINE
        </h2>
        <span className="font-mono text-[11px] text-ink/65 truncate max-w-[65%]">
          {run.task_prompt}
        </span>
      </div>

      <div className="flex-1 overflow-y-auto px-5 pb-6 pt-1">
        <div className="space-y-4 relative">
          {run.steps.map((step, idx) => {
            const isSelected = step.step_index === selectedStepIndex;
            const isLastItem = idx === run.steps.length - 1 && !livePendingStep && !showForkReplayCard;
            const displayNum = step.step_index + 1;

            const bulletClass = step.is_paused
              ? 'bg-coralpop text-white'
              : step.is_edited
                ? 'bg-volt text-ink'
                : step.is_cached
                  ? 'bg-paper text-ink'
                  : 'bg-paper text-ink';

            const innerCard = (
              <div
                className={`p-3.5 rounded-[10px] bg-paper transition-all duration-100 ${
                  step.is_paused
                    ? 'border-2 border-ink'
                    : isSelected
                      ? 'border-2 border-ink shadow-brutal-lg ring-2 ring-ink -translate-x-[1px] -translate-y-[1px]'
                      : 'border-2 border-ink shadow-brutal hover:-translate-x-[1px] hover:-translate-y-[1px]'
                }`}
              >
                {/* Row 1: Step Title + Colored Pill */}
                <div className="flex items-start justify-between gap-2 mb-1.5">
                  <div className="font-mono font-bold text-sm text-ink tracking-tight">
                    {getStepTitle(step)}
                  </div>
                  <StepPill step={step} />
                </div>

                {/* Row 2: Output / Warning Preview */}
                <div
                  className={`text-xs leading-relaxed font-mono line-clamp-3 break-words ${
                    step.is_paused ? 'text-ink flex items-start gap-1.5' : 'text-ink/80'
                  }`}
                >
                  {step.is_paused && (
                    <AlertTriangle className="h-3.5 w-3.5 text-ink shrink-0 mt-0.5" />
                  )}
                  <span>{getStepPreview(step)}</span>
                </div>

                {/* Row 3: Timestamp + Tokens + Decision badge */}
                <div className="mt-2.5 flex flex-wrap items-center gap-3 font-mono text-[11px] text-ink/60">
                  <span className="inline-flex items-center gap-1">
                    <Clock className="h-3 w-3" />
                    Step at {formatStepTime(step.created_at)}
                  </span>
                  <span className="inline-flex items-center gap-1">
                    <Coins className="h-3 w-3" />
                    {step.is_cached
                      ? '0 Tokens: $0'
                      : `${step.tokens_used.toLocaleString()} Tokens`}
                  </span>
                  {step.decision_checks?.model_routing && (
                    <span className="text-[10px] font-semibold text-ink/75">
                      · {step.decision_checks.model_routing.selected_model}
                    </span>
                  )}
                </div>
              </div>
            );

            return (
              <div key={step.id} className="relative pl-12">
                {/* Vertical dashed connector line */}
                {!isLastItem && (
                  <div className="absolute left-[17px] top-9 bottom-[-20px] border-l-2 border-dashed border-ink" />
                )}

                {/* Circular colored step bullet */}
                <button
                  type="button"
                  onClick={() => onSelectStep(step.step_index)}
                  className={`absolute left-0 top-3 w-9 h-9 rounded-full border-2 border-ink flex items-center justify-center font-mono text-sm font-bold transition-transform ${bulletClass} ${
                    isSelected ? 'scale-105 ring-2 ring-ink ring-offset-1' : ''
                  }`}
                >
                  {displayNum}
                </button>

                {/* Step Card (hazard-striped border if guardrail blocked!) */}
                <button
                  type="button"
                  onClick={() => onSelectStep(step.step_index)}
                  className="w-full text-left block"
                >
                  {step.is_paused ? (
                    <div
                      className={`hazard-stripe-frame p-[5px] rounded-xl border-2 border-ink shadow-brutal ${
                        isSelected ? 'ring-2 ring-ink' : ''
                      }`}
                    >
                      {innerCard}
                    </div>
                  ) : (
                    innerCard
                  )}
                </button>
              </div>
            );
          })}

          {/* Live SSE streaming pending step */}
          {livePendingStep && (
            <div className="relative pl-12">
              <div className="absolute left-0 top-3 w-9 h-9 rounded-full border-2 border-ink bg-volt flex items-center justify-center">
                <Loader2 className="h-4 w-4 animate-spin text-ink" />
              </div>
              <div className="p-3.5 rounded-xl border-2 border-dashed border-ink bg-volt/20">
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-bold text-xs uppercase flex items-center gap-2">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {livePendingStep.tool_name
                      ? `TOOL: ${livePendingStep.tool_name}`
                      : `LLM CALL (${livePendingStep.model ?? 'routing...'})`}
                  </span>
                  <span className="brutal-pill bg-volt text-ink border border-ink">STREAMING</span>
                </div>
              </div>
            </div>
          )}

          {/* Bottom FORK REPLAY POINT dashed card (matching reference Step 4) */}
          {showForkReplayCard && (
            <div className="relative pl-12 pt-1">
              <div className="absolute left-0 top-3.5 w-9 h-9 rounded-full border-2 border-ink bg-volt flex items-center justify-center font-mono text-sm font-bold text-ink">
                {nextStepNum}
              </div>
              <button
                type="button"
                onClick={onFocusForkEngine}
                className="w-full text-left p-3.5 rounded-xl border-2 border-dashed border-[#C7DC00] bg-[#FFFFF5] hover:bg-volt/25 transition-colors"
              >
                <div className="font-mono font-bold text-xs uppercase tracking-wide text-ink">
                  FORK REPLAY POINT
                </div>
                <div className="mt-1.5 inline-flex items-center gap-1.5 font-mono text-xs font-semibold text-ink/80">
                  <GitFork className="h-3.5 w-3.5" />
                  FORK &amp; RESUME FROM HERE
                </div>
              </button>
            </div>
          )}
        </div>
      </div>
    </section>
  );
};
