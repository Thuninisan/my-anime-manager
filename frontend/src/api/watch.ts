import { apiFetch } from './client';
import { toast } from 'sonner';
export function watch<T = unknown>(
  path: string,
  method = 'GET',
  body?: unknown,
) {
  return apiFetch<T>(
    '/api/watch-sync/' + path,
    {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined,
    },
    path === 'nfo/backfill' ? 1800000 : 30000,
  );
}
export function report(e: unknown) {
  toast.error(e instanceof Error ? e.message : '请求失败');
}
export type Choice = { id: string; name: string };
export type Policy = {
  libraries: string[];
  add: boolean;
  finish: boolean;
  manual: boolean;
  undo: boolean;
  held: string;
  undo_mode: string;
  hours: number;
  strategy: string;
};
export type Binding = Choice & {
  jelly: string;
  bgm: number | null;
  username: string | null;
  mam_user_id: string | null;
  policy: Policy;
  status: string;
};
export type Overview = { server_configured: boolean; counts: Record<string, number>; expired: number };
export type Job = {
  id: string;
  binding: string;
  at: number;
  kind: string;
  status: string;
  detail: string;
  item: string;
  path?: string;
  run?: string;
  movie?: boolean;
};
export type Preview = {
  mode: string;
  binding: string;
  rows: {
    library: string;
    name: string;
    title: string;
    action: string;
    reason?: string;
    target: number[] | null;
  }[];
};
export const field =
  'block mt-1 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground';
export const panel =
  'rounded-xl border border-border bg-card p-5 text-sm space-y-4';
