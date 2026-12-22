import { useEffect, useRef } from 'react';
import type {
  AgentInfo,
  CreateRunPayload,
  ForkPayload,
  HealthInfo,
  RunDetail,
  RunDiff,
  RunSummary,
  Step,
} from '../types/harness';

const RAW_BASE = import.meta.env.VITE_API_BASE_URL ?? '';
export const API_BASE = RAW_BASE.replace(/\/$/, '');

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
    ...init,
  });
  if (!res.ok) {
    const text = await res.text();
    throw new Error(`API ${res.status}: ${text || res.statusText}`);
  }
  return (await res.json()) as T;
}

export const api = {
  getHealth: () => request<HealthInfo>('/api/health'),
  listAgents: () => request<AgentInfo[]>('/api/agents'),
  listRuns: () => request<RunSummary[]>('/api/runs'),
  getRun: (runId: string) => request<RunDetail>(`/api/runs/${runId}`),
  createRun: (payload: CreateRunPayload) =>
    request<{ run_id: string }>('/api/runs', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  forkRun: (runId: string, payload: ForkPayload) =>
    request<{ new_run_id: string }>(`/api/runs/${runId}/fork`, {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
  deleteRun: (runId: string) =>
    request<{ deleted_run_ids: string[] }>(`/api/runs/${runId}`, {
      method: 'DELETE',
    }),
  deleteAllRuns: () =>
    request<{ deleted_count: number }>('/api/runs', {
      method: 'DELETE',
    }),
  diffRuns: (runA: string, runB: string) =>
    request<RunDiff>(`/api/runs/${runA}/diff/${runB}`),
};

export interface StreamHandlers {
  onStepStarted?: (payload: {
    run_id: string;
    step_index: number;
    step_type: string;
    tool_name?: string;
    model?: string;
  }) => void;
  onStepCompleted?: (step: Step) => void;
  onStepPaused?: (step: Step) => void;
  onRunFinished?: (payload: {
    run_id: string;
    status: string;
    total_tokens?: number;
    tokens_saved_by_cache?: number;
    total_latency_ms?: number;
  }) => void;
}

export function useRunStream(
  runId: string | null,
  enabled: boolean,
  handlers: StreamHandlers,
): void {
  const handlersRef = useRef(handlers);
  handlersRef.current = handlers;

  useEffect(() => {
    if (!runId || !enabled) return;

    const es = new EventSource(`${API_BASE}/api/runs/${runId}/stream`);

    const handleStarted = (evt: MessageEvent) => {
      try {
        handlersRef.current.onStepStarted?.(JSON.parse(evt.data));
      } catch {
        // ignore parse errors
      }
    };

    const handleCompleted = (evt: MessageEvent) => {
      try {
        handlersRef.current.onStepCompleted?.(JSON.parse(evt.data) as Step);
      } catch {
        // ignore parse errors
      }
    };

    const handlePaused = (evt: MessageEvent) => {
      try {
        handlersRef.current.onStepPaused?.(JSON.parse(evt.data) as Step);
      } catch {
        // ignore parse errors
      }
    };

    const handleFinished = (evt: MessageEvent) => {
      try {
        handlersRef.current.onRunFinished?.(JSON.parse(evt.data));
      } catch {
        // ignore parse errors
      }
      es.close();
    };

    es.addEventListener('step_started', handleStarted as EventListener);
    es.addEventListener('step_completed', handleCompleted as EventListener);
    es.addEventListener('step_paused', handlePaused as EventListener);
    es.addEventListener('run_finished', handleFinished as EventListener);

    es.onerror = () => {
      es.close();
    };

    return () => {
      es.close();
    };
  }, [runId, enabled]);
}
