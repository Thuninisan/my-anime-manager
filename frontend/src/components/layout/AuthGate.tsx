import { useEffect, useState, type ReactNode, type FormEvent } from 'react';
import { AccountContext, auth, refreshTabs, type Session } from '@/api/auth';
import MediaSetupDialog from '@/components/settings/MediaSetupDialog';
import { Button } from '@/components/ui/button';
import { IconSpa } from '@/components/icons';
import { useTheme } from '@/hooks/useTheme';

const field = 'block w-full rounded-lg border bg-background p-3 mt-1 focus:ring-2 focus:ring-primary/30';

function Login({ setup }: { setup: boolean }) {
  useTheme();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      await auth(setup ? 'setup' : 'login', Object.fromEntries(new FormData(event.currentTarget)));
      refreshTabs();
    } catch (e) {
      setError(e instanceof Error ? e.message : '登录失败');
      setBusy(false);
    }
  }
  return (
    <main className="min-h-screen grid place-items-center bg-background p-5">
      <form onSubmit={submit} className="w-full max-w-sm rounded-2xl bg-card border p-8 shadow-sm space-y-5 text-sm">
        <div className="flex items-center gap-2 text-primary font-semibold"><IconSpa /> My Anime Manager</div>
        <h1 className="font-bold text-2xl">{setup ? '创建首个管理员' : '登录账号'}</h1>
        {setup && <label className="block">初始化密钥
          <input className={field} name="key" type="password" autoComplete="off" required />
          <span className="block text-xs text-muted-foreground mt-2">请从服务器数据目录的 mam-setup.key 读取一次性密钥。</span>
        </label>}
        <label className="block">用户名
          <input className={field} name="username" autoComplete="username" required maxLength={40} placeholder="字母、数字、中文或 _ . -" />
        </label>
        <label className="block">密码
          <input className={field} name="password" type="password" autoComplete={setup ? 'new-password' : 'current-password'} minLength={10} maxLength={128} required placeholder="10 至 128 个字符" />
        </label>
        {error && <p role="alert" className="text-destructive">{error}</p>}
        <Button type="submit" disabled={busy} className="w-full" size="lg">{busy ? '请稍候…' : setup ? '创建并登录' : '登录'}</Button>
      </form>
    </main>
  );
}

export default function AuthGate({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Session>();
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    const check = () => auth<Session>('session').then(value => {
      if (live) {
        setSession(value);
        setError('');
      }
    }).catch(e => { if (live) setError(e.message); });
    const changed = (e: StorageEvent) => {
      if (e.key === 'mam-session-change') window.location.reload();
    };
    void check();
    const timer = setInterval(check, 60000);
    window.addEventListener('storage', changed);
    window.addEventListener('focus', check);
    return () => {
      live = false;
      clearInterval(timer);
      window.removeEventListener('storage', changed);
      window.removeEventListener('focus', check);
    };
  }, []);
  if (!session) return <main className="p-10 text-center">{error || '正在读取账号…'} {error && <Button onClick={() => window.location.reload()}>重试</Button>}</main>;
  if (!session.account) return <Login setup={session.setup} />;
  return (
    <AccountContext.Provider key={session.account.id} value={session.account}>
      {session.media_setup_required && <MediaSetupDialog admin={session.account.role === 'admin'} />}
      {(!session.media_setup_required || session.account.role !== 'admin') && children}
    </AccountContext.Provider>
  );
}
