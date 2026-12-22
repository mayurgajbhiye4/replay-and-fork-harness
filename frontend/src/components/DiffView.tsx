import React, { useEffect, useState } from 'react';
import { ArrowRight, GitCompare, Layers, Sparkles, TrendingDown } from 'lucide-react';
import { api } from '../api/client';
import type { RunDetail, RunDiff, RunSummary, Step } from '../types/harness';

interface DiffViewProps {
  runs: RunSummary[];
  activeRun: RunDetail | null;
}

function shortId(id: string): string {
  return id.slice(0, 8);
}

function summarizeStep(step: Step | null): string {
  if (!step) return '—';
  if (step.step_type === 'tool_call') {
    const body = step.is_paused ? step.tool_args : step.tool_output;
    const raw = JSON.stringify(body ?? {}, null, 2);
    return `${step.tool_name}:\n${raw}`;
  }
  return step.model_output?.content || JSON.stringify(step.model_output?.tool_calls ?? [], null, 2);
}

export const DiffView: React.FC<DiffViewProps> = ({ runs, activeRun }) => {
  const [runAId, setRunAId] = useState<string>('');
  const [runBId, setRunBId] = useState<string>('');
  const [diff, setDiff] = useState<RunDiff | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Auto-select parent vs forked run whenever activeRun changes
  useEffect(() => {
    if (!activeRun) return;
    if (activeRun.parent_run_id) {
      setRunAId(activeRun.parent_run_id);
      setRunBId(activeRun.id);
    } else {
      const childFork = runs.find((r) => r.parent_run_id === activeRun.id);
      if (childFork) {
        setRunAId(activeRun.id);
        setRunBId(childFork.id);
      } else {
        setRunAId(activeRun.id);
        const other = runs.find((r) => r.id !== activeRun.id);
        setRunBId(other?.id ?? '');
      }
    }
  }, [activeRun?.id, activeRun?.parent_run_id, runs.length]);

  useEffect(() => {
    if (!runAId || !runBId || runAId === runBId) {
      setDiff(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    api
      .diffRuns(runAId, runBId)
      .then((res) => {
        if (!cancelled) setDiff(res);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : 'Failed to diff runs');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [runAId, runBId, activeRun?.status, activeRun?.steps.length]);

  if (runs.length < 2) {
    return (
      <div className="p-6 text-center space-y-3">
        <div className="w-12 h-12 mx-auto border-2 border-ink bg-lavenderpop shadow-brutal-sm flex items-center justify-center">
          <GitCompare className="h-6 w-6" />
        </div>
        <p className="font-display font-bold text-sm uppercase">No Forked Branch Yet</p>
        <p className="text-xs text-ink/75 max-w-xs mx-auto leading-relaxed">
          Edit any step in the <span className="font-bold">Inspect & Fork</span> tab and click{' '}
          <span className="font-bold">Fork & Replay</span> to compare Parent vs. Fork side by side.
        </p>
      </div>
    );
  }

  return (
    <div className="p-4 space-y-4 overflow-y-auto h-full">
      {/* Branch selectors */}
      <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
        <div>
          <label className="block font-mono text-[10px] font-bold uppercase mb-1">
            Branch A (Parent)
          </label>
          <select
            value={runAId}
            onChange={(e) => setRunAId(e.target.value)}
            className="w-full border-2 border-ink bg-paper px-2 py-1.5 font-mono text-xs font-semibold"
          >
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {shortId(r.id)} · {r.parent_run_id ? `Fork@S${r.forked_from_step}` : 'Root'} ({r.status})
              </option>
            ))}
          </select>
        </div>

        <ArrowRight className="h-4 w-4 mt-4 shrink-0" />

        <div>
          <label className="block font-mono text-[10px] font-bold uppercase mb-1">
            Branch B (Fork)
          </label>
          <select
            value={runBId}
            onChange={(e) => setRunBId(e.target.value)}
            className="w-full border-2 border-ink bg-paper px-2 py-1.5 font-mono text-xs font-semibold"
          >
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {shortId(r.id)} · {r.parent_run_id ? `Fork@S${r.forked_from_step}` : 'Root'} ({r.status})
              </option>
            ))}
          </select>
        </div>
      </div>

      {loading && (
        <div className="p-4 border-2 border-dashed border-ink font-mono text-xs text-center">
          Computing branch diff...
        </div>
      )}

      {error && (
        <div className="p-3 border-2 border-ink bg-coralpop text-white font-mono text-xs font-bold">
          {error}
        </div>
      )}

      {diff && (
        <>
          {/* Signature Neo-Brutalist Cache Savings Top Banner */}
          <div className="rounded-xl border-2 border-ink bg-volt p-3 shadow-brutal-sm">
            <div className="flex items-center gap-2 font-display font-bold text-sm uppercase tracking-tight">
              <Layers className="h-4 w-4 shrink-0" />
              <span>{diff.banner_summary}</span>
            </div>
            <p className="font-mono text-[11px] mt-1 text-ink/90">{diff.evaluation_summary.verdict}</p>
          </div>

          {/* Bento Metrics Delta Cards */}
          <div className="grid grid-cols-3 gap-2">
            <div className="rounded-lg border-2 border-ink bg-bone p-2">
              <div className="font-mono text-[10px] uppercase text-ink/70 flex items-center gap-1">
                <TrendingDown className="h-3 w-3" /> Cached Savings
              </div>
              <div className="font-mono font-bold text-sm">
                {diff.tokens_saved_by_cache.toLocaleString()} tok ({diff.tokens_saved_pct}%)
              </div>
            </div>
            <div className="rounded-lg border-2 border-ink bg-bone p-2">
              <div className="font-mono text-[10px] uppercase text-ink/70">Divergence</div>
              <div className="font-mono font-bold text-sm">
                {diff.divergence_step !== null ? `Step #${diff.divergence_step + 1}` : 'None'}
              </div>
            </div>
            <div className="rounded-lg border-2 border-ink bg-bone p-2">
              <div className="font-mono text-[10px] uppercase text-ink/70 flex items-center gap-1">
                <Sparkles className="h-3 w-3" /> Avg Quality
              </div>
              <div className="font-mono font-bold text-sm">
                {diff.evaluation_summary.run_a_avg_quality ?? '—'} →{' '}
                {diff.evaluation_summary.run_b_avg_quality ?? '—'}
              </div>
            </div>
          </div>

          {/* Side-by-Side Step Matrix */}
          <div className="space-y-2.5">
            {diff.step_pairs.map((pair) => {
              const badgeColor =
                pair.status === 'shared_cached'
                  ? 'bg-concrete text-ink'
                  : pair.status === 'divergence'
                    ? 'bg-amberpop text-ink'
                    : pair.status === 'branch_only_b'
                      ? 'bg-limepop text-ink'
                      : 'bg-lavenderpop text-ink';

              return (
                <div key={pair.step_index} className="rounded-xl border-2 border-ink bg-paper shadow-brutal-sm overflow-hidden">
                  <div className="px-2.5 py-1.5 border-b-2 border-ink bg-bone flex items-center justify-between">
                    <span className="font-mono text-xs font-bold">STEP #{pair.step_index}</span>
                    <span className={`brutal-pill text-[10px] ${badgeColor}`}>
                      {pair.status.replace('_', ' ')}
                    </span>
                  </div>

                  <div className="grid grid-cols-2 divide-x-2 divide-ink">
                    <div className="p-2 min-w-0">
                      <div className="font-mono text-[10px] font-bold uppercase text-ink/70 mb-1 flex items-center justify-between">
                        <span>Parent ({pair.step_a?.step_type ?? '—'})</span>
                        {pair.step_a && <span>{pair.step_a.tokens_used} tok</span>}
                      </div>
                      <pre className="font-mono text-[10px] whitespace-pre-wrap break-words max-h-32 overflow-y-auto bg-bone p-1.5 border border-ink/30">
                        {summarizeStep(pair.step_a)}
                      </pre>
                    </div>

                    <div className="p-2 min-w-0">
                      <div className="font-mono text-[10px] font-bold uppercase text-ink/70 mb-1 flex items-center justify-between">
                        <span>Fork ({pair.step_b?.step_type ?? '—'})</span>
                        {pair.step_b && (
                          <span className={pair.step_b.is_cached ? 'font-bold text-ink' : ''}>
                            {pair.step_b.is_cached ? '0 tok (cached)' : `${pair.step_b.tokens_used} tok`}
                          </span>
                        )}
                      </div>
                      <pre className="font-mono text-[10px] whitespace-pre-wrap break-words max-h-32 overflow-y-auto bg-bone p-1.5 border border-ink/30">
                        {summarizeStep(pair.step_b)}
                      </pre>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
};
