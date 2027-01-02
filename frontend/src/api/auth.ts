import { createContext, useContext } from 'react';
import { apiFetch } from './client';

export type Account = {
  id: string;
  username: string;
  role: 'admin' | 'user';
  enabled: boolean;
};
export type Session = { account: Account | null; setup: boolean; media_setup_required: boolean };
export const AccountContext = createContext<Account | null>(null);
export function useAccount() {
  const account = useContext(AccountContext);
  if (!account) throw new Error('请先登录');
  return account;
}

export function auth<T>(path: string, body?: unknown, method = 'POST') {
  return apiFetch<T>('/api/auth/' + path, body === undefined ? undefined : {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export function refreshTabs() {
  localStorage.setItem('mam-session-change', String(Date.now()));
  window.location.reload();
}
