import { useCallback, useEffect, useMemo, useState } from 'react';
import * as Tabs from '@radix-ui/react-tabs';
import { ArrowLeftRight, Plus } from 'lucide-react';
import { api, useRunStream } from './api/client';
import { DeleteRunModal, type DeleteTarget } from './components/DeleteRunModal';
import { DiffView } from './components/DiffView';
import { NewRunModal } from './components/NewRunModal';
import { RunTree } from './components/RunTree';
import { StepInspector } from './components/StepInspector';
import { StepTimeline } from './components/StepTimeline';
import type {
  AgentInfo,
  CreateRunPayload,
  DemoPreset,
  ForkPayload,
  HealthInfo,
  RunDetail,
  RunSummary,
  Step,
} from './types/harness';

export default function App() {
  const [health, setHealth] = useState<HealthInfo | null>(null);
  const [agents, setAgents] = useState<AgentInfo[]>([]);
  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [activeRun, setActiveRun] = useState<RunDetail | null>(null);
  const [selectedStepIndex, setSelectedStepIndex] = useState<number | null>(null);
  const [rightTab, setRightTab] = useState<'inspect' | 'guardrails' | 'compare'>('inspect');
  const [newRunOpen, setNewRunOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<DeleteTarget>(null);
  const [isDeleting, setIsDeleting] = useState(false);
  const [isForking, setIsForking] = useState(false);
  const [streamingRunId, setStreamingRunId] = useState<string | null>(null);
  const [livePendingStep, setLivePendingStep] = useState<{
    step_index: number;
    step_type: string;
    tool_name?: string;
    model?: string;
  } | null>(null);

  const allPresets = useMemo(() => agents.flatMap((a) => a.presets), [agents]);

  const refreshRuns = useCallback(async () => {
    const list = await api.listRuns();
    setRuns(list);
    return list;
  }, []);

  const loadRunDetail = useCallback(async (runId: string) => {
    const detail = await api.getRun(runId);
    setActiveRun(detail);
    setSelectedStepIndex((prev) => {
      if (prev !== null && detail.steps.some((s) => s.step_index === prev)) return prev;
      const paused = detail.steps.find((s) => s.is_paused);
      if (paused) return paused.step_index;
      const lastTool = [...detail.steps].reverse().find((s) => s.step_type === 'tool_call');
      return lastTool ? lastTool.step_index : (detail.steps[0]?.step_index ?? null);
    });
    if (detail.status === 'running') {
      setStreamingRunId(detail.id);
    }
  }, []);

  useEffect(() => {
    Promise.all([api.getHealth(), api.listAgents(), api.listRuns()])
      .then(([h, ag, rList]) => {
        setHealth(h);
        setAgents(ag);
        setRuns(rList);
        if (rList.length > 0) {
          setSelectedRunId(rList[0].id);
        }
      })
      .catch((err) => {
        console.error('Bootstrap error:', err);
      });
  }, []);

  useEffect(() => {
    if (!selectedRunId) return;
    loadRunDetail(selectedRunId).catch((err) => console.error('Load run error:', err));
  }, [selectedRunId, loadRunDetail]);

  const upsertStreamStep = useCallback((step: Step) => {
    setLivePendingStep(null);
    setActiveRun((prev) => {
      if (!prev || prev.id !== step.run_id) return prev;
      const exists = prev.steps.some((s) => s.step_index === step.step_index);
      const nextSteps = exists
        ? prev.steps.map((s) => (s.step_index === step.step_index ? step : s))
        : [...prev.steps, step].sort((a, b) => a.step_index - b.step_index);

      const totalTokens = nextSteps.reduce((acc, s) => acc + s.tokens_used, 0);
      const totalLatency = nextSteps.reduce((acc, s) => acc + s.latency_ms, 0);
      return {
        ...prev,
        steps: nextSteps,
        total_tokens: totalTokens,
        total_latency_ms: totalLatency,
        status: step.is_paused ? 'paused' : prev.status,
      };
    });

    if (step.is_paused || step.is_edited) {
      setSelectedStepIndex(step.step_index);
    }
  }, []);

  useRunStream(streamingRunId, Boolean(streamingRunId), {
    onStepStarted: (evt) => {
      if (evt.run_id === selectedRunId) {
        setLivePendingStep(evt);
      }
    },
    onStepCompleted: (step) => {
      upsertStreamStep(step);
    },
    onStepPaused: (step) => {
      upsertStreamStep(step);
    },
    onRunFinished: (evt) => {
      setLivePendingStep(null);
      setStreamingRunId(null);
      refreshRuns().catch(() => undefined);
      if (evt.run_id === selectedRunId) {
        loadRunDetail(evt.run_id).catch(() => undefined);
      }
    },
  });

  const handleCreateRun = async (payload: CreateRunPayload) => {
    const { run_id } = await api.createRun(payload);
    setRightTab('inspect');
    setSelectedStepIndex(null);
    setSelectedRunId(run_id);
    setStreamingRunId(run_id);
    await refreshRuns();
  };

  const handleQuickLaunchPreset = async (preset: DemoPreset) => {
    await handleCreateRun({
      agent_id: preset.agent_id,
      model: preset.model,
      task_prompt: preset.task_prompt,
      system_prompt: preset.system_prompt,
    });
  };

  const handleFork = async (payload: ForkPayload) => {
    if (!activeRun) return;
    setIsForking(true);
    try {
      const { new_run_id } = await api.forkRun(activeRun.id, payload);
      setSelectedRunId(new_run_id);
      setStreamingRunId(new_run_id);
      setSelectedStepIndex(payload.step_index);
      await refreshRuns();
    } finally {
      setIsForking(false);
    }
  };

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return;
    setIsDeleting(true);
    try {
      if (deleteTarget.kind === 'all') {
        await api.deleteAllRuns();
        setRuns([]);
        setSelectedRunId(null);
        setActiveRun(null);
        setSelectedStepIndex(null);
        setStreamingRunId(null);
        setLivePendingStep(null);
      } else {
        const { deleted_run_ids } = await api.deleteRun(deleteTarget.run.id);
        const deletedSet = new Set(deleted_run_ids);
        const remaining = runs.filter((r) => !deletedSet.has(r.id));
        setRuns(remaining);

        if (selectedRunId && deletedSet.has(selectedRunId)) {
          setStreamingRunId(null);
          setLivePendingStep(null);
          setSelectedStepIndex(null);
          if (remaining.length > 0) {
            setSelectedRunId(remaining[0].id);
          } else {
            setSelectedRunId(null);
            setActiveRun(null);
          }
        }
      }
      setDeleteTarget(null);
    } catch (err) {
      console.error('Delete run error:', err);
    } finally {
      setIsDeleting(false);
    }
  };

  const selectedStep = useMemo(() => {
    if (!activeRun || selectedStepIndex === null) return null;
    return activeRun.steps.find((s) => s.step_index === selectedStepIndex) ?? null;
  }, [activeRun, selectedStepIndex]);

  const activeRunBadge = activeRun
    ? `${activeRun.parent_run_id ? '#fork-' : '#run-'}${activeRun.id.slice(0, 4)}`
    : '#idle';

  const stepDisplayNumber = selectedStep ? selectedStep.step_index + 1 : 1;

  return (
    <div className="h-screen w-full bg-canvas px-4 sm:px-6 lg:px-8 py-3 flex flex-col overflow-hidden">
      {/* Main Framed Workspace Shell */}
      <div className="flex-1 min-h-0 flex flex-col border-2 border-ink rounded-xl bg-paper shadow-brutal overflow-hidden">
        {/* TOP HEADER BAR (Matches Reference Layout) */}
        <header className="px-5 py-3 border-b-2 border-ink bg-canvas flex flex-wrap items-center justify-between gap-3 shrink-0">
          <div className="space-y-2 min-w-0">
            <h1 className="font-display font-extrabold text-lg sm:text-xl tracking-tight uppercase text-ink">
              REPLAY &amp; FORK HARNESS // AGENT RUNTIME &amp; OBSERVABILITY
            </h1>

            <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] font-bold">
              <span className="px-2.5 py-0.5 rounded-full bg-ink text-white border-2 border-ink">
                ACTIVE RUN: {activeRunBadge}
              </span>
              <span className="px-2.5 py-0.5 rounded-full bg-paper text-ink border-2 border-ink">
                STEPS: {activeRun ? `${activeRun.steps.length}/${activeRun.steps.length}` : '0/0'}
              </span>
              <span className="px-2.5 py-0.5 rounded-full bg-paper text-ink border-2 border-ink">
                TOKENS SAVED: {(activeRun?.tokens_saved_by_cache ?? 0).toLocaleString()} ($0.00)
              </span>
              <span className="px-2.5 py-0.5 rounded-full bg-paper text-ink border-2 border-ink">
                DECISIONS: {(health?.decision_model ?? 'GEMINI DECISIONS API').toUpperCase()}
              </span>
            </div>
          </div>

          {/* Top-Right Action Buttons */}
          <div className="flex items-center gap-2.5 shrink-0">
            <button
              type="button"
              onClick={() => setNewRunOpen(true)}
              className="brutal-btn bg-paper hover:bg-volt text-ink px-3.5 py-2 text-xs uppercase"
            >
              NEW RUN
              <Plus className="h-3.5 w-3.5 stroke-[2.75]" />
            </button>
            <button
              type="button"
              onClick={() => setRightTab('compare')}
              className={`brutal-btn px-3.5 py-2 text-xs uppercase ${
                rightTab === 'compare' ? 'bg-volt text-ink' : 'bg-paper hover:bg-bone text-ink'
              }`}
            >
              <ArrowLeftRight className="h-3.5 w-3.5 stroke-[2.5]" />
              COMPARE BRANCHES
            </button>
          </div>
        </header>

        {/* THREE-COLUMN WORKSPACE DIVIDED BY CRISP 2PX INK LINES */}
        <main className="grid grid-cols-1 lg:grid-cols-12 flex-1 min-h-0 overflow-hidden divide-y-2 lg:divide-y-0 lg:divide-x-2 divide-ink">
          {/* Left Column: RUNS & FORKS */}
          <div className="lg:col-span-3 h-full min-h-0 overflow-hidden">
            <RunTree
              runs={runs}
              selectedRunId={selectedRunId}
              onSelectRun={(id) => {
                setSelectedRunId(id);
                setLivePendingStep(null);
              }}
              onRequestDeleteRun={(run, descendantCount) =>
                setDeleteTarget({ kind: 'single', run, descendantCount })
              }
              onRequestDeleteAll={() =>
                setDeleteTarget({ kind: 'all', totalCount: runs.length })
              }
              presets={allPresets}
              onQuickLaunchPreset={handleQuickLaunchPreset}
            />
          </div>

          {/* Center Column: STEP TIMELINE (Dotted Canvas Inside) */}
          <div className="lg:col-span-5 h-full min-h-0 overflow-hidden">
            <StepTimeline
              run={activeRun}
              selectedStepIndex={selectedStepIndex}
              onSelectStep={(idx) => {
                setSelectedStepIndex(idx);
                if (rightTab === 'compare') setRightTab('inspect');
              }}
              onFocusForkEngine={() => {
                if (activeRun && activeRun.steps.length > 0 && selectedStepIndex === null) {
                  setSelectedStepIndex(activeRun.steps[activeRun.steps.length - 1].step_index);
                }
                setRightTab('inspect');
              }}
              livePendingStep={livePendingStep}
            />
          </div>

          {/* Right Column: INSPECTOR & FORK ENGINE */}
          <section className="lg:col-span-4 h-full min-h-0 bg-paper flex flex-col overflow-hidden">
            <div className="px-4 pt-4 pb-2.5 shrink-0">
              <h2 className="font-display font-bold text-xs uppercase tracking-wider text-ink">
                INSPECTOR &amp; FORK ENGINE
              </h2>
            </div>

            <Tabs.Root
              value={rightTab}
              onValueChange={(v) => setRightTab(v as 'inspect' | 'guardrails' | 'compare')}
              className="flex flex-col flex-1 min-h-0 overflow-hidden"
            >
              {/* 3-Tab Joined Neo-Brutalist Switcher */}
              <div className="px-4 pb-2 shrink-0">
                <Tabs.List className="grid grid-cols-3 rounded-lg border-2 border-ink overflow-hidden shadow-brutal-sm bg-paper">
                  <Tabs.Trigger
                    value="inspect"
                    className="py-2 px-2 font-mono text-[11px] font-bold border-r-2 border-ink data-[state=active]:bg-volt data-[state=active]:text-ink hover:bg-volt/40 transition-colors truncate"
                  >
                    Step {stepDisplayNumber} Inspector
                  </Tabs.Trigger>
                  <Tabs.Trigger
                    value="guardrails"
                    className="py-2 px-2 font-mono text-[11px] font-bold border-r-2 border-ink data-[state=active]:bg-volt data-[state=active]:text-ink hover:bg-volt/40 transition-colors truncate"
                  >
                    Guardrail Checks
                  </Tabs.Trigger>
                  <Tabs.Trigger
                    value="compare"
                    className="py-2 px-2 font-mono text-[11px] font-bold data-[state=active]:bg-volt data-[state=active]:text-ink hover:bg-volt/40 transition-colors truncate"
                  >
                    Diff View
                  </Tabs.Trigger>
                </Tabs.List>
              </div>

              <Tabs.Content value="inspect" className="flex-1 min-h-0 overflow-hidden">
                <StepInspector
                  run={activeRun}
                  step={selectedStep}
                  mode="inspector"
                  isForking={isForking}
                  onFork={handleFork}
                />
              </Tabs.Content>

              <Tabs.Content value="guardrails" className="flex-1 min-h-0 overflow-hidden">
                <StepInspector
                  run={activeRun}
                  step={selectedStep}
                  mode="guardrails"
                  isForking={isForking}
                  onFork={handleFork}
                />
              </Tabs.Content>

              <Tabs.Content value="compare" className="flex-1 min-h-0 overflow-hidden">
                <DiffView runs={runs} activeRun={activeRun} />
              </Tabs.Content>
            </Tabs.Root>
          </section>
        </main>
      </div>

      <NewRunModal
        open={newRunOpen}
        onOpenChange={setNewRunOpen}
        agents={agents}
        onCreateRun={handleCreateRun}
      />

      <DeleteRunModal
        target={deleteTarget}
        deleting={isDeleting}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleConfirmDelete}
      />
    </div>
  );
}
