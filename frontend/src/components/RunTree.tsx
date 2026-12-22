import React, { useMemo } from 'react';
import { Loader2, Play, Sparkles, Trash2, Zap } from 'lucide-react';
import type { DemoPreset, RunSummary } from '../types/harness';

interface RunTreeProps {
  runs: RunSummary[];
  selectedRunId: string | null;
  onSelectRun: (runId: string) => void;
  onRequestDeleteRun: (run: RunSummary, descendantCount: number) => void;
  onRequestDeleteAll: () => void;
  presets: DemoPreset[];
  onQuickLaunchPreset: (preset: DemoPreset) => void;
}

interface TreeNode {
  run: RunSummary;
  children: TreeNode[];
}

function formatRunNumber(id: string): string {
  return id.replace(/-/g, '').slice(0, 4).toUpperCase();
}

function formatAgentTitle(agentId: string): string {
  if (agentId === 'refund_agent') return 'Order Refund Agent';
  if (agentId === 'incident_agent') return 'SRE Incident Rollback';
  return agentId.replace(/_/g, ' ');
}

export const RunTree: React.FC<RunTreeProps> = ({
  runs,
  selectedRunId,
  onSelectRun,
  onRequestDeleteRun,
  onRequestDeleteAll,
  presets,
  onQuickLaunchPreset,
}) => {
  const countDescendants = (node: TreeNode): number =>
    node.children.reduce((acc, child) => acc + 1 + countDescendants(child), 0);
  const tree = useMemo(() => {
    const map = new Map<string, TreeNode>();
    runs.forEach((run) => map.set(run.id, { run, children: [] }));
    const roots: TreeNode[] = [];
    runs.forEach((run) => {
      const node = map.get(run.id)!;
      if (run.parent_run_id && map.has(run.parent_run_id)) {
        map.get(run.parent_run_id)!.children.push(node);
      } else {
        roots.push(node);
      }
    });
    const sortNodes = (nodes: TreeNode[]) => {
      nodes.sort(
        (a, b) => new Date(b.run.created_at).getTime() - new Date(a.run.created_at).getTime(),
      );
      nodes.forEach((n) => sortNodes(n.children));
    };
    sortNodes(roots);
    return roots;
  }, [runs]);

  const renderNode = (node: TreeNode, depth = 0) => {
    const { run } = node;
    const isSelected = run.id === selectedRunId;
    const isFork = Boolean(run.parent_run_id);
    const shortNum = formatRunNumber(run.id);

    return (
      <div key={run.id} className={depth > 0 ? 'relative pl-6 mt-3' : 'mt-3 first:mt-0'}>
        {/* L-shaped tree connector for forked children */}
        {depth > 0 && (
          <>
            <div className="absolute left-2 -top-3 h-[34px] w-[2px] bg-ink" />
            <div className="absolute left-2 top-[20px] w-4 h-[2px] bg-ink" />
          </>
        )}

        <div
          role="button"
          tabIndex={0}
          onClick={() => onSelectRun(run.id)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              onSelectRun(run.id);
            }
          }}
          className={`group relative w-full text-left p-3 rounded-xl border-2 border-ink cursor-pointer transition-all duration-100 ${
            isSelected
              ? 'bg-bone shadow-brutal ring-2 ring-ink -translate-x-[1px] -translate-y-[1px]'
              : 'bg-paper hover:bg-bone shadow-brutal-sm hover:-translate-x-[1px] hover:-translate-y-[1px]'
          }`}
        >
          {/* Title line + per-card Delete Button */}
          <div className="flex items-start justify-between gap-2">
            <div className="font-mono font-bold text-xs text-ink leading-snug min-w-0">
              {isFork
                ? `FORK #${shortNum} - Step ${run.forked_from_step} Edit`
                : `RUN #${shortNum} - ${formatAgentTitle(run.agent_id)}`}
            </div>
            <button
              type="button"
              title={isFork ? 'Delete fork' : 'Delete run & child forks'}
              aria-label={isFork ? 'Delete fork' : 'Delete run'}
              onClick={(e) => {
                e.stopPropagation();
                onRequestDeleteRun(run, countDescendants(node));
              }}
              className="shrink-0 p-1 rounded-md border border-transparent text-ink/45 hover:text-white hover:bg-coralpop hover:border-ink transition-colors"
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </div>

          {/* Status & Metadata */}
          <div className="mt-2 space-y-1.5">
            {isFork ? (
              <>
                <div className="flex items-center gap-1.5">
                  {run.status === 'running' ? (
                    <span className="brutal-pill bg-volt text-ink border border-ink">
                      <Loader2 className="h-3 w-3 animate-spin" />
                      STREAMING
                    </span>
                  ) : isSelected ? (
                    <span className="brutal-pill bg-emeraldpop text-white">ACTIVE</span>
                  ) : run.status === 'paused' ? (
                    <span className="brutal-pill bg-coralpop text-white">PAUSED</span>
                  ) : run.status === 'failed' ? (
                    <span className="brutal-pill bg-coralpop text-white">FAILED</span>
                  ) : (
                    <span className="brutal-pill bg-emeraldpop text-white">COMPLETED</span>
                  )}
                </div>
                <div className="font-mono text-[10px] text-ink/70 leading-relaxed pt-0.5">
                  <div>FORKED @ STEP {run.forked_from_step}</div>
                  {(run.forked_from_step ?? 0) > 0 && (
                    <div>
                      CACHED STEPS{' '}
                      {run.forked_from_step === 1
                        ? '0'
                        : `0–${(run.forked_from_step ?? 1) - 1}`}
                    </div>
                  )}
                </div>
              </>
            ) : (
              <>
                {run.status === 'completed' ? (
                  <span className="brutal-pill bg-emeraldpop text-white">COMPLETED</span>
                ) : run.status === 'running' ? (
                  <span className="brutal-pill bg-volt text-ink border border-ink">
                    <Loader2 className="h-3 w-3 animate-spin" />
                    RUNNING
                  </span>
                ) : (
                  <div className="font-mono text-[11px] text-ink/65">
                    Original - {run.status === 'paused' ? 'PAUSED / BLOCKED' : 'FAILED / PAUSED'}
                  </div>
                )}
              </>
            )}
          </div>
        </div>

        {node.children.length > 0 && (
          <div>{node.children.map((child) => renderNode(child, depth + 1))}</div>
        )}
      </div>
    );
  };

  return (
    <aside className="flex flex-col h-full bg-canvas overflow-hidden">
      <div className="px-4 pt-4 pb-2.5 flex items-center justify-between gap-2 shrink-0">
        <h2 className="font-display font-bold text-xs uppercase tracking-wider text-ink">
          RUNS &amp; FORKS
        </h2>
        {runs.length > 0 && (
          <button
            type="button"
            onClick={onRequestDeleteAll}
            title="Clear all runs & forks"
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md border-2 border-ink bg-paper hover:bg-coralpop hover:text-white font-mono text-[10px] font-bold uppercase shadow-[2px_2px_0px_#111111] transition-colors"
          >
            <Trash2 className="h-3 w-3" />
            Clear All
          </button>
        )}
      </div>

      <div className="flex-1 overflow-y-auto px-4 pb-5">
        {runs.length === 0 ? (
          <div className="space-y-3">
            <div className="rounded-xl border-2 border-dashed border-ink p-3 bg-paper">
              <p className="font-display font-bold text-xs uppercase mb-1 flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5" />
                One-Click Demo Runs
              </p>
              <p className="text-xs text-ink/75 leading-relaxed">
                Launch a seeded scenario to inspect cached steps, guardrails, and live branching.
              </p>
            </div>
            {presets.map((preset) => (
              <button
                key={preset.id}
                type="button"
                onClick={() => onQuickLaunchPreset(preset)}
                className="w-full text-left p-3 rounded-xl border-2 border-ink bg-paper shadow-brutal-sm hover:bg-volt/25 transition-colors"
              >
                <div className="flex items-center justify-between gap-2 mb-1">
                  <span className="brutal-pill bg-ink text-volt text-[10px]">{preset.badge}</span>
                  <Play className="h-3.5 w-3.5 fill-ink" />
                </div>
                <p className="font-bold text-xs text-ink">{preset.title}</p>
                <p className="text-[11px] text-ink/70 mt-1 leading-snug">{preset.subtitle}</p>
              </button>
            ))}
          </div>
        ) : (
          <div>
            {tree.map((node) => renderNode(node, 0))}

            {presets.length > 0 && (
              <div className="mt-6 pt-3 border-t-2 border-dashed border-ink/30">
                <p className="font-mono text-[10px] font-bold uppercase tracking-wider text-ink/60 mb-2 flex items-center gap-1">
                  <Zap className="h-3 w-3" /> Quick Demo Presets
                </p>
                <div className="space-y-2">
                  {presets.map((preset) => (
                    <button
                      key={preset.id}
                      type="button"
                      onClick={() => onQuickLaunchPreset(preset)}
                      className="w-full text-left px-3 py-2 rounded-lg border-2 border-ink bg-paper hover:bg-volt text-xs font-bold flex items-center justify-between gap-2 shadow-brutal-sm transition-colors"
                    >
                      <span className="truncate">{preset.title}</span>
                      <Play className="h-3 w-3 shrink-0 fill-ink" />
                    </button>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}
      </div>
    </aside>
  );
};
