import React, { useEffect, useState } from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { Play, Sparkles, X } from 'lucide-react';
import type { AgentInfo, CreateRunPayload, DemoPreset } from '../types/harness';

interface NewRunModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  agents: AgentInfo[];
  onCreateRun: (payload: CreateRunPayload) => Promise<void>;
}

const MODELS = [
  'gemini-2.5-flash',
  'gemini-2.5-pro',
  'gpt-4o-mini',
  'gpt-4o',
  'claude-3-5-sonnet-latest',
];

export const NewRunModal: React.FC<NewRunModalProps> = ({
  open,
  onOpenChange,
  agents,
  onCreateRun,
}) => {
  const allPresets: DemoPreset[] = agents.flatMap((a) => a.presets);
  const [agentId, setAgentId] = useState<string>('refund_agent');
  const [model, setModel] = useState<string>('gemini-2.5-flash');
  const [taskPrompt, setTaskPrompt] = useState<string>(
    "Process the customer's refund request for order ORD-9042.",
  );
  const [systemPrompt, setSystemPrompt] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    const selected = agents.find((a) => a.id === agentId) ?? agents[0];
    if (selected && !systemPrompt) {
      setSystemPrompt(selected.default_system_prompt);
    }
  }, [agents, agentId]);

  const applyPreset = (preset: DemoPreset) => {
    setAgentId(preset.agent_id);
    setModel(preset.model);
    setTaskPrompt(preset.task_prompt);
    setSystemPrompt(preset.system_prompt);
  };

  const handleAgentChange = (nextId: string) => {
    setAgentId(nextId);
    const ag = agents.find((a) => a.id === nextId);
    if (ag) {
      setSystemPrompt(ag.default_system_prompt);
      if (ag.presets[0]) {
        setTaskPrompt(ag.presets[0].task_prompt);
      }
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!taskPrompt.trim() || !systemPrompt.trim()) return;
    setSubmitting(true);
    try {
      await onCreateRun({
        agent_id: agentId,
        model,
        task_prompt: taskPrompt.trim(),
        system_prompt: systemPrompt.trim(),
      });
      onOpenChange(false);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-ink/60 z-40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 z-50 w-[95vw] max-w-2xl max-h-[90vh] overflow-y-auto bg-paper border-[3px] border-ink shadow-brutal-lg p-5">
          <div className="flex items-start justify-between gap-3 pb-3 border-b-2 border-ink">
            <div>
              <Dialog.Title className="font-display font-bold text-lg uppercase tracking-tight">
                Start New Agent Trace
              </Dialog.Title>
              <Dialog.Description className="text-xs text-ink/75 mt-0.5">
                Pick a seeded demo scenario or customize the prompt and registered agent.
              </Dialog.Description>
            </div>
            <Dialog.Close className="border-2 border-ink p-1 bg-bone hover:bg-coralpop hover:text-white">
              <X className="h-4 w-4" />
            </Dialog.Close>
          </div>

          {/* Preset Bento Row */}
          {allPresets.length > 0 && (
            <div className="mt-4">
              <div className="font-mono text-[11px] font-bold uppercase mb-2 flex items-center gap-1.5">
                <Sparkles className="h-3.5 w-3.5" />
                Seeded Demo Scenarios
              </div>
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-2.5">
                {allPresets.map((preset) => (
                  <button
                    key={preset.id}
                    type="button"
                    onClick={() => applyPreset(preset)}
                    className={`text-left p-2.5 border-2 border-ink shadow-brutal-sm transition-colors ${
                      taskPrompt === preset.task_prompt
                        ? 'bg-amberpop'
                        : 'bg-bone hover:bg-limepop/40'
                    }`}
                  >
                    <span className="brutal-pill bg-ink text-limepop text-[9px] mb-1.5">
                      {preset.badge}
                    </span>
                    <div className="font-display font-bold text-xs leading-snug">{preset.title}</div>
                    <p className="text-[11px] text-ink/75 mt-1 leading-snug">{preset.subtitle}</p>
                  </button>
                ))}
              </div>
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-4 space-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <div>
                <label className="block font-mono text-[11px] font-bold uppercase mb-1">
                  Registered Agent
                </label>
                <select
                  value={agentId}
                  onChange={(e) => handleAgentChange(e.target.value)}
                  className="w-full border-2 border-ink bg-bone px-3 py-2 font-mono text-xs font-semibold"
                >
                  {agents.map((ag) => (
                    <option key={ag.id} value={ag.id}>
                      {ag.name} ({ag.id})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block font-mono text-[11px] font-bold uppercase mb-1">
                  Base Model (Auto-Routed)
                </label>
                <select
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  className="w-full border-2 border-ink bg-bone px-3 py-2 font-mono text-xs font-semibold"
                >
                  {MODELS.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            <div>
              <label className="block font-mono text-[11px] font-bold uppercase mb-1">
                Task Prompt
              </label>
              <textarea
                value={taskPrompt}
                onChange={(e) => setTaskPrompt(e.target.value)}
                rows={2}
                required
                className="w-full border-2 border-ink bg-paper p-2.5 text-sm font-medium focus:outline-none focus:ring-2 focus:ring-ink"
              />
            </div>

            <div>
              <label className="block font-mono text-[11px] font-bold uppercase mb-1">
                System Prompt
              </label>
              <textarea
                value={systemPrompt}
                onChange={(e) => setSystemPrompt(e.target.value)}
                rows={3}
                required
                className="w-full border-2 border-ink bg-paper p-2.5 font-mono text-xs focus:outline-none focus:ring-2 focus:ring-ink"
              />
            </div>

            <div className="flex items-center justify-end gap-2 pt-2 border-t-2 border-ink">
              <Dialog.Close className="brutal-btn bg-bone px-4 py-2 text-xs">Cancel</Dialog.Close>
              <button
                type="submit"
                disabled={submitting}
                className="brutal-btn bg-limepop text-ink px-5 py-2 text-xs"
              >
                <Play className="h-3.5 w-3.5 fill-ink" />
                {submitting ? 'Launching...' : 'Execute & Stream Run'}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
