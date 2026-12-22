import React from 'react';
import * as Dialog from '@radix-ui/react-dialog';
import { AlertTriangle, Trash2, X } from 'lucide-react';
import type { RunSummary } from '../types/harness';

export type DeleteTarget =
  | { kind: 'single'; run: RunSummary; descendantCount: number }
  | { kind: 'all'; totalCount: number }
  | null;

interface DeleteRunModalProps {
  target: DeleteTarget;
  deleting: boolean;
  onClose: () => void;
  onConfirm: () => Promise<void>;
}

export const DeleteRunModal: React.FC<DeleteRunModalProps> = ({
  target,
  deleting,
  onClose,
  onConfirm,
}) => {
  const open = target !== null;

  return (
    <Dialog.Root open={open} onOpenChange={(isOpen) => !isOpen && !deleting && onClose()}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 bg-ink/55 z-40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2 z-50 w-[92vw] max-w-md bg-paper border-[3px] border-ink rounded-xl shadow-brutal-lg p-5">
          <div className="flex items-start justify-between gap-3 pb-3 border-b-2 border-ink">
            <div className="flex items-center gap-2">
              <span className="w-8 h-8 rounded-lg border-2 border-ink bg-coralpop text-white flex items-center justify-center shrink-0">
                <AlertTriangle className="h-4 w-4" />
              </span>
              <div>
                <Dialog.Title className="font-display font-bold text-base uppercase tracking-tight">
                  {target?.kind === 'all'
                    ? 'Clear All Runs & Forks'
                    : target?.run.parent_run_id
                      ? 'Delete Forked Branch'
                      : 'Delete Run & Lineage'}
                </Dialog.Title>
                <Dialog.Description className="font-mono text-[11px] text-ink/65">
                  This permanently removes the trace from SQLite/DB.
                </Dialog.Description>
              </div>
            </div>
            <Dialog.Close
              disabled={deleting}
              className="rounded-lg border-2 border-ink p-1 bg-bone hover:bg-coralpop hover:text-white transition-colors"
            >
              <X className="h-4 w-4" />
            </Dialog.Close>
          </div>

          {target && (
            <div className="mt-4 space-y-3">
              {target.kind === 'all' ? (
                <div className="rounded-xl border-2 border-ink bg-bone p-3 font-mono text-xs leading-relaxed">
                  You are about to permanently delete all{' '}
                  <span className="font-bold text-coralpop">{target.totalCount}</span> recorded runs,
                  forks, and steps. The Step Timeline and Inspector will be cleared.
                </div>
              ) : (
                <div className="rounded-xl border-2 border-ink bg-bone p-3 space-y-1.5 font-mono text-xs">
                  <div className="font-bold text-ink">
                    {target.run.parent_run_id
                      ? `FORK #${target.run.id.replace(/-/g, '').slice(0, 4).toUpperCase()} (Step ${target.run.forked_from_step} Edit)`
                      : `RUN #${target.run.id.replace(/-/g, '').slice(0, 4).toUpperCase()} (${target.run.agent_id})`}
                  </div>
                  <p className="text-ink/75 line-clamp-2">{target.run.task_prompt}</p>
                  {target.descendantCount > 0 && (
                    <div className="mt-2 pt-2 border-t border-dashed border-ink/40 text-coralpop font-bold">
                      Also deletes {target.descendantCount} child{' '}
                      {target.descendantCount === 1 ? 'fork' : 'forks'} branched from this run.
                    </div>
                  )}
                </div>
              )}

              <div className="flex items-center justify-end gap-2.5 pt-2 border-t-2 border-ink">
                <button
                  type="button"
                  disabled={deleting}
                  onClick={onClose}
                  className="brutal-btn bg-bone hover:bg-concrete text-ink px-4 py-2 text-xs uppercase"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={deleting}
                  onClick={onConfirm}
                  className="brutal-btn bg-coralpop hover:bg-[#c82333] text-white px-4 py-2 text-xs uppercase"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                  {deleting ? 'Deleting...' : target.kind === 'all' ? 'Clear All' : 'Delete'}
                </button>
              </div>
            </div>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
};
