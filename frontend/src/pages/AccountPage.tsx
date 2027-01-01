import { useEffect, useState, type FormEvent } from 'react';
import { toast } from 'sonner';
import { auth, refreshTabs, useAccount, type Account } from '@/api/auth';
import { Button } from '@/components/ui/button';

const field = 'rounded-lg border bg-background px-3 py-2 text-sm min-w-0';
const panel = 'bg-card border rounded-xl p-5 space-y-4';
const report = (e: Error) => toast.error(e.message);

function Password({ old = false }: { old?: boolean }) {
  return <input className={field} type="password" required minLength={10} maxLength={128}
    autoComplete={old ? 'current-password' : 'new-password'} name={old ? 'old' : 'password'}
    placeholder={old ? '当前密码' : '新密码（10 至 128 个字符）'} />;
}

function Management() {
  const me = useAccount();
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [reset, setReset] = useState('');
  const load = () => auth<Account[]>('accounts').then(setAccounts).catch(report);
  useEffect(() => { void load(); }, []);

  async function save(body: object, id?: string) {
    await auth(id ? 'accounts/' + id : 'accounts', body, id ? 'PATCH' : 'POST');
    toast.success(id ? '已更新账号，原会话已失效' : '已创建账号');
    setReset('');
    await load();
  }
  async function remove(account: Account) {
    if (!confirm('永久删除账号 ' + account.username + ' 并注销其所有会话？观看绑定和凭证将清除，同步历史仅管理员可见。共享的订阅和下载记录将保留。')) return;
    await auth('accounts/' + account.id, {}, 'DELETE');
    toast.success('已删除账号');
    await load();
  }

  function submit(e: FormEvent<HTMLFormElement>, id?: string) {
    e.preventDefault();
    const form = e.currentTarget;
    save(Object.fromEntries(new FormData(form)), id).then(() => form.reset()).catch(report);
  }
  return (
    <section className={panel}>
      <h3 className="font-bold">账号管理</h3>
      <form className="flex gap-3 flex-wrap items-center" onSubmit={e => submit(e)}>
        <input name="username" className={field} placeholder="用户名" autoComplete="off" required maxLength={40} />
        <Password />
        <select name="role" className={field} aria-label="账号角色">
          <option value="user">普通用户</option><option value="admin">管理员</option>
        </select>
        <Button type="submit">创建账号</Button>
      </form>
      <div className="divide-y">
        {accounts.map(a => <div key={a.id} className="py-3 space-y-3">
          <div className="flex items-center gap-3 flex-wrap text-sm">
            <strong className="break-all">{a.username}</strong>
            <span className="text-muted-foreground">{a.role} · {a.enabled ? '正常' : '已停用'}</span>
            {a.id === me.id ? <span>当前账号</span> : <div className="flex gap-2 ml-auto">
              <Button variant="outline" onClick={() => {
                const role = a.role === 'user' ? 'admin' : 'user';
                if (confirm('将 ' + a.username + ' 的角色改为 ' + role + '？')) save({ role }, a.id).catch(report);
              }}>{a.role === 'user' ? '设为管理员' : '设为普通用户'}</Button>
              <Button variant="outline" onClick={() => setReset(reset === a.id ? '' : a.id)}>重置密码</Button>
              <Button variant="secondary" onClick={() => save({ enabled: !a.enabled }, a.id).catch(report)}>{a.enabled ? '停用' : '启用'}</Button>
              <Button variant="destructive" onClick={() => remove(a).catch(report)}>删除账号</Button>
            </div>}
          </div>
          {reset === a.id && <form className="flex gap-2 justify-end items-center" onSubmit={e => submit(e, a.id)}>
            <Password /><Button type="submit">确认重置</Button>
          </form>}
        </div>)}
      </div>
    </section>
  );
}

export default function AccountPage() {
  const account = useAccount();
  return <>
    <section className={panel}>
      <div className="flex justify-between items-center gap-4">
        <h3 className="font-bold break-all">{account.username} · {account.role}</h3>
        <Button variant="outline" onClick={() => auth('logout', {}).then(refreshTabs).catch(report)}>退出登录</Button>
      </div>
      <form className="flex flex-wrap gap-3 items-center" onSubmit={e => {
        e.preventDefault();
        auth('password', Object.fromEntries(new FormData(e.currentTarget))).then(refreshTabs).catch(report);
      }}>
        <Password old /><Password /><Button type="submit">修改密码并重新登录</Button>
      </form>
    </section>
    {account.role === 'admin' && <Management />}
  </>;
}
