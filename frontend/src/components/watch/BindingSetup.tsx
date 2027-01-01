import { useEffect, useState } from 'react';
import { auth, type Account } from '@/api/auth';
import { field, panel, report, watch, type Binding, type Choice, type Policy } from '@/api/watch';
import { Button } from '@/components/ui/button';
import { BindingDialog } from './BindingDialog';
import { toast } from 'sonner';

export function BindingSetup({ manage, bindings, reload }: {
  manage: boolean;
  bindings: Binding[];
  reload: () => void;
}) {
  const [accounts, setAccounts] = useState<Account[]>([]);
  const [users, setUsers] = useState<Choice[]>([]);
  const [defaults, setDefaults] = useState<Policy>();
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!manage) return;
    auth<Account[]>('accounts').then(setAccounts).catch(report);
    watch<Choice[]>('users').then(setUsers).catch(report);
  }, [manage]);

  return <section className={panel}>
    <div className="flex flex-wrap justify-between items-center gap-2">
      <strong>{manage ? '分配 Jellyfin 用户或迁移旧绑定' : '登录 Jellyfin 绑定个人账号'}</strong>
      {manage && <Button variant="outline" onClick={() =>
        watch<Policy>('defaults').then(setDefaults).catch(report)}>默认同步策略</Button>}
    </div>
    <form className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] items-end" onSubmit={async e => {
      e.preventDefault();
      const form = e.currentTarget;
      const data = Object.fromEntries(new FormData(form));
      setBusy(true);
      try {
        if (manage && String(data.jelly).startsWith('legacy:')) {
          if (!confirm('该用户将继承原 Bangumi 授权、策略和历史。确认分配？')) return;
          await watch('bindings/' + String(data.jelly).slice(7) + '/claim?account_id=' + data.account_id, 'POST');
        } else {
          await watch(manage ? 'bindings/assign' : 'bindings/login', 'POST', data);
        }
        toast.success(manage ? '已分配' : '已绑定 Jellyfin，请选择媒体库并授权 Bangumi');
        form.reset();
        reload();
      } catch (err) {
        report(err);
      } finally {
        if (!manage) form.reset();
        setBusy(false);
      }
    }}>
      {manage ? <>
        <label>MAM 账号<select required className={field} name="account_id">
          <option value="">选择未绑定的账号</option>
          {accounts.filter(a => a.enabled && !bindings.some(b => b.mam_user_id === a.id))
            .map(a => <option key={a.id} value={a.id}>{a.username}</option>)}
        </select></label>
        <label>Jellyfin 用户<select required className={field} name="jelly">
          <option value="">选择用户或旧绑定</option>
          {bindings.filter(b => !b.mam_user_id).map(b =>
            <option key={b.id} value={'legacy:' + b.id}>迁移 · {b.name} #{b.bgm}</option>)}
          {users.filter(u => !bindings.some(b => b.jelly === u.id)).map(u =>
            <option key={u.id} value={u.id}>{u.name}</option>)}
        </select></label>
      </> : <>
        <label>用户名<input required className={field} name="username" autoComplete="off" /></label>
        <label>密码<input type="password" name="password" autoComplete="new-password" className={field} /></label>
      </>}
      <Button type="submit" disabled={busy}>{busy ? '处理中…' : manage ? '分配' : '验证并绑定'}</Button>
    </form>
    {!manage && <p className="text-muted-foreground">密码仅用于本次身份验证。也可以联系管理员分配账号。</p>}
    {defaults && <BindingDialog defaults={defaults} reauth={false} close={() => setDefaults(undefined)} />}
  </section>;
}
